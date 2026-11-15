from django.test import TestCase

from accounts.models import User
from shortener.models import ShortURL
from shortener.services.short_urls import ShortCodeUnavailable, create_short_url


def codes(*values):
    """A fake code generator that returns the given codes in order."""
    iterator = iter(values)
    return lambda: next(iterator)


class CreateShortURLTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            username="ana", email="ana@example.com", password="pass12345"
        )

    def test_creates_url_owned_by_the_user(self):
        url = create_short_url("https://example.com", self.owner, code_generator=codes("abc1234"))

        self.assertEqual(url.short_code, "abc1234")
        self.assertEqual(url.owner, self.owner)

    def test_retries_with_a_new_code_when_the_first_is_taken(self):
        create_short_url("https://a.com", self.owner, code_generator=codes("taken01"))

        url = create_short_url(
            "https://b.com", self.owner, code_generator=codes("taken01", "fresh01")
        )

        self.assertEqual(url.short_code, "fresh01")
        self.assertEqual(ShortURL.objects.count(), 2)

    def test_raises_when_every_attempt_collides(self):
        create_short_url("https://a.com", self.owner, code_generator=codes("taken01"))

        with self.assertRaises(ShortCodeUnavailable):
            create_short_url("https://b.com", self.owner, code_generator=lambda: "taken01")

        self.assertEqual(ShortURL.objects.count(), 1)
