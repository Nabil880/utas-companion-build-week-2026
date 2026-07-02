"""Parse consolidated staff-duty chart pages from official invigilation PDFs."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pdfplumber

from apps.exams_invigilation.parser.duty_code_classifier import (
    classify_duty_code,
    normalize_duty_code,
    text_looks_like_staff_duty_chart_title,
)
from apps.exams_invigilation.parser.special_session import detect_special_session
from apps.exams_invigilation.services.staff_matching import match_staff_name


def _clean(value) -> str:
    if value is None:
        return ""
    return " ".join(str(value).replace("\u00a0", " ").split()).strip()


def _is_serial_cell(value: str) -> bool:
    return bool(re.fullmatch(r"\d+", _clean(value)))


def _is_note_row(cells: list[str]) -> bool:
    joined = _clean(" ".join(cells)).casefold()
    return joined.startswith("note:") or "unit exam index numbers" in joined


@dataclass
class ChartColumnMeta:
    column_index: int
    date_label: str
    session_label: str
    is_special_session: bool = False
    special_session_key: str = ""
    special_session_label: str = ""
    normalized_session_label: str = ""
    special_session_confidence: float = 0.0


@dataclass
class ChartDutyCell:
    column_index: int
    date_label: str
    session_label: str
    duty_code_raw: str
    duty_code_normalized: str
    code_classification: str
    is_special_session: bool = False
    special_session_key: str = ""
    special_session_label: str = ""
    normalized_session_label: str = ""
    raw_date_label: str = ""
    raw_session_label: str = ""
    special_session_confidence: float = 0.0
    can_link_to_detailed_duty: bool = True


@dataclass
class ChartStaffRow:
    serial_number: str
    staff_name_raw: str
    mobile_number: str
    remarks: str
    duty_count: int | None
    source_page: int
    staff_profile_id: int | None = None
    match_status: str = "UNMATCHED"
    cells: list[ChartDutyCell] = field(default_factory=list)
    raw_row_json: dict = field(default_factory=dict)


@dataclass
class StaffDutyChartParseResult:
    chart_found: bool
    rows: list[ChartStaffRow]
    column_meta: list[ChartColumnMeta]
    source_pages: list[int] = field(default_factory=list)

    @property
    def duty_cell_count(self) -> int:
        return sum(len(row.cells) for row in self.rows)


def _build_column_meta(table: list[list]) -> list[ChartColumnMeta]:
    if len(table) < 4:
        return []
    dates_row = table[2] if len(table) > 2 else []
    sessions_row = table[3] if len(table) > 3 else []
    max_cols = max(len(dates_row), len(sessions_row))
    current_date = ""
    meta: list[ChartColumnMeta] = []
    for col in range(3, max_cols - 2):
        date_cell = _clean(dates_row[col] if col < len(dates_row) else "")
        if date_cell and date_cell.casefold() not in {"mobile", "number"}:
            current_date = date_cell
        session_cell = _clean(sessions_row[col] if col < len(sessions_row) else "")
        if not session_cell:
            continue
        lowered = session_cell.casefold()
        if lowered in {"remarks", "no of duties", "staff name", "s no"}:
            continue
        special = detect_special_session(current_date, session_cell) or {}
        meta.append(
            ChartColumnMeta(
                column_index=col,
                date_label=current_date,
                session_label=session_cell,
                is_special_session=bool(special.get("is_special_session")),
                special_session_key=special.get("special_session_key", ""),
                special_session_label=special.get("special_session_label", ""),
                normalized_session_label=special.get("normalized_session_label", ""),
                special_session_confidence=float(special.get("confidence", 0.0)),
            )
        )
    return meta


def _parse_chart_table(table: list[list], *, source_page: int, column_meta: list[ChartColumnMeta]) -> list[ChartStaffRow]:
    rows: list[ChartStaffRow] = []
    if len(table) < 5:
        return rows

    remarks_col = max((m.column_index for m in column_meta), default=0) + 1
    duty_count_col = remarks_col + 1

    for raw_row in table[4:]:
        cells = [("" if c is None else str(c)) for c in (raw_row or [])]
        if not any(_clean(c) for c in cells):
            continue
        if _is_note_row(cells):
            continue
        serial = _clean(cells[0] if cells else "")
        if not _is_serial_cell(serial):
            continue

        staff_name = _clean(cells[1] if len(cells) > 1 else "")
        mobile = _clean(cells[2] if len(cells) > 2 else "")
        remarks = _clean(cells[remarks_col] if len(cells) > remarks_col else "")
        duty_count_raw = _clean(cells[duty_count_col] if len(cells) > duty_count_col else "")
        duty_count = None
        if duty_count_raw.isdigit():
            duty_count = int(duty_count_raw)

        staff_match = match_staff_name(staff_name) if staff_name else None
        chart_cells: list[ChartDutyCell] = []
        for col_meta in column_meta:
            raw_code = _clean(cells[col_meta.column_index] if col_meta.column_index < len(cells) else "")
            if not raw_code:
                continue
            normalized = normalize_duty_code(raw_code)
            chart_cells.append(
                ChartDutyCell(
                    column_index=col_meta.column_index,
                    date_label=col_meta.date_label,
                    session_label=col_meta.session_label,
                    duty_code_raw=raw_code,
                    duty_code_normalized=normalized,
                    code_classification=classify_duty_code(raw_code),
                    is_special_session=col_meta.is_special_session,
                    special_session_key=col_meta.special_session_key,
                    special_session_label=col_meta.special_session_label,
                    normalized_session_label=col_meta.normalized_session_label,
                    raw_date_label=col_meta.date_label,
                    raw_session_label=col_meta.session_label,
                    special_session_confidence=col_meta.special_session_confidence,
                    can_link_to_detailed_duty=not col_meta.is_special_session,
                )
            )

        rows.append(
            ChartStaffRow(
                serial_number=serial,
                staff_name_raw=staff_name,
                mobile_number=mobile,
                remarks=remarks,
                duty_count=duty_count,
                source_page=source_page,
                staff_profile_id=staff_match.profile_id if staff_match else None,
                match_status=staff_match.status if staff_match else "UNMATCHED",
                cells=chart_cells,
                raw_row_json={"cells": cells},
            )
        )
    return rows


def extract_staff_duty_chart_from_pdf(pdf_bytes: bytes) -> StaffDutyChartParseResult:
    chart_rows: list[ChartStaffRow] = []
    column_meta: list[ChartColumnMeta] = []
    source_pages: list[int] = []
    chart_found = False

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            page_text = page.extract_text() or ""
            if not text_looks_like_staff_duty_chart_title(page_text):
                continue
            chart_found = True
            source_pages.append(page_number)
            tables = page.extract_tables() or []
            if not tables:
                continue
            table = tables[0]
            if not column_meta:
                column_meta = _build_column_meta(table)
            chart_rows.extend(_parse_chart_table(table, source_page=page_number, column_meta=column_meta))

    # Deduplicate by serial number when pages repeat headers.
    seen_serials: set[str] = set()
    unique_rows: list[ChartStaffRow] = []
    for row in chart_rows:
        if row.serial_number in seen_serials:
            continue
        seen_serials.add(row.serial_number)
        unique_rows.append(row)

    return StaffDutyChartParseResult(
        chart_found=chart_found,
        rows=unique_rows,
        column_meta=column_meta,
        source_pages=source_pages,
    )


def chart_rows_to_dicts(result: StaffDutyChartParseResult) -> tuple[list[dict], list[dict]]:
    """Serialize chart parse output for persistence and reconciliation."""
    row_dicts: list[dict] = []
    cell_dicts: list[dict] = []
    for row in result.rows:
        row_key = f"chart-{row.serial_number}"
        row_dicts.append(
            {
                "key": row_key,
                "serial_number": row.serial_number,
                "staff_name_raw": row.staff_name_raw,
                "mobile_number": row.mobile_number,
                "remarks": row.remarks,
                "duty_count": row.duty_count,
                "source_page": row.source_page,
                "staff_profile_id": row.staff_profile_id,
                "match_status": row.match_status,
                "raw_row_json": row.raw_row_json,
            }
        )
        for cell in row.cells:
            cell_dicts.append(
                {
                    "chart_row_key": row_key,
                    "column_index": cell.column_index,
                    "date_label": cell.date_label,
                    "session_label": cell.session_label,
                    "duty_code_raw": cell.duty_code_raw,
                    "duty_code_normalized": cell.duty_code_normalized,
                    "code_classification": cell.code_classification,
                    "is_special_session": cell.is_special_session,
                    "special_session_key": cell.special_session_key,
                    "normalized_session_label": cell.normalized_session_label,
                }
            )
    return row_dicts, cell_dicts
