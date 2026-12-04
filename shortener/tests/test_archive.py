from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from shortener.services.archive import archive_expired_urls
from shortener.services.short_urls import create_short_url
from shortener.tasks import archive_expired_urls_task


class ArchiveExpiredURLsTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="ana", email="ana@example.com")
        self.now = timezone.now()

    def url(self, expired_days_ago=None):
        expires = None if expired_days_ago is None else self.now - timedelta(days=expired_days_ago)
        return create_short_url("https://example.com", owner=self.owner, expires_at=expires)

    def test_archives_only_urls_past_the_grace_period(self):
        old = self.url(expired_days_ago=6)
        recent = self.url(expired_days_ago=2)
        forever = self.url()

        count = archive_expired_urls(now=self.now)

        self.assertEqual(count, 1)
        for url in (old, recent, forever):
            url.refresh_from_db()
        self.assertEqual(old.archived_at, self.now)
        self.assertFalse(old.is_active)
        self.assertIsNone(recent.archived_at)
        self.assertTrue(recent.is_active)
        self.assertIsNone(forever.archived_at)

    def test_already_archived_urls_are_left_alone(self):
        url = self.url(expired_days_ago=10)
        archive_expired_urls(now=self.now - timedelta(days=1))
        url.refresh_from_db()
        first_archive = url.archived_at

        count = archive_expired_urls(now=self.now)

        url.refresh_from_db()
        self.assertEqual(count, 0)
        self.assertEqual(url.archived_at, first_archive)

    def test_reactivating_clears_the_archive_mark(self):
        url = self.url(expired_days_ago=6)
        archive_expired_urls(now=self.now)
        client = APIClient()
        client.force_authenticate(self.owner)

        response = client.patch(
            reverse("shorturl-detail", args=[url.short_code]),
            {"is_active": True, "expires_at": (self.now + timedelta(days=7)).isoformat()},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data["archived_at"])

    def test_task_runs_the_archive(self):
        url = self.url(expired_days_ago=6)

        with self.assertLogs("shortener.tasks", level="INFO") as logs:
            archive_expired_urls_task()

        url.refresh_from_db()
        self.assertIsNotNone(url.archived_at)
        self.assertIn("Archived 1 expired URLs.", logs.output[0])
