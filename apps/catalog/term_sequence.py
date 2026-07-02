from __future__ import annotations

from dataclasses import dataclass
import re


# Institutional calendar order within each year: Spring → Summer → Fall.
TERM_ORDER = ("SPRING", "SUMMER", "FALL")
TERM_LABELS = {
    "FALL": "Fall",
    "SPRING": "Spring",
    "SUMMER": "Summer",
}

# Verified anchor: Spring 2026 = semester 69 (UTAS institutional numbering).
ANCHOR_YEAR = 2026
ANCHOR_TERM_CODE = "SPRING"
ANCHOR_SEMESTER_NUMBER = 69


@dataclass(frozen=True)
class AcademicTermSequenceRow:
    year: int
    term_code: str
    term_label: str
    semester_number: int
    sort_order: int


def build_term_label(year: int, term_code: str) -> str:
    return f"{year} {TERM_LABELS[term_code]}"


def semester_number_for_term(
    *,
    year: int,
    term_code: str,
    anchor_year: int = ANCHOR_YEAR,
    anchor_term_code: str = ANCHOR_TERM_CODE,
    anchor_semester_number: int = ANCHOR_SEMESTER_NUMBER,
) -> int:
    anchor_index = TERM_ORDER.index(anchor_term_code)
    term_index = TERM_ORDER.index(term_code)
    offset = ((year - anchor_year) * len(TERM_ORDER)) + (term_index - anchor_index)
    return anchor_semester_number + offset


def generate_term_sequence(
    *,
    anchor_year: int = ANCHOR_YEAR,
    anchor_term_code: str = ANCHOR_TERM_CODE,
    anchor_semester_number: int = ANCHOR_SEMESTER_NUMBER,
    years_back: int = 5,
    years_forward: int = 10,
) -> list[AcademicTermSequenceRow]:
    rows: list[AcademicTermSequenceRow] = []
    start_year = anchor_year - years_back
    end_year = anchor_year + years_forward
    for year in range(start_year, end_year + 1):
        for term_code in TERM_ORDER:
            semester_number = semester_number_for_term(
                year=year,
                term_code=term_code,
                anchor_year=anchor_year,
                anchor_term_code=anchor_term_code,
                anchor_semester_number=anchor_semester_number,
            )
            rows.append(
                AcademicTermSequenceRow(
                    year=year,
                    term_code=term_code,
                    term_label=build_term_label(year, term_code),
                    semester_number=semester_number,
                    sort_order=semester_number,
                )
            )
    rows.sort(key=lambda row: row.sort_order)
    return rows


def _legacy_line_to_term_label(upper_text: str) -> str | None:
    """Map «YYYY - YYYY ( Semester N )» to «YYYY Fall|Spring|Summer». Must run on text that still contains year hyphens."""
    # Hyphen, en-dash, or minus between academic years (PDFs vary).
    between_years = r"\s*[-\u2013\u2014]\s*"
    legacy_semester = re.search(
        rf"(?P<year>20\d{{2}}){between_years}20\d{{2}}\s*\(\s*SEMESTER\s*(?P<semester>[123])\s*\)",
        upper_text,
    )
    if legacy_semester:
        semester_token = legacy_semester.group("semester")
        term_code = {"1": "FALL", "2": "SPRING", "3": "SUMMER"}.get(semester_token, "")
        if term_code:
            return build_term_label(int(legacy_semester.group("year")), term_code)
    return None


def normalize_term_label(raw_value: str) -> str:
    raw = str(raw_value or "").strip()
    if not raw:
        return ""

    upper_raw = raw.upper()
    # Legacy lines must be recognized BEFORE replacing "-" with spaces (otherwise "2025 - 2026" becomes "2025 2026"
    # and the year-range pattern no longer matches).
    legacy = _legacy_line_to_term_label(upper_raw)
    if legacy:
        return legacy

    value = " ".join(raw.replace("-", " ").split()).strip()
    if not value:
        return ""

    upper = value.upper()
    year_first = re.fullmatch(r"(?P<year>20\d{2})\s+(?P<term>FALL|SPRING|SUMMER)", upper)
    if year_first:
        return build_term_label(int(year_first.group("year")), year_first.group("term"))

    term_first = re.fullmatch(r"(?P<term>FALL|SPRING|SUMMER)\s+(?P<year>20\d{2})", upper)
    if term_first:
        return build_term_label(int(term_first.group("year")), term_first.group("term"))

    # Spaced years without hyphen (e.g. after accidental normalization elsewhere).
    legacy_spaced = re.search(
        r"(?P<year>20\d{2})\s+20\d{2}\s*\(\s*SEMESTER\s*(?P<semester>[123])\s*\)",
        upper,
    )
    if legacy_spaced:
        semester_token = legacy_spaced.group("semester")
        term_code = {"1": "FALL", "2": "SPRING", "3": "SUMMER"}.get(semester_token, "")
        if term_code:
            return build_term_label(int(legacy_spaced.group("year")), term_code)

    return ""


def resolve_term_row(raw_value: str):
    from .models import AcademicTermSequence

    normalized = normalize_term_label(raw_value)
    if not normalized:
        return None
    return AcademicTermSequence.objects.filter(term_label=normalized, is_active=True).first()


def count_regular_semesters_between(*, start_semester_number: int, end_semester_number: int) -> int:
    from .models import AcademicTermSequence

    if start_semester_number > end_semester_number:
        return 0
    return AcademicTermSequence.objects.filter(
        semester_number__gte=start_semester_number,
        semester_number__lte=end_semester_number,
        term_code__in=("FALL", "SPRING"),
        is_active=True,
    ).count()
