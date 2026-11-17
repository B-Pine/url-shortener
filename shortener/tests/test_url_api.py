from django.urls import reverse
from rest_framework.test import APITestCase

from accounts.models import User
from shortener.models import Tag
from shortener.services.short_urls import create_short_url


class ShortURLListQueryCountTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            username="ana", email="ana@example.com", password="pass12345"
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
