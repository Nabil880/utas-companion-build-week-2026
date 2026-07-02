"""Branch-scoped staff choices for exam forms invigilator fields (INV-R1)."""

from __future__ import annotations

import json

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch

from .footer_context import resolve_moderation_branch
from .models import ExamModerationRequest

INVIGILATOR_MANUAL_KEYS = (
    "invigilator_1_name",
    "invigilator_2_name",
)

INVIGILATOR_STAFF_ID_FIELDS = (
    ("invigilator_1_staff_id", "invigilator_1_name", "First invigilator"),
    ("invigilator_2_staff_id", "invigilator_2_name", "Second invigilator"),
)


def resolve_exam_forms_branch(req: ExamModerationRequest) -> str:
    """
    Campus branch for invigilator staff scoping.

    Uses moderation creator StaffProfile.branch, then owner profile branch.
    Falls back to Muscat for legacy requests without branch data.
    """
    branch = resolve_moderation_branch(req)
    if branch:
        return branch
    owner_profile = getattr(req.owner, "staff_profile", None)
    if owner_profile and getattr(owner_profile, "branch", None):
        return (owner_profile.branch or "").strip()
    return UtasBranch.MUSCAT


def invigilator_staff_queryset(req: ExamModerationRequest):
    """
    Active staff profiles eligible as invigilators for this moderation request.

    Scoped to the request branch only (department filter omitted — names are not
    reliably comparable across catalog vs StaffProfile). Superusers receive the
    same branch-filtered list as other exam-forms users.
    """
    branch = resolve_exam_forms_branch(req)
    qs = StaffProfile.objects.select_related("user").filter(user__is_active=True)
    if branch:
        qs = qs.filter(branch=branch)
    return qs.order_by("name", "user__username")


def invigilator_staff_choices(req: ExamModerationRequest) -> list[dict]:
    """Searchable-select payload: id (user pk), name (stored in manual_fields_json), label (display)."""
    choices: list[dict] = []
    for profile in invigilator_staff_queryset(req):
        name = (profile.name or profile.user.get_full_name() or profile.user.username).strip()
        label_bits = [name]
        if profile.designation:
            label_bits.append(profile.designation)
        choices.append(
            {
                "id": profile.user_id,
                "name": name,
                "label": " · ".join(bit for bit in label_bits if bit),
            }
        )
    return choices


def invigilator_staff_choices_json(req: ExamModerationRequest) -> str:
    return json.dumps(invigilator_staff_choices(req))


def match_invigilator_staff_id(stored_name: str, choices: list[dict]) -> str:
    """Best-effort map a legacy stored display name to a scoped staff user id."""
    name = (stored_name or "").strip()
    if not name:
        return ""
    lowered = name.casefold()
    for choice in choices:
        if (choice.get("name") or "").strip().casefold() == lowered:
            return str(choice["id"])
    return ""


def invigilator_initial_selection(stored_name: str, choices: list[dict]) -> dict[str, str]:
    """Alpine.js initial state for a searchable invigilator field."""
    staff_id = match_invigilator_staff_id(stored_name, choices)
    if staff_id:
        for choice in choices:
            if str(choice["id"]) == staff_id:
                return {"id": staff_id, "label": choice["label"]}
    if (stored_name or "").strip():
        return {"id": "", "label": (stored_name or "").strip()}
    return {"id": "", "label": ""}
