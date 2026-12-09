import json
from unittest import mock

from django.test import SimpleTestCase, override_settings

from previews.errors import BlockedURL, TargetTimeout
from previews.fetcher import Page

TOKEN = "test-service-token"
URL = "/api/v1/preview/"


@override_settings(PREVIEW_SERVICE_TOKEN=TOKEN)
class PreviewEndpointTests(SimpleTestCase):
    def post(self, body, token=TOKEN):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        data = body if isinstance(body, str) else json.dumps(body)
        return self.client.post(URL, data, content_type="application/json", headers=headers)

    def test_health_needs_no_token(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_missing_token_is_401(self):
        response = self.post({"url": "https://example.com"}, token=None)
        self.assertEqual(response.status_code, 401)

    def test_wrong_token_is_401(self):
        response = self.post({"url": "https://example.com"}, token="wrong")
        self.assertEqual(response.status_code, 401)

    @override_settings(PREVIEW_SERVICE_TOKEN="")
    def test_unconfigured_token_refuses_everyone(self):
        response = self.post({"url": "https://example.com"}, token="")
        self.assertEqual(response.status_code, 401)

    def test_get_is_not_allowed(self):
        response = self.client.get(URL, headers={"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(response.status_code, 405)

    def test_body_must_be_json(self):
        response = self.post("not json")
        self.assertEqual(response.status_code, 400)

    def test_url_is_required(self):
        response = self.post({})
        self.assertEqual(response.status_code, 400)
        self.assertIn("url", response.json()["errors"])

    def test_non_http_schemes_are_rejected(self):
        for url in ["ftp://example.com", "file:///etc/passwd", "javascript:alert(1)"]:
            with self.subTest(url=url):
                self.assertEqual(self.post({"url": url}).status_code, 400)

    def test_too_long_url_is_rejected(self):
        url = "https://example.com/" + "a" * 2048
        self.assertEqual(self.post({"url": url}).status_code, 400)

    @mock.patch("previews.views.fetch_page")
    def test_preview_is_returned(self, fetch_page):
        fetch_page.return_value = Page(
            url="https://example.com/", html='<title>Example</title><link rel="icon" href="/i.png">'
        )

        response = self.post({"url": "https://example.com"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "url": "https://example.com/",
                "title": "Example",
                "description": "",
                "favicon": "https://example.com/i.png",
            },
        )

    @mock.patch("previews.views.fetch_page")
    def test_fetch_errors_keep_their_status_and_reason(self, fetch_page):
        for error, status in [(BlockedURL("no"), 422), (TargetTimeout("slow"), 504)]:
            with self.subTest(reason=error.reason):
                fetch_page.side_effect = error
                with self.assertLogs("previews.views", level="INFO") as logs:
                    response = self.post({"url": "https://example.com/secret?token=abc"})

                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["errors"], {"reason": error.reason})
                self.assertNotIn("token", logs.output[0])  # only the host is logged
