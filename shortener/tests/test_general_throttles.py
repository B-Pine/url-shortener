from unittest.mock import patch

from django.core.cache import cache
from django.urls import reverse
from django_redis.exceptions import ConnectionInterrupted
from rest_framework.test import APITestCase
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle

from accounts.models import User
from shortener.models import Click
from shortener.services.short_urls import create_short_url
from shortener.throttles import RedirectRateThrottle


class GeneralRateLimitTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="ana", email="ana@example.com")

    def test_logged_in_users_are_limited_by_user(self):
        self.client.force_authenticate(self.user)

        with patch.object(UserRateThrottle, "rate", "3/min", create=True):
            codes = [self.client.get(reverse("shorturl-list")).status_code for _ in range(4)]

        self.assertEqual(codes, [200, 200, 200, 429])

    def test_anonymous_users_are_limited_by_ip(self):
        with patch.object(AnonRateThrottle, "rate", "3/min", create=True):
            codes = [
                self.client.post(
                    reverse("auth-refresh"), {"refresh": "x"}, format="json"
                ).status_code
                for _ in range(4)
            ]

        self.assertEqual(codes[:3], [401, 401, 401])
        self.assertEqual(codes[3], 429)

    def test_anonymous_from_another_ip_has_its_own_limit(self):
        with patch.object(AnonRateThrottle, "rate", "1/min", create=True):
            first = self.client.post(reverse("auth-refresh"), {"refresh": "x"}, format="json")
            other_ip = self.client.post(
                reverse("auth-refresh"), {"refresh": "x"}, format="json", REMOTE_ADDR="10.0.0.9"
            )

        self.assertEqual(first.status_code, 401)
        self.assertEqual(other_ip.status_code, 401)


class RedirectRateLimitTests(APITestCase):
    def setUp(self):
        cache.clear()
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        self.url = create_short_url("https://example.com", owner=owner)

    def visit(self):
        return self.client.get(reverse("redirect", args=[self.url.short_code]))

    def test_too_many_visits_from_one_ip_are_refused_without_counting_clicks(self):
        with patch.object(RedirectRateThrottle, "rate", "3/min", create=True):
            responses = [self.visit() for _ in range(4)]

        self.assertEqual([r.status_code for r in responses], [302, 302, 302, 429])
        self.assertIn("Retry-After", responses[3])
        self.assertEqual(Click.objects.filter(url=self.url).count(), 3)

    def test_redirect_limit_fails_open_when_redis_is_down(self):
        failure = ConnectionInterrupted(connection=None)
        with (
            patch.object(RedirectRateThrottle, "rate", "1/min", create=True),
            patch.object(cache, "get", side_effect=failure),
            patch.object(cache, "set", side_effect=failure),
            self.assertLogs("shortener.throttles", level="WARNING"),
        ):
            response = self.visit()

        self.assertEqual(response.status_code, 302)
