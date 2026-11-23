from rest_framework.permissions import BasePermission


class IsPremium(BasePermission):
    """Premium and Admin tiers only (User.is_premium).

    A view-level check (has_permission), so it runs before any object lookup:
    a Free user gets 403 without learning whether a short code exists.
    """

    message = "This feature requires a Premium account."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_premium)
