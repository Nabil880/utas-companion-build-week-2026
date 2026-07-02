"""
Step 5 Moderation Form — Program Coordinator checklist, remarks, signature, package completion.

Distinct from moderator Step 5 fields, ToS signatures, and workflow return remarks.
"""

from __future__ import annotations

from typing import Any, Literal

from django.http import HttpRequest

from .models import ExamModerationRequest
from .workflow_status import status_is_pc_package_review

MODERATION_FORM_PC_CHECKLIST_KEYS: tuple[str, ...] = (
    "on_time_submitted_for_moderation",
    "package_documents_complete",
    "tos_and_outcomes_attached",
    "marks_distribution_ok",
    "front_page_layout_ok",
    "moderator_signed_where_required",
    "outcome_coverage_ok",
)

MODERATION_FORM_PC_CHECKLIST_LABELS: dict[str, str] = {
    "on_time_submitted_for_moderation": "Question paper submitted for moderation within the due date",
    "package_documents_complete": "Question paper is moderated and includes all required supporting documents",
    "tos_and_outcomes_attached": "Table of Specifications and course outcomes/copy of outcomes are included",
    "marks_distribution_ok": "Distribution of marks across parts/sections is correct (Part A/B/C as applicable)",
    "front_page_layout_ok": "Front page layout is complete and accurate (course code/title/date, level/specialization/sections, etc.)",
    "moderator_signed_where_required": "Moderator has signed where required (ToS and Step 5 moderation form)",
    "outcome_coverage_ok": "Outcome/CLO coverage is consistent with the declaration and ToS",
}


ChecklistValue = Literal["YES", "NO"]


def default_pc_checklist() -> dict[str, str]:
    return {k: "" for k in MODERATION_FORM_PC_CHECKLIST_KEYS}


def merged_pc_checklist(stored: dict[str, Any] | None) -> dict[str, str]:
    base = default_pc_checklist()
    if not stored or not isinstance(stored, dict):
        return base
    for k in MODERATION_FORM_PC_CHECKLIST_KEYS:
        if k in stored:
            v = stored.get(k)
            # Back-compat for older boolean storage.
            if v is True:
                base[k] = "YES"
            elif v is False:
                base[k] = "NO"
            else:
                s = str(v).strip().upper()
                base[k] = s if s in ("YES", "NO") else ""
    return base


def parse_pc_checklist_from_post(post) -> dict[str, str]:
    """Radio names: mf5_pc_ck_<key> values YES/NO."""
    out = default_pc_checklist()
    for k in MODERATION_FORM_PC_CHECKLIST_KEYS:
        v = (post.get(f"mf5_pc_ck_{k}") or "").strip().upper()
        out[k] = v if v in ("YES", "NO") else ""
    return out


def pc_checklist_signoff_error_message(pc_checklist: dict[str, str]) -> str | None:
    """Human-readable error when PC checklist blocks sign-off, or None if OK."""
    missing = [k for k in MODERATION_FORM_PC_CHECKLIST_KEYS if not pc_checklist.get(k)]
    if missing:
        labels = [MODERATION_FORM_PC_CHECKLIST_LABELS[k] for k in missing]
        if len(labels) == 1:
            return (
                "Before approving, mark Yes for every Program Coordinator checklist item. "
                f"Still unanswered: {labels[0]}"
            )
        return (
            "Before approving, mark Yes for every Program Coordinator checklist item. "
            "Still unanswered: " + "; ".join(labels)
        )
    non_yes = [k for k in MODERATION_FORM_PC_CHECKLIST_KEYS if pc_checklist.get(k) != "YES"]
    if non_yes:
        labels = [MODERATION_FORM_PC_CHECKLIST_LABELS[k] for k in non_yes]
        return (
            "All Program Coordinator checklist items must be marked Yes before final approval. "
            "Review: " + "; ".join(labels)
        )
    return None


def build_step5_pc_template_context(
    request: HttpRequest,
    req: ExamModerationRequest,
    *,
    pc_review_page: bool,
    pc_tos_signoff_ok: bool,
) -> dict[str, Any]:
    """
    pc_review_page: True only on exam_moderation_review for the assigned Program Coordinator.
    """
    merged = merged_pc_checklist(req.moderation_form_pc_checklist)
    is_pc = req.program_coordinator_id == request.user.id
    moderator_step5_done = bool(req.moderation_form_moderator_signature_id)
    pc_signed = bool(req.moderation_form_pc_signature_id)
    can_edit = (
        pc_review_page
        and is_pc
        and status_is_pc_package_review(req.status)
        and moderator_step5_done
        and not pc_signed
    )
    package_complete = pc_signed
    checklist_rows = [
        {"key": k, "label": MODERATION_FORM_PC_CHECKLIST_LABELS[k], "value": merged[k]}
        for k in MODERATION_FORM_PC_CHECKLIST_KEYS
    ]
    return {
        "step5_pc_checklist_rows": checklist_rows,
        "step5_pc_remarks": req.moderation_form_pc_remarks or "",
        "step5_pc_signed": pc_signed,
        "step5_pc_signed_at": req.moderation_form_pc_signed_at,
        "step5_pc_can_edit": can_edit,
        "step5_moderation_package_complete": package_complete,
        "step5_pc_needs_moderator_step5": req.status in ("MODERATOR_ASSIGNED", "MODERATOR_COMPLETED") and not moderator_step5_done,
        "step5_pc_needs_pc_tos": False,
        "step5_pc_viewer_is_pc": is_pc,
    }
