"""COURSE-WORKSPACE-H2C-A-E — role-aware course display helpers.

Instructor sees a practical-side "P" suffix on the course code for staff-facing
cards. The catalog Course.code and CourseOffering identity are never mutated.
"""

from __future__ import annotations

from apps.course_workspace.models import CourseStaffAssignment

ROLE_COORDINATOR = CourseStaffAssignment.Role.COORDINATOR
ROLE_LECTURER = CourseStaffAssignment.Role.LECTURER
ROLE_INSTRUCTOR = CourseStaffAssignment.Role.INSTRUCTOR

_ROLE_PRIORITY = {
    ROLE_COORDINATOR: 0,
    ROLE_LECTURER: 1,
    ROLE_INSTRUCTOR: 2,
}


def primary_role_key(role_keys) -> str | None:
    """Return the highest-priority role among assignment role keys."""
    keys = [str(k or "").strip().upper() for k in (role_keys or []) if k]
    if not keys:
        return None
    return min(keys, key=lambda k: _ROLE_PRIORITY.get(k, 99))


def get_course_display_code_for_role(course_code: str, role_key: str | None) -> str:
    """
    Staff-facing course code.

    Instructor → ``{code}P`` (practical side). Coordinator / Lecturer → original code.
    """
    code = (course_code or "").strip()
    if not code:
        return code
    if (role_key or "").strip().upper() == ROLE_INSTRUCTOR:
        if code.upper().endswith("P"):
            return code
        return f"{code}P"
    return code


def get_course_display_code_for_assignment(assignment) -> str:
    """Display code for a single CourseStaffAssignment."""
    code = ""
    if assignment is not None and getattr(assignment, "offering_id", None):
        offering = assignment.offering
        if offering is not None and offering.course_id:
            code = offering.course.code or ""
    role = getattr(assignment, "role", None) if assignment is not None else None
    return get_course_display_code_for_role(code, role)


def get_course_display_code_for_roles(course_code: str, role_keys) -> str:
    return get_course_display_code_for_role(course_code, primary_role_key(role_keys))


def primary_role_for_staff_on_offering(offering, staff_profile) -> str | None:
    """Highest-priority active assignment role for a staff member on an offering."""
    if offering is None or staff_profile is None:
        return None
    roles = list(
        offering.staff_assignments.filter(
            staff_profile=staff_profile,
            is_active=True,
        ).values_list("role", flat=True)
    )
    return primary_role_key(roles)


def followup_topic_source_for_role(role_key: str | None) -> str:
    """Coordinator/Lecturer → theory; Instructor → practical."""
    if (role_key or "").strip().upper() == ROLE_INSTRUCTOR:
        return "practical"
    return "theory"
