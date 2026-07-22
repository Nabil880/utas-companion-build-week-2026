"""Display helpers for My Courses (H1C + H1F-A archives)."""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser

from django.db.models import Prefetch

from apps.accounts.role_policy import has_staff_profile
from apps.catalog.models import AcademicTermSequence
from apps.course_workspace.models import CourseOffering, CourseStaffAssignment
from apps.course_workspace.services import resolve_current_term


_ROLE_SORT = {
    CourseStaffAssignment.Role.COORDINATOR: 0,
    CourseStaffAssignment.Role.LECTURER: 1,
    CourseStaffAssignment.Role.INSTRUCTOR: 2,
}


@dataclass(frozen=True)
class MyCourseRow:
    offering: CourseOffering
    roles: tuple[str, ...]  # display labels, e.g. ("Coordinator",)
    role_keys: tuple[str, ...]
    display_code: str = ""  # role-aware code (Instructor → code+"P")


@dataclass(frozen=True)
class MyCoursesTermSection:
    term: AcademicTermSequence
    is_current: bool
    rows: tuple[MyCourseRow, ...]


def list_assigned_offerings_for_user(user: AbstractBaseUser | None):
    """
    Offerings where the user has an active CourseStaffAssignment.

    Distinct from list_offerings_for_user (which also includes PC/HoU manage scope).
    My Courses lists assignments only.
    """
    base = CourseOffering.objects.select_related("course", "term").prefetch_related(
        Prefetch(
            "staff_assignments",
            queryset=CourseStaffAssignment.objects.filter(is_active=True).select_related(
                "staff_profile"
            ),
        ),
    )
    if not user or not getattr(user, "is_authenticated", False):
        return base.none()
    if not has_staff_profile(user) and not getattr(user, "is_superuser", False):
        return base.none()
    if not has_staff_profile(user):
        # Superuser with no staff profile: no personal assignments.
        return base.none()
    return (
        base.filter(
            staff_assignments__staff_profile=user.staff_profile,
            staff_assignments__is_active=True,
        )
        .distinct()
        .order_by("-term__semester_number", "course__code")
    )


def _roles_for_user_on_offering(user: AbstractBaseUser, offering: CourseOffering) -> list[CourseStaffAssignment]:
    if not has_staff_profile(user):
        return []
    assignments = [
        a
        for a in offering.staff_assignments.all()
        if a.is_active and a.staff_profile_id == user.staff_profile.pk
    ]
    assignments.sort(key=lambda a: _ROLE_SORT.get(a.role, 99))
    return assignments


def _my_course_row_for(user, offering: CourseOffering) -> MyCourseRow | None:
    from apps.course_workspace.role_display import get_course_display_code_for_roles

    assignments = _roles_for_user_on_offering(user, offering)
    if not assignments:
        return None
    role_keys = tuple(a.role for a in assignments)
    return MyCourseRow(
        offering=offering,
        roles=tuple(a.get_role_display() for a in assignments),
        role_keys=role_keys,
        display_code=get_course_display_code_for_roles(
            offering.course.code if offering.course_id else "",
            role_keys,
        ),
    )


def build_my_courses_term_sections(user: AbstractBaseUser | None) -> list[MyCoursesTermSection]:
    """Group the user's assigned offerings by term (current term first)."""
    if not user or not getattr(user, "is_authenticated", False):
        return []

    offerings = list(list_assigned_offerings_for_user(user))
    if not offerings:
        return []

    current = resolve_current_term()
    current_id = current.pk if current is not None else None

    by_term: dict[int, list[CourseOffering]] = {}
    term_map: dict[int, AcademicTermSequence] = {}
    for offering in offerings:
        tid = offering.term_id
        by_term.setdefault(tid, []).append(offering)
        term_map[tid] = offering.term

    def term_sort_key(term_id: int) -> tuple:
        term = term_map[term_id]
        is_current = 0 if term_id == current_id else 1
        archived_boost = 0 if term.is_active else 1
        return (is_current, archived_boost, -(term.semester_number or 0))

    sections: list[MyCoursesTermSection] = []
    for term_id in sorted(by_term.keys(), key=term_sort_key):
        term = term_map[term_id]
        rows: list[MyCourseRow] = []
        for offering in sorted(by_term[term_id], key=lambda o: o.course.code):
            row = _my_course_row_for(user, offering)
            if row is None:
                continue
            rows.append(row)
        if rows:
            sections.append(
                MyCoursesTermSection(
                    term=term,
                    is_current=(term_id == current_id),
                    rows=tuple(rows),
                )
            )
    return sections


def split_my_courses_current_and_archives(
    user: AbstractBaseUser | None,
) -> tuple[list[MyCoursesTermSection], list[MyCoursesTermSection]]:
    """
    Current-term ACTIVE offerings vs Archives (archived offerings + previous terms).
    """
    sections = build_my_courses_term_sections(user)
    current_sections: list[MyCoursesTermSection] = []
    archive_sections: list[MyCoursesTermSection] = []
    for section in sections:
        if section.is_current:
            active_rows = tuple(
                r
                for r in section.rows
                if r.offering.status == CourseOffering.Status.ACTIVE
            )
            archived_rows = tuple(
                r
                for r in section.rows
                if r.offering.status == CourseOffering.Status.ARCHIVED
            )
            if active_rows:
                current_sections.append(
                    MyCoursesTermSection(
                        term=section.term,
                        is_current=True,
                        rows=active_rows,
                    )
                )
            if archived_rows:
                archive_sections.append(
                    MyCoursesTermSection(
                        term=section.term,
                        is_current=False,
                        rows=archived_rows,
                    )
                )
        else:
            archive_sections.append(section)
    return current_sections, archive_sections
