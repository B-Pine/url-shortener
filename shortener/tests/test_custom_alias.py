from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.test import APITestCase

from accounts.models import User
from shortener.models import ShortURL
from shortener.services.short_urls import create_short_url


class CustomAliasAPITests(APITestCase):
    def setUp(self):
        self.premium = User.objects.create_user(
            username="pat", email="pat@example.com", tier=User.Tier.PREMIUM
        )
        self.client.force_authenticate(self.premium)

    def create(self, **payload):
        payload.setdefault("original_url", "https://example.com")
        return self.client.post(reverse("shorturl-list"), payload, format="json")

    def use_free_user(self):
        free = User.objects.create_user(username="ana", email="ana@example.com")
        self.client.force_authenticate(free)

    def test_premium_alias_is_created_and_redirects(self):
        response = self.create(custom_alias="my-link")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data["short_url"].endswith("/my-link/"))
        redirect = self.client.get(reverse("redirect", args=["my-link"]))
        self.assertEqual(redirect.status_code, status.HTTP_302_FOUND)
        self.assertEqual(redirect["Location"], "https://example.com")

    def test_short_code_still_redirects_when_alias_is_set(self):
        code = self.create(custom_alias="my-link").data["short_code"]

        response = self.client.get(reverse("redirect", args=[code]))

        self.assertEqual(response.status_code, status.HTTP_302_FOUND)

    def test_free_user_cannot_set_alias(self):
        self.use_free_user()

        response = self.create(custom_alias="my-link")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(ShortURL.objects.exists())

    def test_free_user_blank_alias_is_ignored(self):
        self.use_free_user()

        response = self.create(custom_alias="")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(response.data["custom_alias"])

    def test_rejects_badly_formed_aliases(self):
        for alias in ["ab", "has space", "bad!", "x" * 31]:
            with self.subTest(alias=alias):
                response = self.create(custom_alias=alias)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("custom_alias", response.data["errors"])

    def test_rejects_reserved_alias_in_any_case(self):
        for alias in ["admin", "API", "metrics"]:
            with self.subTest(alias=alias):
                response = self.create(custom_alias=alias)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_alias_equal_to_an_existing_short_code(self):
        existing = create_short_url("https://example.org", owner=self.premium)

        response = self.create(custom_alias=existing.short_code)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_duplicate_alias(self):
        self.create(custom_alias="my-link")

        response = self.create(custom_alias="my-link")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_owner_can_change_alias_and_resend_it_unchanged(self):
        code = self.create().data["short_code"]
        detail = reverse("shorturl-detail", args=[code])

        first = self.client.patch(detail, {"custom_alias": "new-name"}, format="json")
        again = self.client.patch(detail, {"custom_alias": "new-name"}, format="json")

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(again.status_code, status.HTTP_200_OK)

    def test_api_detail_finds_url_by_alias(self):
        code = self.create(custom_alias="my-link").data["short_code"]

        response = self.client.get(reverse("shorturl-detail", args=["my-link"]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["short_code"], code)

    def test_api_update_by_alias(self):
        self.create(custom_alias="my-link")

        response = self.client.patch(
            reverse("shorturl-detail", args=["my-link"]), {"is_active": False}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["is_active"])


class CustomAliasServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            username="pat", email="pat@example.com", tier=User.Tier.PREMIUM
        )

    def test_generated_code_equal_to_an_alias_is_skipped(self):
        create_short_url("https://example.com/a", owner=self.owner, custom_alias="taken12")
        codes = iter(["taken12", "fresh12"])

        url = create_short_url(
            "https://example.com/b", owner=self.owner, code_generator=lambda: next(codes)
        )

        self.assertEqual(url.short_code, "fresh12")

    def test_taken_alias_raises_validation_error_instead_of_retrying(self):
        create_short_url("https://example.com/a", owner=self.owner, custom_alias="my-link")

        with self.assertRaises(ValidationError):
            create_short_url("https://example.com/b", owner=self.owner, custom_alias="my-link")

        self.assertEqual(ShortURL.objects.count(), 1)
