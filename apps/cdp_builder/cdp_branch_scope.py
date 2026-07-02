"""
Branch-scoped CDP delivery identity (Phase 1).

Branch is set at creation from the creator's StaffProfile.branch — not from catalog Course.branch.
"""

from __future__ import annotations

from apps.accounts.models import StaffProfile
from apps.cdp_builder.models import CDPDocument
from apps.final_results.term_from_cdp import normalize_semester_value

CDP_BRANCH_ASSIGNMENT_ERROR = (
    "Your staff profile does not have a branch assigned. "
    "Please contact the administrator before creating a CDP."
)

CDP_DUPLICATE_DELIVERY_ERROR = (
    "A CDP for this course, semester, academic year, and branch already exists."
)


def branch_for_cdp_creator(user) -> str | None:
    """
    Return the branch to stamp on a new CDP for ``user``, or None if creation must be blocked.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return None
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return None
    branch = (profile.branch or "").strip()
    return branch or None


def effective_semester_term_for_doc(doc: CDPDocument) -> str:
    """Operational term key for duplicate checks (semester_term preferred; exclude creation-date placeholder)."""
    data = doc.data if isinstance(doc.data, dict) else {}
    term = (data.get("semester_term") or "").strip()
    if term:
        return term
    return normalize_semester_value(doc.semester or "")


def find_conflicting_cdp(
    *,
    course_code: str,
    academic_year: str,
    branch: str,
    semester_term: str = "",
    exclude_id: int | None = None,
) -> CDPDocument | None:
    """
    Return an existing non-rejected CDP with the same delivery identity, if any.

    ``branch`` must match exactly (including NULL legacy rows only when branch is empty).
    """
    code = (course_code or "").strip()
    year = (academic_year or "").strip()
    branch_val = (branch or "").strip()
    target_term = (semester_term or "").strip()
    if not code or not year:
        return None

    qs = CDPDocument.objects.filter(
        course_code__iexact=code,
        academic_year=year,
    ).exclude(status="REJECTED")
    if branch_val:
        qs = qs.filter(branch=branch_val)
    else:
        qs = qs.filter(branch="")
    if exclude_id is not None:
        qs = qs.exclude(pk=exclude_id)

    for doc in qs.iterator():
        if effective_semester_term_for_doc(doc) == target_term:
            return doc
    return None


def assert_creator_may_create_cdp(user) -> str:
    """Return branch string or raise ValueError with staff-facing message."""
    branch = branch_for_cdp_creator(user)
    if not branch:
        raise ValueError(CDP_BRANCH_ASSIGNMENT_ERROR)
    return branch
