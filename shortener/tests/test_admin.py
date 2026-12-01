from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from shortener.models import Click, Tag
from shortener.services.short_urls import create_short_url


class AdminPagesTests(TestCase):
    def setUp(self):
        admin = User.objects.create_superuser(
            username="root", email="root@example.com", password="x"
        )
        url = create_short_url("https://example.com", owner=admin)
        url.tags.add(Tag.objects.create(name="admin-test"))
        Click.objects.create(url=url, country="Rwanda")
        self.client.force_login(admin)

    def test_url_list_loads_with_tags_column(self):
        response = self.client.get(reverse("admin:shortener_shorturl_changelist"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "admin-test")

    def test_click_list_loads(self):
        response = self.client.get(reverse("admin:shortener_click_changelist"))

        self.assertEqual(response.status_code, 200)
