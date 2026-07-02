"""StaffProfile mobile number helper (ACC-R1)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser

from .models import StaffProfile


def get_staff_mobile_number(user_or_profile) -> str:
    """
    Return a staff member's mobile number, or blank when unavailable.

    Accepts User (with optional staff_profile) or StaffProfile.
    """
    if user_or_profile is None:
        return ""
    if isinstance(user_or_profile, StaffProfile):
        return (user_or_profile.mobile_number or "").strip()
    if isinstance(user_or_profile, AbstractBaseUser):
        profile = getattr(user_or_profile, "staff_profile", None)
        if profile is None:
            try:
                profile = user_or_profile.staff_profile
            except StaffProfile.DoesNotExist:
                return ""
        return (getattr(profile, "mobile_number", "") or "").strip()
    mobile = getattr(user_or_profile, "mobile_number", None)
    if mobile is not None:
        return (mobile or "").strip()
    return ""
