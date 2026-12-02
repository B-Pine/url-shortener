import os
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from geoip2.errors import AddressNotFoundError

from accounts.models import User
from shortener.models import Click
from shortener.services import geo
from shortener.services.clicks import record_click
from shortener.services.short_urls import create_short_url


def fake_reader(city, country):
    response = SimpleNamespace(
        city=SimpleNamespace(name=city), country=SimpleNamespace(name=country)
    )
    return Mock(city=Mock(return_value=response))


class LocateTests(SimpleTestCase):
    def tearDown(self):
        geo._reader.cache_clear()

    def test_off_when_no_database_is_configured(self):
        with override_settings(GEOIP_PATH=""):
            geo._reader.cache_clear()
            self.assertEqual(geo.locate("8.8.8.8"), ("", ""))

    def test_missing_file_logs_once_and_turns_geolocation_off(self):
        with (
            override_settings(GEOIP_PATH="/nowhere/GeoLite2-City.mmdb"),
            self.assertLogs("shortener.services.geo", level="WARNING") as logs,
        ):
            geo._reader.cache_clear()
            first = geo.locate("8.8.8.8")
            second = geo.locate("1.1.1.1")

        self.assertEqual((first, second), (("", ""), ("", "")))
        self.assertEqual(len(logs.output), 1)

    def test_unknown_address_is_empty(self):
        reader = Mock(city=Mock(side_effect=AddressNotFoundError("not found")))
        with patch.object(geo, "_reader", return_value=reader):
            self.assertEqual(geo.locate("10.0.0.1"), ("", ""))

    def test_country_known_city_unknown(self):
        with patch.object(geo, "_reader", return_value=fake_reader(None, "Rwanda")):
            self.assertEqual(geo.locate("41.186.0.1"), ("", "Rwanda"))


class ClickLocationTests(TestCase):
    def test_click_stores_city_and_country(self):
        owner = User.objects.create_user(username="ana", email="ana@example.com")
        url = create_short_url("https://example.com", owner=owner)

        with patch.object(geo, "_reader", return_value=fake_reader("Kigali", "Rwanda")):
            record_click(url.pk, "41.186.0.1", "Firefox", "")

        click = Click.objects.get(url=url)
        self.assertEqual((click.city, click.country), ("Kigali", "Rwanda"))


@skipUnless(os.path.exists(settings.GEOIP_PATH or "/nonexistent"), "GeoLite2 file not present")
class RealDatabaseTests(SimpleTestCase):
    """Runs only where the real file is mounted (your machine), skipped in CI."""

    def tearDown(self):
        geo._reader.cache_clear()

    def test_public_address_has_a_country(self):
        geo._reader.cache_clear()
        _, country = geo.locate("8.8.8.8")

        self.assertTrue(country)
