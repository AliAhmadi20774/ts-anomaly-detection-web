from rest_framework.permissions import BasePermission


class SuperuserOnly(BasePermission):
    """Allow access only to active superusers (system administrators)."""

    def has_permission(self, request, view) -> bool:
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and user.is_superuser)
