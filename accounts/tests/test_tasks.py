from datetime import timedelta

from django.conf import settings
from django.test import TestCase
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from accounts.models import User
from accounts.tasks import flush_expired_tokens_task
from config.celery import app


class FlushExpiredTokensTests(TestCase):
    def test_removes_expired_tokens_and_keeps_valid_ones(self):
        user = User.objects.create_user(username="ana", email="ana@example.com")
        now = timezone.now()
        OutstandingToken.objects.create(
            user=user, jti="old", token="old", expires_at=now - timedelta(days=1)
        )
        OutstandingToken.objects.create(
            user=user, jti="new", token="new", expires_at=now + timedelta(days=1)
        )

        flush_expired_tokens_task()

        self.assertEqual(list(OutstandingToken.objects.values_list("jti", flat=True)), ["new"])


class BeatScheduleTests(TestCase):
    def test_every_scheduled_task_exists(self):
        """A typo in a task name would only show up at 03:00, as a log error."""
        app.loader.import_default_modules()

        for name, entry in settings.CELERY_BEAT_SCHEDULE.items():
            with self.subTest(job=name):
                self.assertIn(entry["task"], app.tasks)
