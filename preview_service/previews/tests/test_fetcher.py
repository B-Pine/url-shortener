from unittest import mock

import httpx
from django.test import SimpleTestCase, override_settings

from previews.errors import BlockedURL, TargetRejected, TargetTimeout, TargetUnavailable
from previews.fetcher import fetch_page

from .test_ssrf import fake_dns

DNS = {
    "example.com": ["93.184.215.14"],
    "www.example.com": ["93.184.215.15"],
    "evil.example": ["93.184.215.66"],
}
HTML = {"Content-Type": "text/html; charset=utf-8"}


def client(handler):
    """A real httpx client whose network is replaced by `handler` (no sockets)."""
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


class FetchPageTests(SimpleTestCase):
    def fetch(self, url, handler):
        with fake_dns(DNS):
            return fetch_page(url, client=client(handler))

    def test_connects_to_the_checked_ip_with_the_real_name(self):
        seen = {}

        def handler(request):
            seen["host"] = request.url.host
            seen["host_header"] = request.headers["Host"]
            seen["sni"] = request.extensions["sni_hostname"]
            return httpx.Response(200, headers=HTML, text="<title>Hi</title>")

        page = self.fetch("https://example.com/a", handler)

        self.assertEqual(
            seen, {"host": "93.184.215.14", "host_header": "example.com", "sni": "example.com"}
        )
        self.assertEqual(page.html, "<title>Hi</title>")

    def test_redirects_are_followed_and_every_hop_is_checked(self):
        def handler(request):
            if request.headers["Host"] == "example.com":
                return httpx.Response(301, headers={"Location": "https://www.example.com/home"})
            return httpx.Response(200, headers=HTML, text="ok")

        page = self.fetch("https://example.com/", handler)

        self.assertEqual(page.url, "https://www.example.com/home")

    def test_redirect_to_the_metadata_service_is_blocked(self):
        def handler(request):
            return httpx.Response(
                302, headers={"Location": "http://169.254.169.254/latest/meta-data/"}
            )

        with self.assertRaises(BlockedURL):
            self.fetch("https://evil.example/", handler)

    def test_relative_redirect_is_resolved_against_the_current_url(self):
        def handler(request):
            if request.url.path == "/old":
                return httpx.Response(302, headers={"Location": "/new"})
            return httpx.Response(200, headers=HTML, text="ok")

        self.assertEqual(
            self.fetch("https://example.com/old", handler).url, "https://example.com/new"
        )

    def test_redirect_loop_stops(self):
        def handler(request):
            return httpx.Response(302, headers={"Location": "/again"})

        with self.assertRaises(TargetRejected):
            self.fetch("https://example.com/", handler)

    def test_redirect_without_location_is_rejected(self):
        with self.assertRaises(TargetRejected):
            self.fetch("https://example.com/", lambda request: httpx.Response(302))

    def test_site_errors_are_sorted_by_whether_retrying_can_help(self):
        cases = [
            (404, TargetRejected),
            (410, TargetRejected),
            (500, TargetUnavailable),
            (503, TargetUnavailable),
        ]
        for status, error in cases:
            with self.subTest(status=status), self.assertRaises(error):
                self.fetch("https://example.com/", lambda request, s=status: httpx.Response(s))

    def test_connection_failure_is_unavailable(self):
        def handler(request):
            raise httpx.ConnectError("refused")

        with self.assertRaises(TargetUnavailable):
            self.fetch("https://example.com/", handler)

    def test_slow_site_is_a_timeout(self):
        def handler(request):
            raise httpx.ReadTimeout("slow")

        with self.assertRaises(TargetTimeout):
            self.fetch("https://example.com/", handler)

    @override_settings(PREVIEW_TOTAL_TIMEOUT=0)
    def test_total_deadline_applies_before_connecting(self):
        with self.assertRaises(TargetTimeout):
            self.fetch("https://example.com/", lambda request: httpx.Response(200))

    def test_non_html_pages_are_not_read(self):
        def handler(request):
            return httpx.Response(200, headers={"Content-Type": "application/pdf"}, content=b"%PDF")

        self.assertEqual(self.fetch("https://example.com/f.pdf", handler).html, "")

    @override_settings(PREVIEW_MAX_BYTES=10)
    def test_only_the_start_of_a_big_page_is_read(self):
        def handler(request):
            return httpx.Response(200, headers=HTML, content=b"x" * 1000)

        self.assertEqual(self.fetch("https://example.com/", handler).html, "x" * 10)

    def test_declared_charset_is_used_and_unknown_ones_fall_back_to_utf8(self):
        def latin1(request):
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html; charset=latin-1"},
                content="café".encode("latin-1"),
            )

        def unknown(request):
            return httpx.Response(
                200, headers={"Content-Type": "text/html; charset=nope"}, content="café".encode()
            )

        self.assertEqual(self.fetch("https://example.com/", latin1).html, "café")
        self.assertEqual(self.fetch("https://example.com/", unknown).html, "café")

    def test_site_dripping_bytes_hits_the_total_deadline(self):
        # Each chunk arrives in time for the read timeout, but the clock passes
        # the total deadline in the middle of the body.
        def handler(request):
            return httpx.Response(200, headers=HTML, content=iter([b"<html>", b"more", b"more"]))

        clock = iter([0, 0, 0, 100, 100, 100])
        with (
            mock.patch("previews.fetcher.time.monotonic", lambda: next(clock)),
            self.assertRaises(TargetTimeout),
        ):
            self.fetch("https://example.com/", handler)
