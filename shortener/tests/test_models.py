from django.test import TestCase

from accounts.models import User
from shortener.models import Click, Tag
from shortener.services.short_urls import create_short_url


class ModelStrTests(TestCase):
    def test_readable_names(self):
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        url = create_short_url("https://example.com", owner=owner)
        tag = Tag.objects.create(name="work-str")
        click = Click.objects.create(url=url)

        self.assertIn(url.short_code, str(url))
        self.assertEqual(str(tag), "work-str")
        self.assertTrue(str(click))
