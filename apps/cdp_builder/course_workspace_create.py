"""
COURSE-WORKSPACE-H1E: restrict CDP draft creation to current-term Course Coordinators.

Uses Course Workspace current-term resolution (H1D-B) and active COORDINATOR
assignments. Does not add a CourseOffering FK on CDPDocument.
"""

from __future__ import annotations

import copy

from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.role_policy import has_staff_profile
from apps.catalog.term_sequence import TERM_LABELS
from apps.cdp_builder.cdp_branch_scope import branch_for_cdp_creator
from apps.course_workspace.models import CourseOffering, CourseStaffAssignment
from apps.course_workspace.services import resolve_current_term_result
from apps.final_year_projects.term_resolution import _academic_year_from_term_row

CDP_NO_ACTIVE_TERM = (
    "No active academic term is configured. "
    "Please contact the system administrator before creating a CDP."
)

CDP_NO_COORDINATOR_ASSIGNMENT = (
    "No current-semester course has been assigned to you as Course Coordinator. "
    "Please contact your Program Coordinator if you believe a course should appear here."
)

WORKSPACE_TERM_INHERITED_KEY = "workspace_term_inherited"
WORKSPACE_OFFERING_ID_KEY = "workspace_offering_id"


def academic_year_from_offering_term(offering: CourseOffering) -> str:
    """Map offering.term to CDP academic_year (e.g. 2025-26)."""
    year = _academic_year_from_term_row(offering.term)
    if year:
        return year
    # Summer / unexpected term_code: fall back to calendar year span from term.year
    y = int(offering.term.year)
    return f"{y}-{str(y + 1)[-2:]}"


def semester_term_from_offering(offering: CourseOffering) -> str:
    """Return Fall / Spring / Summer for CDP semester_term / semester fields."""
    return TERM_LABELS.get(offering.term.term_code, "") or (offering.term.term_label or "")


def offering_choice_label(offering: CourseOffering) -> str:
    course = offering.course
    term = offering.term
    year = academic_year_from_offering_term(offering)
    parts = [
        course.code,
        course.title,
        term.term_label or semester_term_from_offering(offering),
        year,
    ]
    return " — ".join(p for p in parts if p)


def list_eligible_offerings_for_cdp_create(
    user: AbstractBaseUser | None,
) -> tuple[list[CourseOffering], str]:
    """
    Return ``(offerings, error_message)`` eligible for CDP create.

    Empty offerings with a non-empty error means create must be blocked
    (no term, or no coordinator assignments). Superusers are not filtered here;
    callers keep the catalog path for them.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return [], CDP_NO_COORDINATOR_ASSIGNMENT

    term, _term_err = resolve_current_term_result()
    if term is None:
        return [], CDP_NO_ACTIVE_TERM

    if not has_staff_profile(user):
        return [], CDP_NO_COORDINATOR_ASSIGNMENT

    creator_branch = branch_for_cdp_creator(user)
    if not creator_branch:
        # Branch gate is handled separately by assert_creator_may_create_cdp.
        return [], ""

    qs = (
        CourseOffering.objects.filter(
            status=CourseOffering.Status.ACTIVE,
            term=term,
            branch=creator_branch,
            staff_assignments__staff_profile=user.staff_profile,
            staff_assignments__is_active=True,
            staff_assignments__role=CourseStaffAssignment.Role.COORDINATOR,
        )
        .select_related("course", "term")
        .distinct()
        .order_by("course__code", "specialization")
    )
    offerings = list(qs)
    if not offerings:
        return [], CDP_NO_COORDINATOR_ASSIGNMENT
    return offerings, ""


def get_eligible_offering_for_cdp_create(
    user: AbstractBaseUser | None,
    *,
    offering_id: int | str | None,
) -> CourseOffering | None:
    """Return the offering if the user may create a CDP for it; else None."""
    if offering_id is None or offering_id == "":
        return None
    try:
        oid = int(offering_id)
    except (TypeError, ValueError):
        return None
    offerings, _err = list_eligible_offerings_for_cdp_create(user)
    for offering in offerings:
        if offering.pk == oid:
            return offering
    return None


def apply_offering_term_to_cdp_data(data: dict, offering: CourseOffering) -> dict:
    """Stamp semester_term and workspace inheritance markers onto CDP JSON data."""
    out = dict(data) if isinstance(data, dict) else {}
    out["semester_term"] = semester_term_from_offering(offering)
    out[WORKSPACE_TERM_INHERITED_KEY] = True
    out[WORKSPACE_OFFERING_ID_KEY] = offering.pk
    return out


def cdp_workspace_term_inherited(doc) -> bool:
    """True when this CDP was created from a Course Workspace offering (H1E)."""
    data = doc.data if isinstance(getattr(doc, "data", None), dict) else {}
    if data.get(WORKSPACE_TERM_INHERITED_KEY):
        return True
    if data.get(WORKSPACE_OFFERING_ID_KEY):
        return True
    return False


def preserve_workspace_create_keys(old_data: dict, parsed: dict) -> dict:
    """Keep H1E markers across edit saves (parse_cdp_post rebuilds from defaults)."""
    out = dict(parsed)
    for key in (WORKSPACE_TERM_INHERITED_KEY, WORKSPACE_OFFERING_ID_KEY):
        if key in old_data:
            out[key] = copy.deepcopy(old_data[key])
    return out
