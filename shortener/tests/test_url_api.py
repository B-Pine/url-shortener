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
