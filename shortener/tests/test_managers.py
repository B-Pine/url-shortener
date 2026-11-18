from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from shortener.models import ShortURL, Tag
from shortener.services.short_urls import create_short_url


class ShortURLQuerySetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            username="ana", email="ana@example.com", password="pass12345"
        )
        now = timezone.now()
        cls.no_expiry = create_short_url("https://a.com", cls.owner)
        cls.future = create_short_url(
            "https://b.com", cls.owner, expires_at=now + timedelta(days=1)
        )
        cls.expired = create_short_url(
            "https://c.com", cls.owner, expires_at=now - timedelta(days=1)
        )
        cls.inactive = create_short_url("https://d.com", cls.owner, is_active=False)

    def test_active_urls_are_enabled_and_not_expired(self):
        self.assertCountEqual(ShortURL.objects.active_urls(), [self.no_expiry, self.future])

    def test_expired_urls_are_past_their_expiry(self):
        self.assertCountEqual(ShortURL.objects.expired_urls(), [self.expired])

    def test_methods_chain_and_work_through_relations(self):
        self.assertCountEqual(
            ShortURL.objects.filter(original_url__contains="a.com").active_urls(),
            [self.no_expiry],
        )
        self.assertCountEqual(self.owner.urls.active_urls(), [self.no_expiry, self.future])

    def test_popular_urls_order_by_clicks_then_newest(self):
        now = timezone.now()
        ShortURL.objects.filter(pk=self.no_expiry.pk).update(click_count=10)
        ShortURL.objects.filter(pk=self.future.pk).update(
            click_count=3, created_at=now - timedelta(days=2)
        )
        ShortURL.objects.filter(pk=self.expired.pk).update(
            click_count=3, created_at=now - timedelta(days=1)
        )

        codes = list(ShortURL.objects.popular_urls().values_list("pk", flat=True))

        self.assertEqual(codes[:3], [self.no_expiry.pk, self.expired.pk, self.future.pk])

        def test_with_relations_loads_owner_and_tags_in_two_queries(self):
            tag = Tag.objects.create(name="manager-test")
            for url in ShortURL.objects.all():
                url.tags.add(tag)

            with self.assertNumQueries(2):
                rows = [
                    (url.owner.username, [t.name for t in url.tags.all()])
                    for url in ShortURL.objects.with_relations()
                ]

            self.assertEqual(len(rows), 4)
            self.assertTrue(all(name == "ana" and tags == ["manager-test"] for name, tags in rows))
