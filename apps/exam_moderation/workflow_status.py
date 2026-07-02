"""
Exam Moderation workflow status helpers (EM-SEC-1.1).

Semantic direction (migration 0014 and current views):
- SUBMITTED_TO_PROGRAM_COORDINATOR: package is with the Program Coordinator for review/approval.
- MODERATION_COMPLETED: legacy alias for the same phase (data migrated in 0014).
- MODERATION_APPROVED: PC has completed final approval (Step 5 / package sign-off).
"""

from __future__ import annotations

from .models import ExamModerationRequest

# PC is actively reviewing the moderation package (moderator has sent; PC not yet fully approved).
PC_PACKAGE_REVIEW_STATUSES: frozenset[str] = frozenset(
    {
        "SUBMITTED_TO_PROGRAM_COORDINATOR",
        "MODERATION_COMPLETED",
    }
)

PC_REVIEW_ACCESS_KEY_STATUSES: frozenset[str] = PC_PACKAGE_REVIEW_STATUSES


def status_is_pc_package_review(status: str) -> bool:
    return status in PC_PACKAGE_REVIEW_STATUSES


def moderator_has_sent_package_to_pc(req: ExamModerationRequest) -> bool:
    return bool(
        status_is_pc_package_review(req.status)
        and req.moderation_form_moderator_signature_id
        and not req.moderation_form_pc_signature_id
    )


def build_pc_review_banner_context(req: ExamModerationRequest) -> dict:
    if not moderator_has_sent_package_to_pc(req):
        return {"pc_review_banner_show": False, "pc_review_banner_message": ""}
    return {
        "pc_review_banner_show": True,
        "pc_review_banner_message": (
            "The moderator has sent this moderation package for your review. "
            "Use the shared package access key from the lecturer to unlock submission files, "
            "then complete Step 4 (ToS) and Step 5 before final approval."
        ),
    }
