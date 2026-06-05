"""
Single read path for effective roles when both StaffProfile.role and UserRole exist.

Precedence (narrow, explicit):
1. If the user has a StaffProfile with role_id set, use that Role (admin-curated).
2. Otherwise, if any UserRole rows exist, use the first by role__key (stable, deterministic).
3. Otherwise, no effective role.

Canonical "first user for role X" (e.g. default Program Coordinator):
1. First StaffProfile with role__key = X (by pk), else
2. First UserRole with role__key = X (by pk).

This matches exam moderation's StaffProfile-first lookup while still resolving legacy CDP UserRole-only PCs.
"""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.models import Role, StaffProfile, UserRole


def get_effective_role_key(user: AbstractBaseUser | None) -> str | None:
    """Return the effective role key for permission/UI, or None."""
    role = get_effective_role(user)
    return role.key if role else None


def get_effective_role(user: AbstractBaseUser | None) -> Role | None:
    """Return the effective Role instance for display and branching, or None."""
    if not user or not getattr(user, "is_authenticated", False):
        return None
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        profile = None
    if profile is not None and profile.role_id:
        return profile.role
    ur = (
        UserRole.objects.filter(user=user)
        .select_related("role")
        .order_by("role__key")
        .first()
    )
    return ur.role if ur else None


def user_effective_role_in(user: AbstractBaseUser | None, *role_keys: str) -> bool:
    """True if get_effective_role_key(user) is one of role_keys."""
    k = get_effective_role_key(user)
    return k is not None and k in role_keys


def get_first_user_for_role_key(role_key: str):
    """
    One canonical User for a role (e.g. default PC on new exam moderation requests).
    StaffProfile first, then UserRole.
    """
    profile = (
        StaffProfile.objects.filter(role__key=role_key)
        .select_related("user")
        .order_by("pk")
        .first()
    )
    if profile:
        return profile.user
    ur = (
        UserRole.objects.filter(role__key=role_key)
        .select_related("user")
        .order_by("pk")
        .first()
    )
    return ur.user if ur else None
