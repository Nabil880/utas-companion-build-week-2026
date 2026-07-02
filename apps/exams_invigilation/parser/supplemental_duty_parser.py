"""Parse standby and SRD/supporting-requirements duties from invigilation PDF tables."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pdfplumber

from apps.exams_invigilation.parser.annexure_guard import (
    page_should_stop_parsing,
    row_looks_like_annexure,
    row_looks_like_page_title,
    row_looks_like_schedule_header,
    row_looks_like_unsupported_section,
    split_invigilator_names,
)
from apps.exams_invigilation.parser.duty_code_classifier import (
    normalize_duty_code,
    text_looks_like_staff_duty_chart_title,
)
from apps.exams_invigilation.parser.exam_index_tokens import detect_unit_section

STANDBY_SECTION_MARKERS = (
    "standby invigil",
    "standby invigl",
)

SRD_SECTION_MARKERS = (
    "supporting requirements",
    "invigilation assistance",
    "staff details for invigilation",
    "staff details for invigilation assistance",
)

RHS_SECTION_MARKERS = (
    "rhs duties",
    "rhs responder",
)

SRD_CODE_RE = re.compile(r"\bSRD(\d+)\b", re.I)
STANDBY_CODE_RE = re.compile(r"\bS(\d{1,3})\b", re.I)

STANDBY_HEADER_ALIASES: dict[str, str] = {
    "date": "date_label",
    "session time": "session_label",
    "session": "session_label",
    "standby index": "duty_code",
    "index": "duty_code",
    "name of the invigilator": "staff_name",
    "invigilator": "staff_name",
    "name": "staff_name",
}

SRD_HEADER_ALIASES: dict[str, str] = {
    "date": "date_label",
    "session": "session_label",
    "session time": "session_label",
    "srd index": "duty_code",
    "index": "duty_code",
    "duty index": "duty_code",
    "name": "staff_name",
    "name of the invigilator": "staff_name",
    "invigilator": "staff_name",
    "staff name": "staff_name",
}


def _clean(value) -> str:
    if value is None:
        return ""
    return " ".join(str(value).replace("\u00a0", " ").split()).strip()


def _normalize_header(cell: str) -> str:
    return _clean(cell).casefold()


def _section_kind(joined: str) -> str | None:
    lowered = joined.casefold()
    if any(marker in lowered for marker in STANDBY_SECTION_MARKERS):
        return "STANDBY"
    if any(marker in lowered for marker in SRD_SECTION_MARKERS):
        return "SRD"
    if any(marker in lowered for marker in RHS_SECTION_MARKERS):
        return "RHS"
    return None


def _map_headers(cells: list[str], aliases: dict[str, str]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for idx, cell in enumerate(cells):
        header = _normalize_header(cell)
        if not header:
            continue
        for alias, field_name in aliases.items():
            if alias in header:
                mapping[idx] = field_name
                break
    return mapping


def _looks_like_supplemental_header(cells: list[str], aliases: dict[str, str]) -> bool:
    mapped = _map_headers(cells, aliases)
    if not mapped:
        return False
    joined = " ".join(_normalize_header(cell) for cell in cells)
    return (
        "index" in joined
        or "invigilator" in joined
        or row_looks_like_schedule_header(cells)
        or row_looks_like_unsupported_section(cells)
    )


def _pick_staff_name(cells: list[str], *, exclude: set[str]) -> str:
    candidates: list[str] = []
    for cell in cells:
        cleaned = _clean(cell)
        if not cleaned or cleaned in exclude:
            continue
        if SRD_CODE_RE.search(cleaned) or STANDBY_CODE_RE.fullmatch(cleaned.replace(" ", "")):
            continue
        if re.fullmatch(r"\d+", cleaned):
            continue
        if len(cleaned) < 4:
            continue
        candidates.append(cleaned)
    if not candidates:
        return ""
    candidates.sort(key=lambda value: (len(value.split()), len(value)), reverse=True)
    return candidates[0]


def _extract_code_from_cells(cells: list[str], *, mode: str) -> str:
    joined = " ".join(_clean(c) for c in cells)
    if mode == "SRD":
        match = SRD_CODE_RE.search(joined)
        if match:
            return normalize_duty_code(f"SRD{match.group(1)}")
        return ""
    if mode == "STANDBY":
        for cell in cells:
            cleaned = _clean(cell)
            match = STANDBY_CODE_RE.search(cleaned)
            if match:
                return normalize_duty_code(f"S{match.group(1)}")
        return ""
    return ""


def _expand_supplemental_staff_names(staff_name: str) -> tuple[list[str], str]:
    """Split slash-separated invigilator cells into separate identities when safe."""
    cleaned = _clean(staff_name)
    if not cleaned:
        return [], ""
    names = split_invigilator_names(cleaned)
    if len(names) > 1:
        return names, cleaned
    return [cleaned], ""


@dataclass
class SupplementalDutyEntry:
    raw_staff_name: str
    duty_code: str
    duty_type: str
    source_section: str
    source_page: int = 0
    date_label: str = ""
    session_label: str = ""
    room_number: str = ""
    course_code: str = ""
    course_title: str = ""
    source_raw_cell: str = ""


@dataclass
class SupplementalDutyParseResult:
    entries: list[SupplementalDutyEntry] = field(default_factory=list)
    standby_sections_found: int = 0
    srd_sections_found: int = 0
    rhs_sections_skipped: int = 0


def extract_page_aware_table_rows(pdf_bytes: bytes) -> list[tuple[int, list[str]]]:
    """Return (page_number, cells) for each non-empty table row before annexure stop."""
    page_rows: list[tuple[int, list[str]]] = []
    schedule_started = False

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            page_text = page.extract_text() or ""
            if text_looks_like_staff_duty_chart_title(page_text):
                continue
            if schedule_started and page_should_stop_parsing(page_text):
                break

            tables = page.extract_tables() or []
            for table in tables:
                for raw_row in table:
                    cells = [("" if c is None else str(c)) for c in (raw_row or [])]
                    if row_looks_like_annexure(cells):
                        return page_rows
                    if any(cells):
                        page_rows.append((page_number, cells))
                        if row_looks_like_schedule_header(cells):
                            schedule_started = True

    return page_rows


def parse_supplemental_duties_from_page_rows(
    page_rows: list[tuple[int, list[str]]],
) -> SupplementalDutyParseResult:
    result = SupplementalDutyParseResult()
    mode: str | None = None
    header_map: dict[int, str] = {}
    current_page = 0

    for page_number, cells in page_rows:
        current_page = page_number
        cleaned = [_clean(c) for c in cells]
        if not any(cleaned):
            continue
        if row_looks_like_annexure(cleaned):
            break
        if row_looks_like_page_title(cleaned):
            mode = None
            header_map = {}
            continue

        joined = " ".join(cleaned)
        section = _section_kind(joined)
        if section == "RHS":
            mode = None
            header_map = {}
            result.rhs_sections_skipped += 1
            continue
        if section == "STANDBY":
            mode = "STANDBY"
            header_map = {}
            result.standby_sections_found += 1
            continue
        if section == "SRD":
            mode = "SRD"
            header_map = {}
            result.srd_sections_found += 1
            continue

        if mode is None:
            continue

        if row_looks_like_schedule_header(cleaned) or row_looks_like_unsupported_section(cleaned):
            aliases = STANDBY_HEADER_ALIASES if mode == "STANDBY" else SRD_HEADER_ALIASES
            mapped = _map_headers(cleaned, aliases)
            if mapped:
                header_map = mapped
            continue

        if mode in {"STANDBY", "SRD"}:
            aliases = STANDBY_HEADER_ALIASES if mode == "STANDBY" else SRD_HEADER_ALIASES
            if _looks_like_supplemental_header(cleaned, aliases):
                header_map = _map_headers(cleaned, aliases)
                continue

        field_data = {key: "" for key in set(STANDBY_HEADER_ALIASES.values()) | set(SRD_HEADER_ALIASES.values())}
        for idx, field_name in header_map.items():
            if idx < len(cleaned):
                field_data[field_name] = cleaned[idx]

        duty_code = normalize_duty_code(field_data.get("duty_code", ""))
        if not duty_code:
            duty_code = _extract_code_from_cells(cleaned, mode=mode)
        staff_name = field_data.get("staff_name", "")
        if not staff_name:
            staff_name = _pick_staff_name(cleaned, exclude=set(cleaned) - {""})

        if not duty_code or not staff_name:
            continue

        if mode == "STANDBY":
            duty_type = "STANDBY"
            source_section = "STANDBY"
        else:
            duty_type = "SRD"
            source_section = "SUPPORTING_REQUIREMENTS"

        expanded_names, source_raw_cell = _expand_supplemental_staff_names(staff_name)
        for individual_name in expanded_names:
            result.entries.append(
                SupplementalDutyEntry(
                    raw_staff_name=individual_name,
                    duty_code=duty_code,
                    duty_type=duty_type,
                    source_section=source_section,
                    source_page=current_page,
                    date_label=field_data.get("date_label", ""),
                    session_label=field_data.get("session_label", ""),
                    source_raw_cell=source_raw_cell,
                )
            )

    return result


def parse_supplemental_duties_from_pdf(pdf_bytes: bytes) -> SupplementalDutyParseResult:
    page_rows = extract_page_aware_table_rows(pdf_bytes)
    return parse_supplemental_duties_from_page_rows(page_rows)


def source_section_for_regular_code(duty_code: str, *, page_text: str = "") -> str:
    unit = detect_unit_section(page_text)
    if unit:
        return unit
    prefix = (duty_code or "")[:1].upper()
    if prefix == "M":
        return "MCE"
    if prefix == "E":
        return "EECE"
    if prefix == "C":
        return "CAE"
    return "EECE"
