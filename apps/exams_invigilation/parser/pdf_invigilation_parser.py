"""Extract invigilation schedule tables from official PDF bytes."""

from __future__ import annotations

import io
from dataclasses import dataclass

import pdfplumber

from apps.exams_invigilation.parser.duty_code_classifier import text_looks_like_staff_duty_chart_title
from .annexure_guard import page_should_stop_parsing, row_looks_like_annexure
from .index_recovery import apply_index_first_recovery, build_index_map_from_table_duties, merge_index_maps
from .exam_index_scanner import build_exam_index_map_from_pdf
from .duty_merge import merge_fragmented_duties
from .special_session_recovery import recover_special_chart_sessions
from .issue_refinement import refine_blocking_issues_after_merge
from .reconciliation import merge_reconciliation_issues, reconcile_schedule_with_chart
from .row_processor import process_schedule_rows
from .table_normalizer import normalize_schedule_rows


from . import NormalizedScheduleRow, RowProcessorResult

from .staff_duty_chart_parser import extract_staff_duty_chart_from_pdf
from .supplemental_duty_parser import (
    SupplementalDutyParseResult,
    parse_supplemental_duties_from_pdf,
)

PARSER_VERSION = "1.6.0"


@dataclass
class PdfParseResult:
    processor_result: RowProcessorResult
    committee_metadata: dict
    parser_version: str = PARSER_VERSION
    skipped_sections: list[str] | None = None
    chart_result: object | None = None
    reconciliation_result: object | None = None
    index_map_summary: dict | None = None
    recovery_summary: dict | None = None
    merge_summary: dict | None = None
    special_session_summary: dict | None = None
    supplemental_duty_result: SupplementalDutyParseResult | None = None


def _extract_committee_metadata(full_text: str) -> dict:
    lines = [line.strip() for line in (full_text or "").splitlines() if line.strip()]
    metadata: dict = {"header_lines": lines[:20]}
    for line in lines[:40]:
        lowered = line.casefold()
        if "final exam" in lowered and "committee" in lowered:
            metadata["final_exam_committee_line"] = line
        if "coordinator" in lowered:
            metadata.setdefault("coordinator_lines", []).append(line)
        if "assessment committee" in lowered:
            metadata["assessment_committee_line"] = line
    return metadata


def extract_tables_from_pdf(pdf_bytes: bytes) -> tuple[list[list[str]], list[str]]:
    """
    Extract raw table rows across all schedule pages.
    Stops when an annexure form table begins after schedule content has started.
    """
    rows: list[list[str]] = []
    skipped_sections: list[str] = []
    schedule_started = False

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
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
                        return rows, skipped_sections
                    if any(cells):
                        rows.append(cells)
                        from .annexure_guard import row_looks_like_schedule_header, row_looks_like_unsupported_section

                        if row_looks_like_schedule_header(cells):
                            schedule_started = True
                        if row_looks_like_unsupported_section(cells):
                            label = cells[0][:80] if cells else "Unsupported section"
                            if label not in skipped_sections:
                                skipped_sections.append(label)

    return rows, skipped_sections


def parse_invigilation_pdf(pdf_bytes: bytes) -> PdfParseResult:
    table_rows, skipped_sections = extract_tables_from_pdf(pdf_bytes)
    normalized = normalize_schedule_rows(table_rows, skipped_sections=skipped_sections)
    processor_result = process_schedule_rows(normalized, skipped_sections=skipped_sections)

    text_index_map = build_exam_index_map_from_pdf(pdf_bytes)
    table_index_map = build_index_map_from_table_duties(processor_result)
    index_map = merge_index_maps(text_index_map, table_index_map)

    supplemental_duty_result = parse_supplemental_duties_from_pdf(pdf_bytes)
    chart_result = extract_staff_duty_chart_from_pdf(pdf_bytes)
    recovery_summary = apply_index_first_recovery(processor_result, index_map, chart_result)
    merge_summary = merge_fragmented_duties(processor_result)
    special_session_summary = recover_special_chart_sessions(processor_result, chart_result, index_map)

    reconciliation_result = reconcile_schedule_with_chart(processor_result, chart_result)
    processor_result = merge_reconciliation_issues(processor_result, reconciliation_result)
    processor_result.issues = refine_blocking_issues_after_merge(processor_result)
    if reconciliation_result.summary is not None:
        reconciliation_result.summary["index_recovery"] = recovery_summary
        reconciliation_result.summary["index_map"] = index_map.summary()
        reconciliation_result.summary["duty_merge"] = merge_summary
        reconciliation_result.summary["special_sessions"] = special_session_summary
        reconciliation_result.summary["blocking_after_refinement"] = processor_result.blocking_issue_count
        reconciliation_result.summary["supplemental_duty_parse"] = {
            "standby_entries": len(
                [e for e in supplemental_duty_result.entries if e.duty_type == "STANDBY"]
            ),
            "srd_entries": len([e for e in supplemental_duty_result.entries if e.duty_type == "SRD"]),
            "standby_sections_found": supplemental_duty_result.standby_sections_found > 0,
            "srd_sections_found": supplemental_duty_result.srd_sections_found > 0,
        }

    full_text = ""
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            full_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    except Exception:
        full_text = ""

    return PdfParseResult(
        processor_result=processor_result,
        committee_metadata=_extract_committee_metadata(full_text),
        parser_version=PARSER_VERSION,
        skipped_sections=skipped_sections,
        chart_result=chart_result,
        reconciliation_result=reconciliation_result,
        index_map_summary=index_map.summary(),
        recovery_summary=recovery_summary,
        merge_summary=merge_summary,
        special_session_summary=special_session_summary,
        supplemental_duty_result=supplemental_duty_result,
    )


def parse_normalized_rows(rows: list[NormalizedScheduleRow]) -> PdfParseResult:
    """Test/helper entrypoint without PDF bytes."""
    processor_result = process_schedule_rows(rows)
    return PdfParseResult(
        processor_result=processor_result,
        committee_metadata={},
        parser_version=PARSER_VERSION,
        skipped_sections=[],
    )
