"""
Section ownership and course-coordinator identity for Course Grade Analysis (Phase CGA-2A).

Helpers only — no section contribution workflow or view wiring yet.
"""

from __future__ import annotations

from django.contrib.auth.models import User

from apps.cdp_builder.access import (
    _user_matches_cdp_staff_row,
    user_is_cdp_signature_staff,
)
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry


def normalize_section_label(value) -> str:
    """
    Canonical section key for roster rows and CDP schedule entries.

    - Strips whitespace; None/empty -> "".
    - All-digit values normalize via int ("01" -> "1", "001" -> "1").
    - Non-numeric labels are preserved as trimmed literals ("1A", "Section B").
    """
    s = (value or "").strip() if value is not None else ""
    if not s:
        return ""
    if s.isdigit():
        return str(int(s))
    return s


def _explicit_sections_from_faculty_row(row: dict) -> frozenset[str]:
    """Schedule entries with explicit non-empty section only (ignore days/time-only slots)."""
    schedule = row.get("schedule") or []
    if not isinstance(schedule, list):
        return frozenset()
    sections: set[str] = set()
    for entry in schedule:
        if not isinstance(entry, dict):
            continue
        normalized = normalize_section_label(entry.get("section"))
        if normalized:
            sections.add(normalized)
    return frozenset(sections)


def _user_for_cdp_faculty_row(row: dict) -> User | None:
    if not isinstance(row, dict):
        return None
    staff_user_id = str(row.get("staff_user_id") or "").strip()
    if staff_user_id:
        user = User.objects.filter(pk=staff_user_id).first()
        if user:
            return user
    email = (row.get("email") or "").strip()
    if email:
        user = User.objects.filter(email__iexact=email).first()
        if user:
            return user
    return None


def _iter_cdp_faculty_rows(cdp: CDPDocument) -> list[dict]:
    data = cdp.data or {}
    faculty = data.get("faculty") or []
    if not isinstance(faculty, list):
        return []
    return [row for row in faculty if isinstance(row, dict)]


def get_course_coordinator_for_offering(offering: FinalResultsOffering) -> User | None:
    """
    Course coordinator for CGA: source CDP owner when linked, else offering creator (legacy/manual).
    """
    source_cdp_id = getattr(offering, "source_cdp_id", None)
    if source_cdp_id:
        source_cdp = getattr(offering, "source_cdp", None)
        if source_cdp is None:
            source_cdp = CDPDocument.objects.filter(pk=source_cdp_id).select_related("owner").first()
        if source_cdp and source_cdp.owner_id:
            return source_cdp.owner
    return offering.created_by


def user_display_name(user) -> str:
    if not user:
        return ""
    return (user.get_full_name() or user.username or "").strip()


def _section_sort_key(section: str):
    if section.isdigit():
        return (0, int(section))
    return (1, section)


def _resolve_source_cdp(offering: FinalResultsOffering) -> CDPDocument | None:
    if not offering.source_cdp_id:
        return None
    cdp = offering.source_cdp
    if cdp is None:
        cdp = CDPDocument.objects.filter(pk=offering.source_cdp_id).select_related("owner").first()
    return cdp


def get_course_coordinator_display_name(offering: FinalResultsOffering) -> str:
    return user_display_name(get_course_coordinator_for_offering(offering))


def get_course_lecturer_users_ordered(offering: FinalResultsOffering) -> list[User]:
    """
    Distinct course lecturer users for report/display.

    Source-CDP offerings use section assignments (coordinator excluded unless sole lecturer).
    Legacy/manual offerings fall back to created_by.
    """
    cdp = _resolve_source_cdp(offering)
    if not cdp:
        creator = offering.created_by
        return [creator] if creator else []

    assignments = get_cdp_section_lecturer_assignments(cdp)
    if not assignments:
        coordinator = get_course_coordinator_for_offering(offering)
        return [coordinator] if coordinator else []

    seen_ids: set[int] = set()
    ordered: list[User] = []
    for section in sorted(assignments.keys(), key=_section_sort_key):
        lecturer = assignments[section]
        if lecturer.id in seen_ids:
            continue
        seen_ids.add(lecturer.id)
        ordered.append(lecturer)
    return ordered


def get_course_lecturer_names_display(offering: FinalResultsOffering) -> str:
    names = [user_display_name(u) for u in get_course_lecturer_users_ordered(offering)]
    return "\n".join(n for n in names if n)


def get_section_lecturer_display_name(offering: FinalResultsOffering, section) -> str:
    normalized = normalize_section_label(section)
    if not normalized:
        return ""
    cdp = _resolve_source_cdp(offering)
    if cdp:
        lecturer = get_cdp_section_lecturer_assignments(cdp).get(normalized)
        return user_display_name(lecturer) if lecturer else ""
    return user_display_name(offering.created_by) if offering.created_by else ""


def user_is_course_coordinator(user, offering: FinalResultsOffering) -> bool:
    """True when user is the course coordinator (not superuser — see user_may_manage_offering)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    coordinator = get_course_coordinator_for_offering(offering)
    return bool(coordinator and coordinator.id == user.id)


def get_cdp_assigned_sections_for_user(user, cdp: CDPDocument) -> frozenset[str]:
    """
    Normalized section labels the user may enter marks for, from explicit CDP schedule.section values.

    Returns empty frozenset when the user has no explicit section assignment, including signature-only
    staff and faculty rows with days/time but no section.
    """
    if not user or not getattr(user, "is_authenticated", False) or not cdp:
        return frozenset()

    sections: set[str] = set()
    matched_explicit_sections = False
    for row in _iter_cdp_faculty_rows(cdp):
        if not _user_matches_cdp_staff_row(user, row):
            continue
        row_sections = _explicit_sections_from_faculty_row(row)
        if not row_sections:
            continue
        matched_explicit_sections = True
        sections.update(row_sections)

    if not matched_explicit_sections:
        return frozenset()

    if user_is_cdp_signature_staff(user, cdp) and not sections:
        return frozenset()

    return frozenset(sections)


def get_cdp_section_lecturer_assignments(cdp: CDPDocument) -> dict[str, User]:
    """
    Map normalized section label -> assigned lecturer User from CDP faculty schedule.

    - Only explicit schedule.section values are included.
    - CDP owner (course coordinator) is excluded — coordinator manages without a contribution row.
    - Signature-only staff are excluded from section lecturer assignment.
    - Duplicate section keys: first matched faculty row wins; later rows for the same section are ignored.
    """
    if not cdp:
        return {}

    coordinator_id = cdp.owner_id
    assignments: dict[str, User] = {}

    for row in _iter_cdp_faculty_rows(cdp):
        lecturer = _user_for_cdp_faculty_row(row)
        if not lecturer:
            continue
        if coordinator_id and lecturer.id == coordinator_id:
            continue
        if user_is_cdp_signature_staff(lecturer, cdp):
            continue
        for section in _explicit_sections_from_faculty_row(row):
            if section not in assignments:
                assignments[section] = lecturer

    return assignments


def offering_requires_section_contributions(offering: FinalResultsOffering) -> bool:
    """
    True when the offering has a source CDP with at least one non-coordinator section lecturer.
    """
    if not offering.source_cdp_id:
        return False
    cdp = offering.source_cdp
    if cdp is None:
        cdp = CDPDocument.objects.filter(pk=offering.source_cdp_id).first()
    if not cdp:
        return False
    return bool(get_cdp_section_lecturer_assignments(cdp))


def user_may_manage_offering(user, offering: FinalResultsOffering) -> bool:
    """
    Full offering management (roster, metadata, coordinator review, formal submit prep).

    Superuser, course coordinator, or legacy creator when no source CDP is linked.
    Respects approval_package_locked for mutating use.
    Does not replace user_may_mutate_offering (created_by-only), which remains for compatibility.
    """
    from apps.final_results.services import approval_package_locked

    if not user or not getattr(user, "is_authenticated", False):
        return False
    if approval_package_locked(offering):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if user_is_course_coordinator(user, offering):
        return True
    if not offering.source_cdp_id and offering.created_by_id == user.id:
        return True
    return False


def get_user_cga_allowed_sections(user, offering: FinalResultsOffering) -> frozenset[str] | None:
    """
    Section marks access for the user on this offering.

    Returns None when the user may edit all sections (full manager).
    Returns frozenset of normalized section labels for section-scoped lecturers.
    Returns empty frozenset when the user has no marks access.
    """
    from apps.final_results.services import approval_package_locked

    if not user or not getattr(user, "is_authenticated", False):
        return frozenset()

    if user_may_manage_offering(user, offering):
        return None

    if approval_package_locked(offering):
        return frozenset()

    if not offering.source_cdp_id:
        return frozenset()

    cdp = offering.source_cdp
    if cdp is None:
        cdp = CDPDocument.objects.filter(pk=offering.source_cdp_id).first()
    if not cdp:
        return frozenset()

    return get_cdp_assigned_sections_for_user(user, cdp)


def user_may_enter_marks_for_section(user, offering: FinalResultsOffering, section) -> bool:
    """True when the user may enter marks for roster rows in the normalized section."""
    allowed = get_user_cga_allowed_sections(user, offering)
    if allowed is None:
        return True
    normalized = normalize_section_label(section)
    if not normalized:
        return False
    return normalized in allowed


def user_may_enter_marks_for_roster_entry(
    user,
    offering: FinalResultsOffering,
    roster_entry: FinalResultsRosterEntry,
) -> bool:
    """Blank roster sections are editable by full managers only."""
    allowed = get_user_cga_allowed_sections(user, offering)
    section = normalize_section_label(roster_entry.section_number)
    if not section:
        return allowed is None
    if allowed is None:
        return True
    return section in allowed
