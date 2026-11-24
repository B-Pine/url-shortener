from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from shortener.services.short_urls import (
    FREE_ACTIVE_URL_LIMIT,
    ActiveURLLimitReached,
    create_short_url,
    update_short_url,
)


def fill_to_limit(owner):
    for i in range(FREE_ACTIVE_URL_LIMIT):
        create_short_url(f"https://example.com/{i}", owner=owner)


class FreeTierLimitServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.free = User.objects.create_user(username="ana", email="ana@example.com")
        cls.premium = User.objects.create_user(
            username="pat", email="pat@example.com", tier=User.Tier.PREMIUM
        )

    def test_free_user_blocked_after_limit(self):
        fill_to_limit(self.free)

        with self.assertRaises(ActiveURLLimitReached):
            create_short_url("https://example.com/extra", owner=self.free)

    def test_inactive_url_can_still_be_created_at_limit(self):
        fill_to_limit(self.free)

        url = create_short_url("https://example.com/paused", owner=self.free, is_active=False)

        self.assertFalse(url.is_active)

    def test_expired_urls_do_not_count(self):
        past = timezone.now() - timedelta(days=1)
        for i in range(FREE_ACTIVE_URL_LIMIT):
            create_short_url(f"https://example.com/{i}", owner=self.free, expires_at=past)

        create_short_url("https://example.com/new", owner=self.free)

    def test_premium_user_has_no_limit(self):
        for i in range(FREE_ACTIVE_URL_LIMIT + 1):
            create_short_url(f"https://example.com/{i}", owner=self.premium)

    def test_reactivation_blocked_at_limit(self):
        paused = create_short_url("https://example.com/paused", owner=self.free, is_active=False)
        fill_to_limit(self.free)

        with self.assertRaises(ActiveURLLimitReached):
            update_short_url(paused, is_active=True)

        paused.refresh_from_db()
        self.assertFalse(paused.is_active)

    def test_extending_expired_url_blocked_at_limit(self):
        past = timezone.now() - timedelta(days=1)
        expired = create_short_url("https://example.com/old", owner=self.free, expires_at=past)
        fill_to_limit(self.free)

        with self.assertRaises(ActiveURLLimitReached):
            update_short_url(expired, expires_at=timezone.now() + timedelta(days=7))

    def test_deactivating_frees_a_slot(self):
        fill_to_limit(self.free)
        first = self.free.urls.first()

        update_short_url(first, is_active=False)

        create_short_url("https://example.com/new", owner=self.free)


class FreeTierLimitAPITests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="ana", email="ana@example.com")
        self.client.force_authenticate(self.user)

    def test_create_at_limit_is_403(self):
        fill_to_limit(self.user)

        response = self.client.post(
            reverse("shorturl-list"), {"original_url": "https://example.com/x"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("Free accounts", response.data["message"])

    def test_reactivate_at_limit_is_403(self):
        paused = create_short_url("https://example.com/p", owner=self.user, is_active=False)
        fill_to_limit(self.user)

        response = self.client.patch(
            reverse("shorturl-detail", args=[paused.short_code]),
            {"is_active": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
