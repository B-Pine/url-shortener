from urllib.parse import urlsplit

from rest_framework import serializers

from shortener.models import ShortURL, Tag
from shortener.services.short_urls import create_short_url


class ShortURLSerializer(serializers.ModelSerializer):
    short_url = serializers.SerializerMethodField()
    tags: "serializers.SlugRelatedField[Tag]" = serializers.SlugRelatedField(
        many=True, read_only=True, slug_field="name"
    )

    class Meta:
        model = ShortURL
        fields = [
            "original_url",
            "short_code",
            "short_url",
            "tags",
            "is_active",
            "expires_at",
            "click_count",
            "created_at",
        ]
        read_only_fields = ["short_code", "click_count", "created_at"]

    def get_short_url(self, obj):
        return self.context["request"].build_absolute_uri(f"/{obj.short_code}/")

    def create(self, validated_data):
        return create_short_url(
            validated_data["original_url"],
            owner=self.context["request"].user,
        )

    def validate_original_url(self, value):
        """Apply this service's policy on top of URLField's format check.

        URLField has already confirmed the URL is well formed. Here we decide
        which well-formed URLs we accept. Whether the host exists or responds
        is deliberately not checked: that is reachability, it changes over
        time, and fetching user-supplied URLs server-side is an SSRF risk
        (handled by the preview service in Module 9).
        """
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"}:
            raise serializers.ValidationError("Only http and https URLs can be shortened.")

        own_host = self.context["request"].get_host().split(":")[0]
        if parts.hostname == own_host:
            raise serializers.ValidationError("Links to this service can't be shortened.")

        return value
