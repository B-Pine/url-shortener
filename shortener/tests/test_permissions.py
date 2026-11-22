from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIRequestFactory, APITestCase

from accounts.models import User
from shortener.models import ShortURL
from shortener.permissions import IsOwnerOrReadOnly
from shortener.services.short_urls import create_short_url

WRITE_METHODS = ["put", "patch", "delete"]


class IsOwnerOrReadOnlyTests(TestCase):
    """Calls the permission directly: over HTTP, get_queryset() answers 404 first."""

    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username="ana", email="ana@example.com")
        cls.other = User.objects.create_user(username="ben", email="ben@example.com")
        cls.url = create_short_url("https://example.com", owner=cls.owner)

    def allowed(self, method, user):
        request = getattr(APIRequestFactory(), method)("/")
        request.user = user
        return IsOwnerOrReadOnly().has_object_permission(request, None, self.url)

    def test_anyone_can_read(self):
        self.assertTrue(self.allowed("get", self.other))

    def test_owner_can_write(self):
        for method in WRITE_METHODS:
            with self.subTest(method=method):
                self.assertTrue(self.allowed(method, self.owner))

    def test_non_owner_cannot_write(self):
        for method in WRITE_METHODS:
            with self.subTest(method=method):
                self.assertFalse(self.allowed(method, self.other))


class NonOwnerAccessTests(APITestCase):
    """Over HTTP, the owner-scoped queryset hides other users' URLs entirely."""

    def setUp(self):
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        self.url = create_short_url("https://example.com", owner=owner)
        other = User.objects.create_user(username="ben", email="ben@example.com")
        self.client.force_authenticate(other)
        self.detail = reverse("shorturl-detail", args=[self.url.short_code])

    def test_non_owner_gets_404_on_read_and_write(self):
        for method in ["get", "patch", "delete"]:
            with self.subTest(method=method):
                response = getattr(self.client, method)(self.detail, {}, format="json")
                self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_non_owner_delete_leaves_url_in_place(self):
        self.client.delete(self.detail)

        self.assertTrue(ShortURL.objects.filter(pk=self.url.pk).exists())
