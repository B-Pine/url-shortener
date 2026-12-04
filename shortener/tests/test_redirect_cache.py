from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_redis.exceptions import ConnectionInterrupted
from rest_framework.test import APIClient

from accounts.models import User
from shortener.models import ShortURL
from shortener.services.short_urls import create_short_url


class RedirectCacheTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_user(
            username="pat", email="pat@example.com", tier=User.Tier.PREMIUM
        )
        self.url = create_short_url(
            "https://example.com", owner=self.owner, custom_alias="old-name"
        )
        self.api = APIClient()
        self.api.force_authenticate(self.owner)

    def visit(self, code):
        return self.client.get(reverse("redirect", args=[code]))

    def detail(self):
        return reverse("shorturl-detail", args=[self.url.short_code])

    def test_second_visit_is_served_from_cache(self):
        self.visit(self.url.short_code)
        # Change the row without signals, so only the cache still has the old target.
        ShortURL.objects.filter(pk=self.url.pk).update(original_url="https://changed.example")

        response = self.visit(self.url.short_code)

        self.assertEqual(response["Location"], "https://example.com")

    def test_clicks_are_recorded_on_cache_hits(self):
        self.visit(self.url.short_code)
        self.visit(self.url.short_code)

        self.url.refresh_from_db()
        self.assertEqual(self.url.click_count, 2)

    def test_saving_a_url_clears_its_cache(self):
        self.visit(self.url.short_code)

        with self.captureOnCommitCallbacks(execute=True):
            self.url.original_url = "https://changed.example"
            self.url.save()

        self.assertEqual(self.visit(self.url.short_code)["Location"], "https://changed.example")

    def test_deactivating_via_api_stops_the_redirect(self):
        self.visit(self.url.short_code)

        with self.captureOnCommitCallbacks(execute=True):
            self.api.patch(self.detail(), {"is_active": False}, format="json")

        self.assertEqual(self.visit(self.url.short_code).status_code, 404)

    def test_deleting_via_api_stops_the_redirect(self):
        self.visit(self.url.short_code)

        with self.captureOnCommitCallbacks(execute=True):
            self.api.delete(self.detail())

        self.assertEqual(self.visit(self.url.short_code).status_code, 404)

    def test_changing_the_alias_clears_the_old_alias(self):
        self.visit("old-name")

        with self.captureOnCommitCallbacks(execute=True):
            self.api.patch(self.detail(), {"custom_alias": "new-name"}, format="json")

        self.assertEqual(self.visit("old-name").status_code, 404)
        self.assertEqual(self.visit("new-name").status_code, 302)

    def test_cache_entry_never_outlives_the_url(self):
        soon = create_short_url(
            "https://example.org",
            owner=self.owner,
            expires_at=timezone.now() + timedelta(seconds=60),
        )

        self.visit(soon.short_code)

        ttl = cache.ttl(f"redirect:{soon.short_code}")
        self.assertTrue(0 < ttl <= 60)

    def test_redirect_works_when_redis_is_down(self):
        failure = ConnectionInterrupted(connection=None)
        with (
            patch.object(cache, "get", side_effect=failure),
            patch.object(cache, "set", side_effect=failure),
            self.assertLogs("shortener.services.redirect_cache", level="WARNING") as logs,
        ):
            response = self.visit(self.url.short_code)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "https://example.com")
        self.assertIn("reading from the database", logs.output[0])

    def test_already_expired_url_is_not_cached(self):
        from shortener.services.redirect_cache import cache_redirect

        self.url.expires_at = timezone.now() - timedelta(seconds=1)

        cache_redirect("expired-code", self.url)

        self.assertIsNone(cache.get("redirect:expired-code"))

    def test_invalidating_nothing_does_nothing(self):
        from shortener.services.redirect_cache import invalidate_redirects

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            invalidate_redirects(None, "")

        self.assertEqual(callbacks, [])

    def test_invalidation_survives_redis_failure(self):
        failure = ConnectionInterrupted(connection=None)
        with (
            patch.object(cache, "delete_many", side_effect=failure),
            self.assertLogs("shortener.services.redirect_cache", level="WARNING") as logs,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.url.original_url = "https://changed.example"
            self.url.save()

        self.assertIn("Could not invalidate", logs.output[0])
