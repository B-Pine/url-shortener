from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import User
from shortener.models import ShortURL, Tag
from shortener.services.short_urls import create_short_url


class ShortURLListQueryCountTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            username="ana", email="ana@example.com", tier=User.Tier.PREMIUM, password="pass12345"
        )
        cls.tags = [Tag.objects.create(name=f"query-test-{i}") for i in range(3)]

    def setUp(self):
        self.client.force_authenticate(user=self.owner)

    def make_tagged_urls(self, count):
        for i in range(count):
            url = create_short_url(f"https://example.com/{i}", self.owner)
            url.tags.set(self.tags)

    def test_query_count_does_not_grow_with_the_number_of_urls(self):
        self.make_tagged_urls(2)
        with self.assertNumQueries(3):
            self.client.get(reverse("shorturl-list"))

        self.make_tagged_urls(10)
        with self.assertNumQueries(3):
            response = self.client.get(reverse("shorturl-list"))

        self.assertEqual(response.data["count"], 12)


class CreateShortURLValidationTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            username="ana", email="ana@example.com", password="pass12345"
        )

    def setUp(self):
        self.client.force_authenticate(user=self.owner)

    def create(self, original_url):
        return self.client.post(
            reverse("shorturl-list"), {"original_url": original_url}, format="json"
        )

    def test_rejects_non_http_schemes(self):
        response = self.create("ftp://files.example.com/report.pdf")

        self.assertEqual(response.status_code, 400)
        self.assertIn("original_url", response.data["errors"])

    def test_rejects_links_to_this_service(self):
        response = self.create("http://testserver/aB3xY9k/")

        self.assertEqual(response.status_code, 400)

    def test_accepts_well_formed_url_without_checking_reachability(self):
        # .google is a real top-level domain; whether the host responds
        # is a reachability question, deliberately not checked at creation.
        response = self.create("https://www.google")

        self.assertEqual(response.status_code, 201)


class CreateShortURLFieldsTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            username="ana", email="ana@example.com", password="pass12345"
        )
        cls.work, _ = Tag.objects.get_or_create(name="Work")

    def setUp(self):
        self.client.force_authenticate(user=self.owner)

    def create(self, **payload):
        payload.setdefault("original_url", "https://example.com/page")
        return self.client.post(reverse("shorturl-list"), payload, format="json")

    def test_persists_expiry_and_tags(self):
        expires = timezone.now() + timedelta(days=7)

        response = self.create(expires_at=expires.isoformat(), tags=["Work"])

        self.assertEqual(response.status_code, 201)
        url = ShortURL.objects.get(short_code=response.data["short_code"])
        self.assertEqual(url.expires_at, expires)
        self.assertEqual(list(url.tags.all()), [self.work])

    def test_persists_is_active(self):
        response = self.create(is_active=False)

        self.assertEqual(response.status_code, 201)
        self.assertFalse(ShortURL.objects.get(short_code=response.data["short_code"]).is_active)

    def test_rejects_unknown_tag(self):
        response = self.create(tags=["DoesNotExist"])

        self.assertEqual(response.status_code, 400)
        self.assertIn("tags", response.data["errors"])

    def test_rejects_past_expiry(self):
        response = self.create(expires_at=(timezone.now() - timedelta(days=1)).isoformat())

        self.assertEqual(response.status_code, 400)
        self.assertIn("expires_at", response.data["errors"])
