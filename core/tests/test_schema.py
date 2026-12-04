from django.test import TestCase


class SchemaTests(TestCase):
    def test_openapi_schema_builds(self):
        """Swagger depends on it; building it also runs every view's schema-time branch."""
        response = self.client.get("/api/v1/schema/")

        self.assertEqual(response.status_code, 200)
