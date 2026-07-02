"""Resolve FYP cycle terms from institutional semester rules and AcademicTermSequence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.conf import settings
from django.utils import timezone

from apps.catalog.models import AcademicTermSequence
from apps.catalog.term_sequence import TERM_LABELS, build_term_label

from .cycle_display import build_cycle_display_name

FYP_TERM_NOT_CONFIGURED = (
    "No active academic semester is configured. "
    "Please configure the academic calendar before creating an FYP cycle."
)

TERM_OPTION_UNAVAILABLE_MSG = "This semester is not configured in AcademicTermSequence."

TERM_SEQUENCE_INCONSISTENT_MSG = (
    "This semester sequence is not configured correctly in AcademicTermSequence."
)

TERM_NEXT_NOT_CONFIGURED_MSG = "Next FYP semester is not configured."

TERM_AMBIGUOUS_MSG = (
    "Multiple AcademicTermSequence rows match the current term. "
    "Please correct the academic calendar configuration."
)

_FYP_REGULAR_TERM_CODES = (
    AcademicTermSequence.TERM_FALL,
    AcademicTermSequence.TERM_SPRING,
)


@dataclass(frozen=True)
class FypActiveTermConfig:
    semester: str
    academic_year: str
    display_name: str
    term_label: str
    term_code: str
    semester_number: int
    source: str


@dataclass(frozen=True)
class FypCycleTermOption:
    """One selectable term for UPC cycle creation (current or next)."""

    slot: str
    term_label: str
    season: str
    calendar_year: int
    term_code: str
    academic_year: str | None
    semester_code: str | None
    semester_number: int | None
    display_name: str | None
    available: bool
    unavailable_message: str | None = None


def _academic_year_from_institutional(term_code: str, calendar_year: int) -> str | None:
    if term_code == AcademicTermSequence.TERM_FALL:
        start_year = calendar_year
    elif term_code == AcademicTermSequence.TERM_SPRING:
        start_year = calendar_year - 1
    else:
        return None
    end_year = start_year + 1
    return f"{start_year}-{str(end_year)[-2:]}"


def _academic_year_from_term_row(row: AcademicTermSequence) -> str | None:
    return _academic_year_from_institutional(row.term_code, row.year)


def _fyp_semester_code_from_term_code(term_code: str) -> str | None:
    if term_code == AcademicTermSequence.TERM_FALL:
        return "S1"
    if term_code == AcademicTermSequence.TERM_SPRING:
        return "S2"
    return None


def fyp_term_config_from_row(row: AcademicTermSequence, *, source: str) -> FypActiveTermConfig | None:
    semester = _fyp_semester_code_from_term_code(row.term_code)
    academic_year = _academic_year_from_term_row(row)
    if not semester or not academic_year:
        return None
    return FypActiveTermConfig(
        semester=semester,
        academic_year=academic_year,
        display_name=build_cycle_display_name(semester=semester, academic_year=academic_year),
        term_label=row.term_label,
        term_code=row.term_code,
        semester_number=row.semester_number,
        source=source,
    )


def institutional_current_term_code_year(today: date) -> tuple[str, int]:
    """
    Map a calendar date to the institutional current Fall/Spring term.

    Feb–Jul → Spring of that year; Sep–Dec → Fall of that year;
    January → Fall of the previous calendar year (term continuing into January);
    August → Spring of that year (transition month).
    """
    month = today.month
    year = today.year
    if 2 <= month <= 7:
        return AcademicTermSequence.TERM_SPRING, year
    if 9 <= month <= 12:
        return AcademicTermSequence.TERM_FALL, year
    if month == 1:
        return AcademicTermSequence.TERM_FALL, year - 1
    if month == 8:
        return AcademicTermSequence.TERM_SPRING, year
    raise ValueError(f"Unexpected calendar month: {month}")


def institutional_next_term_code_year(term_code: str, calendar_year: int) -> tuple[str, int]:
    """Institutional season pairing (display hints only). Spring Y → Fall Y; Fall Y → Spring Y+1."""
    if term_code == AcademicTermSequence.TERM_SPRING:
        return AcademicTermSequence.TERM_FALL, calendar_year
    return AcademicTermSequence.TERM_SPRING, calendar_year + 1


def lookup_academic_term_row(term_code: str, calendar_year: int) -> AcademicTermSequence | None:
    """Lookup by catalog year + term_code (unique constraint), then term_label."""
    row = AcademicTermSequence.objects.filter(
        is_active=True,
        term_code=term_code,
        year=calendar_year,
    ).first()
    if row:
        return row
    label = build_term_label(calendar_year, term_code)
    return AcademicTermSequence.objects.filter(term_label=label, is_active=True).first()


def _resolve_current_row_by_date(today: date) -> AcademicTermSequence | None:
    return (
        AcademicTermSequence.objects.filter(
            is_active=True,
            term_code__in=_FYP_REGULAR_TERM_CODES,
            start_date__isnull=False,
            end_date__isnull=False,
            start_date__lte=today,
            end_date__gte=today,
        )
        .order_by("-semester_number")
        .first()
    )


def _resolve_current_row_by_configured_number() -> AcademicTermSequence | None:
    sem_num = getattr(settings, "FYP_CURRENT_SEMESTER_NUMBER", None)
    if sem_num is None:
        return None
    return AcademicTermSequence.objects.filter(is_active=True, semester_number=sem_num).first()


def _resolve_current_row_by_month_rule(today: date) -> tuple[AcademicTermSequence | None, str | None]:
    """
    Match month rule to exactly one active catalog row by (term_code, year).

    Returns (row, error_message). error_message set when ambiguous or missing.
    """
    term_code, calendar_year = institutional_current_term_code_year(today)
    rows = list(
        AcademicTermSequence.objects.filter(
            is_active=True,
            term_code=term_code,
            year=calendar_year,
        )
    )
    if len(rows) == 1:
        return rows[0], None
    if len(rows) > 1:
        return None, TERM_AMBIGUOUS_MSG
    label = build_term_label(calendar_year, term_code)
    label_rows = list(
        AcademicTermSequence.objects.filter(is_active=True, term_label=label)
    )
    if len(label_rows) == 1:
        return label_rows[0], None
    if len(label_rows) > 1:
        return None, TERM_AMBIGUOUS_MSG
    return None, TERM_OPTION_UNAVAILABLE_MSG


def resolve_current_academic_term_row(*, today: date | None = None) -> tuple[AcademicTermSequence | None, str]:
    """
    Official current AcademicTermSequence row.

    Priority:
    1. start_date/end_date window (Fall/Spring only)
    2. FYP_CURRENT_SEMESTER_NUMBER support pointer
    3. Institutional month rule → unique active (term_code, year) row
    """
    today = today or timezone.localdate()
    by_date = _resolve_current_row_by_date(today)
    if by_date:
        return by_date, "calendar_date"
    by_config = _resolve_current_row_by_configured_number()
    if by_config:
        return by_config, "semester_number"
    row, err = _resolve_current_row_by_month_rule(today)
    if row:
        return row, "institutional_current"
    return None, err or TERM_OPTION_UNAVAILABLE_MSG


def resolve_next_academic_term_row(current_row: AcademicTermSequence) -> AcademicTermSequence | None:
    """
    Next institutional FYP term from AcademicTermSequence.

    Pairing: Spring Y → Fall Y; Fall Y → Spring Y+1. Summer rows are never returned.
    The resolved row must have semester_number greater than the current row.
    """
    exp_code, exp_year = institutional_next_term_code_year(
        current_row.term_code, current_row.year
    )
    if exp_code not in _FYP_REGULAR_TERM_CODES:
        return None
    row = lookup_academic_term_row(exp_code, exp_year)
    if not row or not row.is_active:
        return None
    if row.semester_number <= current_row.semester_number:
        return None
    return row


def _option_from_row(*, slot: str, row: AcademicTermSequence) -> FypCycleTermOption:
    config = fyp_term_config_from_row(row, source=f"institutional_{slot}")
    if not config:
        return _unavailable_term_option(
            slot=slot,
            term_code=row.term_code,
            calendar_year=row.year,
            message=TERM_OPTION_UNAVAILABLE_MSG,
        )
    return FypCycleTermOption(
        slot=slot,
        term_label=row.term_label,
        season=TERM_LABELS.get(row.term_code, row.term_code.title()),
        calendar_year=row.year,
        term_code=row.term_code,
        academic_year=config.academic_year,
        semester_code=config.semester,
        semester_number=row.semester_number,
        display_name=config.display_name,
        available=True,
    )


def _unavailable_term_option(
    *,
    slot: str,
    term_code: str,
    calendar_year: int,
    message: str,
) -> FypCycleTermOption:
    term_label = build_term_label(calendar_year, term_code)
    season = TERM_LABELS.get(term_code, term_code.title())
    semester_code = _fyp_semester_code_from_term_code(term_code)
    academic_year = _academic_year_from_institutional(term_code, calendar_year)
    display_name = (
        build_cycle_display_name(semester=semester_code, academic_year=academic_year)
        if semester_code and academic_year
        else None
    )
    return FypCycleTermOption(
        slot=slot,
        term_label=term_label,
        season=season,
        calendar_year=calendar_year,
        term_code=term_code,
        academic_year=academic_year,
        semester_code=semester_code,
        semester_number=None,
        display_name=display_name,
        available=False,
        unavailable_message=message,
    )


def _unavailable_next_after_current(
    *, current_row: AcademicTermSequence
) -> FypCycleTermOption:
    exp_code, exp_year = institutional_next_term_code_year(
        current_row.term_code, current_row.year
    )
    return _unavailable_term_option(
        slot="next",
        term_code=exp_code,
        calendar_year=exp_year,
        message=TERM_NEXT_NOT_CONFIGURED_MSG,
    )


def resolve_fyp_cycle_term_options(*, today: date | None = None) -> dict[str, FypCycleTermOption]:
    """
    Current and next FYP options from official AcademicTermSequence rows.

    Semester numbers always come from the resolved catalog rows — never calculated.
    """
    today = today or timezone.localdate()
    current_row, current_err = resolve_current_academic_term_row(today=today)
    if not current_row:
        term_code, calendar_year = institutional_current_term_code_year(today)
        current = _unavailable_term_option(
            slot="current",
            term_code=term_code,
            calendar_year=calendar_year,
            message=current_err,
        )
        nxt_code, nxt_year = institutional_next_term_code_year(term_code, calendar_year)
        next_option = _unavailable_term_option(
            slot="next",
            term_code=nxt_code,
            calendar_year=nxt_year,
            message=TERM_NEXT_NOT_CONFIGURED_MSG,
        )
        return {"current": current, "next": next_option}

    current = _option_from_row(slot="current", row=current_row)
    next_row = resolve_next_academic_term_row(current_row)
    if not next_row or next_row.semester_number <= current_row.semester_number:
        next_option = _unavailable_next_after_current(current_row=current_row)
    else:
        next_option = _option_from_row(slot="next", row=next_row)
    return {"current": current, "next": next_option}


def resolve_active_fyp_term(*, today: date | None = None) -> FypActiveTermConfig | None:
    """Active FYP term for support / legacy callers."""
    today = today or timezone.localdate()
    row, source = resolve_current_academic_term_row(today=today)
    if row:
        return fyp_term_config_from_row(row, source=source)
    return None


def active_fyp_term_available() -> bool:
    return resolve_active_fyp_term() is not None


def parse_academic_year_start(academic_year: str) -> int | None:
    raw = (academic_year or "").strip()
    if not raw:
        return None
    part = raw.split("-")[0].strip()
    try:
        return int(part)
    except ValueError:
        return None


def fyp_semester_to_term_code(semester: str) -> str | None:
    sem = (semester or "").strip().upper()
    if sem == "S1":
        return AcademicTermSequence.TERM_FALL
    if sem == "S2":
        return AcademicTermSequence.TERM_SPRING
    if "SUMMER" in sem:
        return AcademicTermSequence.TERM_SUMMER
    return None


def calendar_year_for_fyp_term(*, semester: str, academic_year: str) -> int | None:
    start = parse_academic_year_start(academic_year)
    if start is None:
        return None
    term_code = fyp_semester_to_term_code(semester)
    if term_code == AcademicTermSequence.TERM_FALL:
        return start
    if term_code == AcademicTermSequence.TERM_SPRING:
        return start + 1
    return None


def resolve_academic_term_row_for_fyp_term(
    *, semester: str, academic_year: str
) -> AcademicTermSequence | None:
    term_code = fyp_semester_to_term_code(semester)
    calendar_year = calendar_year_for_fyp_term(semester=semester, academic_year=academic_year)
    if not term_code or calendar_year is None:
        return None
    return lookup_academic_term_row(term_code, calendar_year)


def is_summer_fyp_term(*, semester: str, academic_year: str) -> bool:
    return fyp_semester_to_term_code(semester) == AcademicTermSequence.TERM_SUMMER


def resolve_previous_fyp_semester_row(row: AcademicTermSequence) -> AcademicTermSequence | None:
    """Previous Fall/Spring catalog row strictly before ``row`` (Summer skipped)."""
    if row.term_code == AcademicTermSequence.TERM_SPRING:
        prev_code, prev_year = AcademicTermSequence.TERM_FALL, row.year - 1
    elif row.term_code == AcademicTermSequence.TERM_FALL:
        prev_code, prev_year = AcademicTermSequence.TERM_SPRING, row.year
    else:
        return None
    if prev_code not in _FYP_REGULAR_TERM_CODES:
        return None
    prev = lookup_academic_term_row(prev_code, prev_year)
    if not prev or not prev.is_active:
        return None
    if prev.semester_number >= row.semester_number:
        return None
    return prev


def get_recent_fyp_semester_window(
    reference_row: AcademicTermSequence | None,
    *,
    count: int = 4,
) -> list[AcademicTermSequence]:
    """
    Last ``count`` Spring/Fall FYP semesters strictly before the reference row.

    Summer rows are never included. The reference row itself is excluded.
    """
    if not reference_row or count <= 0:
        return []
    window: list[AcademicTermSequence] = []
    cursor = reference_row
    while len(window) < count:
        prev = resolve_previous_fyp_semester_row(cursor)
        if not prev:
            break
        window.append(prev)
        cursor = prev
    return window


def semester_numbers_in_recent_fyp_window(
    reference_row: AcademicTermSequence | None,
    *,
    count: int = 4,
) -> frozenset[int]:
    return frozenset(row.semester_number for row in get_recent_fyp_semester_window(reference_row, count=count))
