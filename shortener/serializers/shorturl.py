import ipaddress
import re
from urllib.parse import urlsplit

from django.conf import settings
from django.http.request import split_domain_port
from django.utils import timezone
from django.utils.http import is_same_domain
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from shortener.models import ShortURL, Tag
from shortener.services.short_urls import create_short_url, update_short_url

ALIAS_PATTERN = re.compile(r"[A-Za-z0-9_-]{3,30}")
RESERVED_ALIASES = {"admin", "api", "static", "health", "docs", "metrics"}


class ShortURLSerializer(serializers.ModelSerializer):
    short_url = serializers.SerializerMethodField()
    tags: "serializers.SlugRelatedField[Tag]" = serializers.SlugRelatedField(
        many=True, slug_field="name", queryset=Tag.objects.all(), required=False
    )

    class Meta:
        model = ShortURL
        fields = [
            "original_url",
            "short_code",
            "custom_alias",
            "short_url",
            "tags",
            "is_active",
            "expires_at",
            "archived_at",
            "click_count",
            "title",
            "description",
            "favicon",
            "preview_status",
            "disabled_by_moderator",
            "created_at",
        ]
        read_only_fields = [
            "short_code",
            "click_count",
            "title",
            "description",
            "favicon",
            "preview_status",
            "disabled_by_moderator",
            "created_at",
            "archived_at",
        ]

    @extend_schema_field(OpenApiTypes.URI)
    def get_short_url(self, obj):
        code = obj.custom_alias or obj.short_code
        return self.context["request"].build_absolute_uri(f"/{code}/")

    def validate_original_url(self, value):
        """Apply this service's policy on top of URLField's format check.

        URLField has already confirmed the URL is well formed. Here we decide
        which well-formed URLs we accept. Whether the host exists or responds
        is deliberately not checked: that is reachability, it changes over
        time, and fetching user-supplied URLs server-side is an SSRF risk
        (handled by the preview service in Module 9).
        """
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise serializers.ValidationError("URLs can't contain control characters.")
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"}:
            raise serializers.ValidationError("Only http and https URLs can be shortened.")
        if parts.username or parts.password:
            raise serializers.ValidationError("URLs with embedded credentials aren't allowed.")
        if self._points_to_this_service(parts.hostname or ""):
            raise serializers.ValidationError("Links to this service can't be shortened.")
        return value

    def _points_to_this_service(self, hostname):
        """True for any name this service answers to, or a loopback address.

        Checks every ALLOWED_HOSTS pattern (a leading dot covers subdomains),
        not only the host of the current request, so a link created via
        localhost can't point at 127.0.0.1 and loop back to this service.
        """
        request_host, _ = split_domain_port(self.context["request"].get_host())
        patterns = [request_host, *(host for host in settings.ALLOWED_HOSTS if host != "*")]
        if any(is_same_domain(hostname, pattern.lower()) for pattern in patterns):
            return True
        try:
            return ipaddress.ip_address(hostname.strip("[]")).is_loopback
        except ValueError:
            return False

    def validate_custom_alias(self, value):
        if not value:
            return None
        if self.instance is not None and value == self.instance.custom_alias:
            return value  # unchanged, e.g. a PUT resending the current alias
        if not self.context["request"].user.is_premium:
            raise PermissionDenied("Custom aliases are a Premium feature.")
        if not ALIAS_PATTERN.fullmatch(value):
            raise serializers.ValidationError(
                "Use 3 to 30 letters, digits, hyphens or underscores."
            )
        if value.lower() in RESERVED_ALIASES:
            raise serializers.ValidationError("This alias is reserved.")
        clashes = ShortURL.objects.matching_code(value)
        if self.instance is not None:
            clashes = clashes.exclude(pk=self.instance.pk)
        if clashes.exists():
            raise serializers.ValidationError("This alias is already taken.")
        return value

    def validate_expires_at(self, value):
        if value is not None and value <= timezone.now():
            raise serializers.ValidationError("Expiry must be in the future.")
        return value

    def create(self, validated_data):
        return create_short_url(
            owner=self.context["request"].user,
            tags=validated_data.pop("tags", []),
            **validated_data,
        )

    def update(self, instance, validated_data):
        return update_short_url(instance, tags=validated_data.pop("tags", None), **validated_data)
