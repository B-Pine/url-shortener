from rest_framework import serializers

from accounts.models import User
from shortener.models import ShortURL
from shortener.services.short_urls import update_short_url


class ModerationURLSerializer(serializers.ModelSerializer):
    """What a moderator sees of any user's URL. Only is_active can be changed."""

    owner: "serializers.SlugRelatedField[User]" = serializers.SlugRelatedField(
        slug_field="username", read_only=True
    )

    class Meta:
        model = ShortURL
        fields = [
            "short_code",
            "custom_alias",
            "original_url",
            "owner",
            "is_active",
            "expires_at",
            "archived_at",
            "click_count",
            "created_at",
        ]
        read_only_fields = [field for field in fields if field != "is_active"]

    def update(self, instance, validated_data):
        # Same service as the owner's API, marked as a moderator decision: it sets
        # or clears disabled_by_moderator, so the owner can't undo it.
        return update_short_url(instance, by_moderator=True, **validated_data)
