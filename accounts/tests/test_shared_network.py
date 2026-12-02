from unittest.mock import patch

from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework.throttling import AnonRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import User
from accounts.throttles import RefreshThrottle

PASSWORD = "S3cure-pass-123"


class SharedNetworkTests(APITestCase):
    """A campus behind one IP, with the production anonymous limit in force."""

    def setUp(self):
        cache.clear()
        self.students = [
            User.objects.create_user(
                username=f"student{i}", email=f"student{i}@example.com", password=PASSWORD
            )
            for i in range(35)
        ]

    def refresh(self, token, **extra):
        return self.client.post(
            reverse("auth-refresh"), {"refresh": str(token)}, format="json", **extra
        )

    def test_many_users_refreshing_from_one_ip_are_not_locked_out(self):
        tokens = [RefreshToken.for_user(user) for user in self.students]

        with patch.object(AnonRateThrottle, "rate", "60/min", create=True):
            codes = [self.refresh(token).status_code for token in tokens * 2]  # 70 refreshes
            login = self.client.post(
                reverse("auth-login"),
                {"username": "student0", "password": PASSWORD},
                format="json",
            )

        self.assertEqual(set(codes), {status.HTTP_200_OK})
        self.assertEqual(login.status_code, status.HTTP_200_OK)

    def test_one_user_refreshing_too_often_is_limited(self):
        token = RefreshToken.for_user(self.students[0])

        with patch.object(RefreshThrottle, "rate", "3/min", create=True):
            codes = [self.refresh(token).status_code for _ in range(4)]

        self.assertEqual(codes, [200, 200, 200, 429])

    def test_invalid_tokens_are_limited_per_ip(self):
        with patch.object(RefreshThrottle, "rate", "3/min", create=True):
            codes = [self.refresh("not.a.token").status_code for _ in range(4)]
            other_ip = self.refresh("not.a.token", REMOTE_ADDR="10.0.0.9").status_code

        self.assertEqual(codes, [401, 401, 401, 429])
        self.assertEqual(other_ip, 401)
