"""
Step 5 Moderation Form — moderator-side checklist and template context.

Distinct from ExamModerationModeratorRemark (return-to-lecturer workflow remarks)
and from ToS moderator signature fields on ExamModerationRequest.
"""

from __future__ import annotations

from typing import Any, Literal

from django.http import HttpRequest

from .models import ExamModerationRequest

# Keys stored in moderation_form_moderator_checklist (JSON).
# Values are "YES"/"NO" strings (kept as strings so we can enforce explicit choice).
ChecklistValue = Literal["YES", "NO"]

MODERATION_FORM_CHECKLIST_KEYS: tuple[str, ...] = (
    "answer_key_attached",
    "question_format_standard",
    "marks_distribution_ok",
    "language_difficulty_ok",
    "no_reuse_from_previous_exams",
    "clo_coverage_ok",
    "mapping_marking_scheme_clear",
)

MODERATION_FORM_CHECKLIST_LABELS: dict[str, str] = {
    "answer_key_attached": "Answer key with marking scheme is attached",
    "question_format_standard": "Question format follows the standard structure (e.g. Part A/B/C as applicable)",
    "marks_distribution_ok": "Summation and distribution of marks are correct and consistent",
    "language_difficulty_ok": "Language, clarity, and difficulty level are appropriate for the course level",
    "no_reuse_from_previous_exams": "No duplication/reuse from previous exams beyond department standards",
    "clo_coverage_ok": "Outcome/CLO coverage matches the declaration and ToS",
    "mapping_marking_scheme_clear": "Mapping and marking scheme are clear (CLOs, marks per question, etc.)",
}


def default_moderation_form_checklist() -> dict[str, str]:
    return {k: "" for k in MODERATION_FORM_CHECKLIST_KEYS}


def merged_checklist(stored: dict[str, Any] | None) -> dict[str, str]:
    base = default_moderation_form_checklist()
    if not stored or not isinstance(stored, dict):
        return base
    for k in MODERATION_FORM_CHECKLIST_KEYS:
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


def parse_checklist_from_post(post) -> dict[str, str]:
    """Radio names: mf5_ck_<key> values YES/NO."""
    out = default_moderation_form_checklist()
    for k in MODERATION_FORM_CHECKLIST_KEYS:
        v = (post.get(f"mf5_ck_{k}") or "").strip().upper()
        out[k] = v if v in ("YES", "NO") else ""
    return out


def build_step5_moderator_template_context(
    request: HttpRequest,
    req: ExamModerationRequest,
    *,
    moderator_review_page: bool,
) -> dict[str, Any]:
    """
    moderator_review_page: True only on exam_moderation_moderator_view for the assigned moderator.
    """
    merged = merged_checklist(req.moderation_form_moderator_checklist)
    can_edit = (
        moderator_review_page
        and req.status == "MODERATOR_ASSIGNED"
        and req.moderator_id == request.user.id
        and req.moderation_form_moderator_signature_id is None
    )
    checklist_rows = [
        {"key": k, "label": MODERATION_FORM_CHECKLIST_LABELS[k], "value": merged[k]}
        for k in MODERATION_FORM_CHECKLIST_KEYS
    ]
    return {
        "step5_moderator_checklist": merged,
        "step5_moderator_checklist_labels": MODERATION_FORM_CHECKLIST_LABELS,
        "step5_moderator_checklist_rows": checklist_rows,
        "step5_moderator_remarks": req.moderation_form_moderator_remarks or "",
        "step5_moderator_signed": bool(req.moderation_form_moderator_signature_id),
        "step5_moderator_signed_at": req.moderation_form_moderator_signed_at,
        "step5_moderator_can_edit": can_edit,
    }
