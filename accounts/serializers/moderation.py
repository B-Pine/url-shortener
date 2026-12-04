from rest_framework import serializers

from accounts.models import User

CHANGEABLE_TIERS = {User.Tier.FREE, User.Tier.PREMIUM}


class UserTierSerializer(serializers.ModelSerializer):
    """Moderators move users between Free and Premium, nothing else.

    Admin accounts (including the moderator's own) are managed only in the
    Django admin by a superuser, so a stolen admin token can't create admins.
    """

    class Meta:
        model = User
        fields = ["id", "username", "email", "tier", "date_joined"]
        read_only_fields = ["id", "username", "email", "date_joined"]

    def validate_tier(self, value):
        if value not in CHANGEABLE_TIERS:
            raise serializers.ValidationError("Only Free and Premium can be assigned here.")
        if self.instance is not None and self.instance.tier == User.Tier.ADMIN:
            raise serializers.ValidationError("Admin accounts are managed in the Django admin.")
        return value
