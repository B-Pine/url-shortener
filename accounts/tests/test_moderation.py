from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User


class UserTierModerationTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="mod", email="mod@example.com", tier=User.Tier.ADMIN
        )
        self.ana = User.objects.create_user(username="ana", email="ana@example.com")
        self.client.force_authenticate(self.admin)

    def set_tier(self, user, tier):
        return self.client.patch(
            reverse("moderation-user-detail", args=[user.pk]), {"tier": tier}, format="json"
        )

    def test_admin_upgrades_a_free_user_and_it_is_logged(self):
        with self.assertLogs("security", level="WARNING") as logs:
            response = self.set_tier(self.ana, User.Tier.PREMIUM)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.ana.refresh_from_db()
        self.assertEqual(self.ana.tier, User.Tier.PREMIUM)
        record = logs.records[0]
        self.assertEqual(
            (record.event, record.old_tier, record.new_tier),
            ("user_tier_changed", "free", "premium"),
        )

    def test_cannot_make_anyone_admin(self):
        response = self.set_tier(self.ana, User.Tier.ADMIN)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.ana.refresh_from_db()
        self.assertEqual(self.ana.tier, User.Tier.FREE)

    def test_cannot_change_an_admin_including_yourself(self):
        other_admin = User.objects.create_user(
            username="mod2", email="mod2@example.com", tier=User.Tier.ADMIN
        )
        for target in (other_admin, self.admin):
            with self.subTest(target=target.username):
                response = self.set_tier(target, User.Tier.FREE)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_filter_users_by_tier(self):
        response = self.client.get(reverse("moderation-user-list"), {"tier": "free"})

        self.assertEqual([row["username"] for row in response.data["results"]], ["ana"])

    def test_non_admin_is_forbidden(self):
        self.client.force_authenticate(self.ana)

        response = self.set_tier(self.ana, User.Tier.PREMIUM)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.ana.refresh_from_db()
        self.assertEqual(self.ana.tier, User.Tier.FREE)
