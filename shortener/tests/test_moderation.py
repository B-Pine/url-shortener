from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from shortener.services.short_urls import create_short_url


class URLModerationTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="mod", email="mod@example.com", tier=User.Tier.ADMIN
        )
        self.ana = User.objects.create_user(username="ana", email="ana@example.com")
        self.bad = create_short_url("https://evil.example/phish", owner=self.ana)
        self.good = create_short_url("https://example.com", owner=self.ana)

    def detail(self, url):
        return reverse("moderation-url-detail", args=[url.short_code])

    def test_only_admin_tier_can_moderate(self):
        premium = User.objects.create_user(
            username="pat", email="pat@example.com", tier=User.Tier.PREMIUM
        )
        for user in (self.ana, premium):
            with self.subTest(tier=user.tier):
                self.client.force_authenticate(user)
                response = self.client.get(reverse("moderation-url-list"))
                self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_sees_everyones_urls_and_filters_by_domain(self):
        self.client.force_authenticate(self.admin)

        response = self.client.get(reverse("moderation-url-list"), {"domain": "evil.example"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        codes = [row["short_code"] for row in response.data["results"]]
        self.assertEqual(codes, [self.bad.short_code])
        self.assertEqual(response.data["results"][0]["owner"], "ana")

    def test_deactivating_stops_the_redirect_and_is_logged(self):
        self.client.force_authenticate(self.admin)
        self.client.get(reverse("redirect", args=[self.bad.short_code]))  # now cached

        with (
            self.captureOnCommitCallbacks(execute=True),
            self.assertLogs("security", level="WARNING") as logs,
        ):
            response = self.client.patch(self.detail(self.bad), {"is_active": False}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        redirect = self.client.get(reverse("redirect", args=[self.bad.short_code]))
        self.assertEqual(redirect.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(logs.records[0].event, "url_moderated")
        self.assertEqual(logs.records[0].owner_id, self.ana.pk)

    def test_moderator_cannot_change_where_a_link_points(self):
        self.client.force_authenticate(self.admin)

        self.client.patch(
            self.detail(self.good), {"original_url": "https://attacker.example"}, format="json"
        )

        self.good.refresh_from_db()
        self.assertEqual(self.good.original_url, "https://example.com")

    def test_no_delete_and_no_put(self):
        self.client.force_authenticate(self.admin)

        self.assertEqual(
            self.client.delete(self.detail(self.bad)).status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        self.assertEqual(
            self.client.put(self.detail(self.bad), {"is_active": False}, format="json").status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
