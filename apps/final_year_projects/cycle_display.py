"""Display names and staff-facing labels for unit-level FYP cycles."""

from __future__ import annotations

from django.utils import timezone

from .models import FYPUnitCycle, FYPTemplate

# Official UTAS FYP semester mapping: S1 = Fall, S2 = Spring.
_SEMESTER_SEASON = {
    "S1": "Fall",
    "S2": "Spring",
    "SPRING": "Spring",
    "FALL": "Fall",
    "SUMMER": "Summer",
    "SUM": "Summer",
}


def _parse_academic_year_parts(academic_year: str) -> tuple[int | None, int | None]:
    raw = (academic_year or "").strip()
    if not raw:
        return None, None
    for sep in ("-", "/", "–"):
        if sep in raw:
            parts = [p.strip() for p in raw.split(sep) if p.strip()]
            if not parts:
                return None, None
            try:
                start = int(parts[0])
                end = int(parts[-1])
                if end < 100:
                    century = (start // 100) * 100 if start >= 100 else 2000
                    end = century + end if end < 100 else end
                return start, end
            except ValueError:
                return None, None
    try:
        year = int(raw[:4])
        return year, year
    except ValueError:
        return None, None


def academic_year_start_year(academic_year: str) -> int | None:
    start, _end = _parse_academic_year_parts(academic_year)
    return start


def academic_year_end_year(academic_year: str) -> int | None:
    start, end = _parse_academic_year_parts(academic_year)
    if end is not None:
        return end
    return start


def calendar_year_from_academic_year(academic_year: str) -> int | None:
    """Backward-compatible alias for the end calendar year of an academic year string."""
    return academic_year_end_year(academic_year)


def cycle_label_year(semester: str, academic_year: str) -> int | None:
    """
    Calendar year used in staff-facing cycle titles.
    S1 (Fall) uses the academic year start; S2 (Spring) uses the end year.
    """
    key = (semester or "").strip().upper()
    if key == "S1":
        return academic_year_start_year(academic_year)
    if key == "S2":
        return academic_year_end_year(academic_year)
    return academic_year_end_year(academic_year)


def season_label_for_semester(semester: str) -> str:
    key = (semester or "").strip().upper()
    if key in _SEMESTER_SEASON:
        return _SEMESTER_SEASON[key]
    return (semester or "").strip() or "Cycle"


def specialization_year_label(*, semester: str, academic_year: str) -> str:
    year = cycle_label_year(semester, academic_year)
    if year:
        return str(year)
    return (academic_year or "").strip()


def build_cycle_display_name(*, semester: str, academic_year: str) -> str:
    """e.g. FYP Fall 2025 from S1 + 2025-26, or FYP Spring 2026 from S2 + 2025-26."""
    season = season_label_for_semester(semester)
    year = cycle_label_year(semester, academic_year)
    if year:
        return f"FYP {season} {year}"
    return f"FYP {season} {academic_year}".strip()


def cycle_term_label(*, semester: str, academic_year: str) -> str:
    """Secondary staff label, e.g. Fall 2025."""
    season = season_label_for_semester(semester)
    year = cycle_label_year(semester, academic_year)
    if year:
        return f"{season} {year}"
    return season


def get_current_fyp_term(*, today=None) -> tuple[str, str]:
    """
    Active FYP semester code and academic year from the institutional term catalog.

    See term_resolution.resolve_active_fyp_term; display helpers here only format values.
    """
    from .term_resolution import FYP_TERM_NOT_CONFIGURED, resolve_active_fyp_term

    config = resolve_active_fyp_term(today=today)
    if not config:
        raise ValueError(FYP_TERM_NOT_CONFIGURED)
    return config.semester, config.academic_year


def staff_cycle_status_label(cycle: FYPUnitCycle) -> str:
    if cycle.status == FYPUnitCycle.STATUS_ARCHIVED:
        return "Archived"
    return "Active"


def staff_cycle_status_badge(cycle: FYPUnitCycle) -> str:
    if cycle.status == FYPUnitCycle.STATUS_ARCHIVED:
        return "archived"
    return "active"


def staff_template_status_label(template: FYPTemplate) -> str:
    if template.status == FYPTemplate.STATUS_LOCKED:
        return "Archived"
    return "Active"


def staff_template_status_badge(template: FYPTemplate) -> str:
    if template.status == FYPTemplate.STATUS_LOCKED:
        return "archived"
    return "active"
