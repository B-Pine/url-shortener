from django.contrib.auth.hashers import Argon2PasswordHasher, make_password
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User

PASSWORD = "S3cure-pass-123"
OWASP_PARAMS = "argon2$argon2id$v=19$m=19456,t=2,p=1$"
PRODUCTION_HASHERS = [
    "accounts.hashers.OWASPArgon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]


# Tests use MD5 for speed; these tests need the production hashers.
@override_settings(PASSWORD_HASHERS=PRODUCTION_HASHERS)
class OWASPArgon2Tests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_new_hashes_use_the_owasp_parameters(self):
        self.assertTrue(make_password(PASSWORD).startswith(OWASP_PARAMS))

    def test_old_django_default_hash_still_logs_in_and_is_upgraded(self):
        old_hasher = Argon2PasswordHasher()  # Django's defaults: m=102400, t=2, p=8
        user = User.objects.create_user(username="ana", email="ana@example.com")
        user.password = old_hasher.encode(PASSWORD, old_hasher.salt())
        user.save(update_fields=["password"])

        response = self.client.post(
            reverse("auth-login"), {"username": "ana", "password": PASSWORD}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        user.refresh_from_db()
        self.assertTrue(user.password.startswith(OWASP_PARAMS))
