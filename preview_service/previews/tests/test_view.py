import json

from django.test import SimpleTestCase, override_settings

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

    def test_valid_request_reaches_the_view(self):
        self.assertEqual(self.post({"url": "https://example.com"}).status_code, 501)
