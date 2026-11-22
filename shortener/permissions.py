from rest_framework import permissions


class IsOwnerOrReadOnly(permissions.BasePermission):
    """Only the owner may change or delete a URL; reads are allowed.

    In ShortURLViewSet this is a second safety net: get_queryset() already
    limits every action to the user's own URLs, so a non-owner gets 404
    before this check runs. It still matters if a queryset is ever widened
    (e.g. shared or team URLs), which is why its deny path is unit-tested
    directly in test_permissions.py.
    """

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return True
        return obj.owner_id == request.user.id
