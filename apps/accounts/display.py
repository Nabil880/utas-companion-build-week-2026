"""Staff-facing display helpers for User / StaffProfile identity."""

from __future__ import annotations

from typing import Any


def get_staff_display_name(user: Any) -> str:
    """
    Preferred staff-facing name for a Django User.

    Order:
    1. linked StaffProfile.name if non-empty
    2. user.get_full_name() if non-empty
    3. user.username
    """
    if user is None:
        return ""

    profile = None
    try:
        from apps.accounts.models import StaffProfile

        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        profile = None
    except AttributeError:
        profile = None

    if profile is not None:
        name = (getattr(profile, "name", None) or "").strip()
        if name:
            return name

    get_full = getattr(user, "get_full_name", None)
    if callable(get_full):
        full = (get_full() or "").strip()
        if full:
            return full

    return (getattr(user, "username", None) or "").strip()
