"""Shared CDP test helpers (branch-aware creators)."""

from __future__ import annotations

from django.contrib.auth import get_user_model

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch

User = get_user_model()


def ensure_cdp_creator_staff_profile(
    user: User,
    *,
    branch: str = UtasBranch.MUSCAT,
    name: str | None = None,
    office: str = "",
    extension: str = "",
) -> StaffProfile:
    """Ensure user has StaffProfile.branch so CDP create/edit gates pass."""
    display_name = (name or user.get_full_name() or user.username or "").strip()
    profile, created = StaffProfile.objects.get_or_create(
        user=user,
        defaults={
            "name": display_name,
            "email": user.email or "",
            "office": office,
            "extension": extension,
            "branch": branch,
        },
    )
    if not created:
        updates = []
        if not (profile.branch or "").strip():
            profile.branch = branch
            updates.append("branch")
        if not (profile.name or "").strip() and display_name:
            profile.name = display_name
            updates.append("name")
        if updates:
            profile.save(update_fields=updates)
    return profile
