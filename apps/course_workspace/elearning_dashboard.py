"""COURSE-WORKSPACE-H2C-A-C — Dashboard My Tasks signal for Student E-learning Verification.

Assigned staff see a reminder once Week 10 has opened and at least one of the
three verification items (cf13/cf14/cf15) is still Pending or Not OK. Calculated
on demand; no background jobs and no page-view audit.
"""

from __future__ import annotations

from apps.accounts.role_policy import has_staff_profile
from apps.course_workspace.course_file_audit_constants import SYSTEM_AVAILABLE
from apps.course_workspace.elearning_verification_services import (
    get_elearning_readiness_for_offering,
    get_verification,
    is_elearning_verification_open_for_week10,
)
from apps.course_workspace.models import CourseElearningVerification, CourseOffering


def _current_term():
    from apps.course_workspace.services import resolve_current_term_result

    term, _err = resolve_current_term_result()
    return term


def elearning_verification_due_dashboard_items(user):
    """Assigned staff offerings where Week 10 is open and verification is incomplete."""
    rows = []
    if not user or not getattr(user, "is_authenticated", False):
        return rows
    if not has_staff_profile(user):
        return rows
    term = _current_term()
    if term is None:
        return rows
    profile = user.staff_profile

    offerings = (
        CourseOffering.objects.filter(
            term=term,
            status=CourseOffering.Status.ACTIVE,
            staff_assignments__staff_profile=profile,
            staff_assignments__is_active=True,
        )
        .select_related("course", "term")
        .distinct()
    )
    for offering in offerings[:50]:
        if not is_elearning_verification_open_for_week10(offering).is_open:
            continue
        verification = get_verification(offering, profile)
        if (
            verification is not None
            and verification.status == CourseElearningVerification.Status.CLOSED
        ):
            continue
        readiness = get_elearning_readiness_for_offering(offering, profile)
        statuses = [info["system_status"] for info in readiness.values()]
        if statuses and all(s == SYSTEM_AVAILABLE for s in statuses):
            continue
        rows.append(
            (
                offering.created_at,
                {
                    "type": "course_elearning_verification",
                    "offering": offering,
                },
            )
        )
    return rows
