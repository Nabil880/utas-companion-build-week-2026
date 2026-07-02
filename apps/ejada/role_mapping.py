"""Map StaffProfile designation text to EjadaRoleTemplate.key values."""

from __future__ import annotations

from apps.accounts.models import StaffProfile

KEY_LECTURER = "lecturer"
KEY_INSTRUCTOR_ASSISTANT_INSTRUCTOR_TECHNICIAN = "instructor_assistant_instructor_technician"
KEY_PC_CT_HEAD_COMMITTEE = "pc_ct_head_committee"
KEY_SPECIALIST = "specialist"

ROLE_KEY_TO_TEMPLATE: dict[str, str] = {
    "LECTURER": KEY_LECTURER,
    "PROGRAM_COORDINATOR": KEY_PC_CT_HEAD_COMMITTEE,
    "HOU": KEY_PC_CT_HEAD_COMMITTEE,
    "CHIEF_T": KEY_INSTRUCTOR_ASSISTANT_INSTRUCTOR_TECHNICIAN,
}


def resolve_role_template_key(designation: str | None) -> str | None:
    """
    Return EjadaRoleTemplate.key for a staff designation, or None when no safe mapping exists.
    Most specific patterns are checked first.
    """
    text = (designation or "").strip().lower()
    if not text:
        return None

    if "specialist" in text:
        return KEY_SPECIALIST

    if any(token in text for token in ("instructor", "technician", "assistant instructor")):
        return KEY_INSTRUCTOR_ASSISTANT_INSTRUCTOR_TECHNICIAN

    if any(
        token in text
        for token in (
            "program coordinator",
            "head of committee",
            "committee head",
            "course tutor",
            "chief technician",
        )
    ) or text in {"pc", "ct"}:
        return KEY_PC_CT_HEAD_COMMITTEE

    if "head of unit" in text or text == "hou":
        return KEY_PC_CT_HEAD_COMMITTEE

    if "lecturer" in text or text in {"lec", "assistant professor", "associate professor"}:
        return KEY_LECTURER

    return None


def resolve_role_template_key_for_profile(profile: StaffProfile | None) -> str | None:
    """Designation first; fall back to StaffProfile.role.key only when designation is blank."""
    if not profile:
        return None
    key = resolve_role_template_key(profile.designation)
    if key:
        return key
    if (profile.designation or "").strip():
        return None
    role = getattr(profile, "role", None)
    if role and role.key:
        return ROLE_KEY_TO_TEMPLATE.get(role.key.strip().upper())
    return None
