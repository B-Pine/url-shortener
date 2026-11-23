from django.db import transaction
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken


def change_password(user, new_password):
    """Set a new password and sign the user out everywhere.

    Access tokens stop working through CHECK_REVOKE_TOKEN (they carry a hash
    of the old password). Refresh tokens are blacklisted here explicitly, in
    the same transaction as the password change.
    """
    with transaction.atomic():
        user.set_password(new_password)
        user.save(update_fields=["password"])
        still_valid = OutstandingToken.objects.filter(user=user, blacklistedtoken__isnull=True)
        BlacklistedToken.objects.bulk_create(
            [BlacklistedToken(token=token) for token in still_valid], ignore_conflicts=True
        )
