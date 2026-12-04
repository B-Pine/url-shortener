from django.test import SimpleTestCase

from core.api.exceptions import custom_exception_handler


class ExceptionHandlerTests(SimpleTestCase):
    def test_unexpected_errors_are_left_to_django(self):
        """A bug (not an API error) returns None, so Django logs it and answers 500."""
        self.assertIsNone(custom_exception_handler(ValueError("boom"), {}))
