"""
Aggregate CIMS handler-package comparison against approved CGA computed results.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from apps.final_results.calculations import ROUNDING_MODE, calculate_offering_results
from apps.final_results.grade_justification import is_failed_letter, normalized_course_pass_grade
from apps.final_results.section_access import normalize_section_label

STATUS_MATCH = "MATCH"
STATUS_MARK_MISMATCH = "MARK_MISMATCH"
STATUS_GRADE_MISMATCH = "GRADE_MISMATCH"
STATUS_RESULT_MISMATCH = "RESULT_MISMATCH"
STATUS_MISSING_IN_CIMS = "MISSING_IN_CIMS"
STATUS_MISSING_IN_CGA = "MISSING_IN_CGA"
STATUS_BLANK_CIMS_MARK = "BLANK_CIMS_MARK"
STATUS_DUPLICATE_CIMS_ROW = "DUPLICATE_CIMS_ROW"
STATUS_WRONG_SECTION_FOR_HANDLER = "WRONG_SECTION_FOR_HANDLER"
STATUS_UNPARSED_ROW = "UNPARSED_ROW"
STATUS_CGA_INCOMPLETE = "CGA_INCOMPLETE"

BLOCKING_STATUSES = {
    STATUS_MARK_MISMATCH,
    STATUS_GRADE_MISMATCH,
    STATUS_RESULT_MISMATCH,
    STATUS_MISSING_IN_CIMS,
    STATUS_MISSING_IN_CGA,
    STATUS_BLANK_CIMS_MARK,
    STATUS_DUPLICATE_CIMS_ROW,
    STATUS_WRONG_SECTION_FOR_HANDLER,
    STATUS_UNPARSED_ROW,
    STATUS_CGA_INCOMPLETE,
}

PACKAGE_NOT_UPLOADED = "NOT_UPLOADED"
PACKAGE_PARTIALLY_UPLOADED = "PARTIALLY_UPLOADED"
PACKAGE_MATCHED = "MATCHED"
PACKAGE_DIFFERENCES_FOUND = "DIFFERENCES_FOUND"


def _normalize_student_number(raw: str) -> str:
    return "".join((raw or "").split()).upper()


def _cga_mark_int(final_total: Decimal | None) -> int | None:
    if final_total is None:
        return None
    return int(final_total.quantize(Decimal("1"), rounding=ROUNDING_MODE))


def _cga_result_label(final_grade: str, pass_grade: str) -> str | None:
    if not final_grade or final_grade == "—":
        return None
    return "F" if is_failed_letter(final_grade, pass_grade) else "P"


def _normalize_assigned_sections(assigned_sections: list[str]) -> list[str]:
    normalized = []
    seen: set[str] = set()
    for raw in assigned_sections or []:
        label = normalize_section_label(raw)
        if not label or label in seen:
            continue
        seen.add(label)
        normalized.append(label)
    return sorted(normalized, key=lambda value: (0, int(value)) if value.isdigit() else (1, value))


def _flatten_cims_rows(parsed_pdfs: list[dict]) -> list[dict]:
    flattened: list[dict] = []
    for pdf_index, parsed in enumerate(parsed_pdfs or []):
        metadata = parsed.get("metadata") or {}
        default_section = normalize_section_label(metadata.get("section") or "")
        for row_index, row in enumerate(parsed.get("rows") or []):
            section = normalize_section_label(row.get("section") or default_section)
            flattened.append(
                {
                    **row,
                    "section": section,
                    "_pdf_index": pdf_index,
                    "_row_index": row_index,
                }
            )
    return flattened


def _uploaded_sections(parsed_pdfs: list[dict], flattened_rows: list[dict]) -> list[str]:
    sections: set[str] = set()
    for parsed in parsed_pdfs or []:
        metadata = parsed.get("metadata") or {}
        section = normalize_section_label(metadata.get("section") or "")
        if section:
            sections.add(section)
    for row in flattened_rows:
        section = normalize_section_label(row.get("section") or "")
        if section:
            sections.add(section)
    return sorted(sections, key=lambda value: (0, int(value)) if value.isdigit() else (1, value))


def _build_empty_summary(
    *,
    assigned_sections: list[str],
    comparison_error: str | None = None,
    metadata_warnings: list[str] | None = None,
) -> dict:
    return {
        "assigned_sections": assigned_sections,
        "uploaded_sections": [],
        "missing_sections": list(assigned_sections),
        "expected_student_count": 0,
        "uploaded_cims_row_count": 0,
        "matched_count": 0,
        "mismatch_count": 0,
        "missing_in_cims_count": 0,
        "missing_in_cga_count": 0,
        "blank_cims_mark_count": 0,
        "duplicate_row_count": 0,
        "wrong_section_count": 0,
        "package_status": PACKAGE_NOT_UPLOADED,
        "can_submit_to_ac_head": False,
        "metadata_warnings": list(metadata_warnings or []),
        "comparison_error": comparison_error,
    }


def _compare_row_status(
    *,
    cga_row,
    cims_row: dict,
    pass_grade: str,
) -> str:
    if not cga_row.is_ready:
        return STATUS_CGA_INCOMPLETE

    cims_marks = cims_row.get("marks")
    cims_grade = cims_row.get("grade")
    cims_result = cims_row.get("result")

    if cims_marks is None and cims_grade is None:
        return STATUS_BLANK_CIMS_MARK

    cga_int = _cga_mark_int(cga_row.final_total)
    if cims_marks is not None and cga_int is not None and cga_int != int(cims_marks):
        return STATUS_MARK_MISMATCH

    if cims_grade is not None and cga_row.final_grade != cims_grade:
        return STATUS_GRADE_MISMATCH

    cga_result = _cga_result_label(cga_row.final_grade, pass_grade)
    if cims_result is not None and cga_result is not None and cims_result != cga_result:
        return STATUS_RESULT_MISMATCH

    return STATUS_MATCH


def compare_cims_package_to_cga(
    offering,
    parsed_pdfs: list[dict],
    *,
    assigned_sections: list[str],
    handler=None,
) -> dict:
    """
    Compare aggregated CIMS PDF rows to CGA results for a handler package.

    Returns comparison_summary_json and comparison_rows_json suitable for future
    package persistence.
    """
    del handler  # reserved for future metadata warnings / audit context

    assigned = _normalize_assigned_sections(assigned_sections)
    metadata_warnings: list[str] = []

    if not assigned:
        summary = _build_empty_summary(
            assigned_sections=[],
            comparison_error="assigned_sections is required for package comparison.",
        )
        return {
            "comparison_summary_json": summary,
            "comparison_rows_json": [],
        }

    parsed_pdfs = list(parsed_pdfs or [])
    if not parsed_pdfs:
        summary = _build_empty_summary(assigned_sections=assigned)
        return {
            "comparison_summary_json": summary,
            "comparison_rows_json": [],
        }

    flattened_rows = _flatten_cims_rows(parsed_pdfs)
    uploaded_sections = _uploaded_sections(parsed_pdfs, flattened_rows)
    missing_sections = [section for section in assigned if section not in set(uploaded_sections)]

    pass_grade = normalized_course_pass_grade(getattr(offering.course, "pass_grade", None))
    expected_rows = [
        row
        for row in calculate_offering_results(offering)
        if normalize_section_label(row.roster_entry.section_number) in assigned
    ]

    cga_by_key: dict[tuple[str, str], object] = {}
    for row in expected_rows:
        section = normalize_section_label(row.roster_entry.section_number)
        student_number = _normalize_student_number(row.roster_entry.student_number)
        if section and student_number:
            cga_by_key[(section, student_number)] = row

    key_occurrences: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in flattened_rows:
        section = normalize_section_label(row.get("section") or "")
        student_number = _normalize_student_number(row.get("student_number") or "")
        if section and student_number:
            key_occurrences[(section, student_number)].append(row)

    comparison_rows: list[dict] = []
    processed_keys: set[tuple[str, str]] = set()

    for row in flattened_rows:
        section = normalize_section_label(row.get("section") or "")
        student_number = _normalize_student_number(row.get("student_number") or "")
        base = {
            "section": section,
            "student_number": student_number,
            "student_name": row.get("student_name") or "",
            "cims_student_name": row.get("student_name") or "",
            "cga_total": None,
            "cims_marks": row.get("marks"),
            "cga_grade": None,
            "cims_grade": row.get("grade"),
            "cims_result": row.get("result"),
            "cga_result": None,
            "pdf_index": row.get("_pdf_index"),
            "row_index": row.get("_row_index"),
        }

        if row.get("_unparsed") or not student_number:
            comparison_rows.append({**base, "status": STATUS_UNPARSED_ROW})
            continue

        key = (section, student_number)
        if key in processed_keys:
            continue
        processed_keys.add(key)

        if len(key_occurrences.get(key, [])) > 1:
            comparison_rows.append({**base, "status": STATUS_DUPLICATE_CIMS_ROW})
            continue

        if section not in assigned:
            comparison_rows.append({**base, "status": STATUS_WRONG_SECTION_FOR_HANDLER})
            continue

        cga_row = cga_by_key.get(key)
        if not cga_row:
            comparison_rows.append({**base, "status": STATUS_MISSING_IN_CGA})
            continue

        cga_total = cga_row.final_total if cga_row.is_ready else None
        cga_grade = cga_row.final_grade if cga_row.is_ready else "—"
        cga_result = _cga_result_label(cga_row.final_grade, pass_grade) if cga_row.is_ready else None
        status = _compare_row_status(cga_row=cga_row, cims_row=row, pass_grade=pass_grade)
        if status == STATUS_CGA_INCOMPLETE:
            metadata_warnings.append(
                f"CGA row incomplete for {student_number} in section {section}; excluded from match."
            )

        comparison_rows.append(
            {
                **base,
                "student_name": cga_row.roster_entry.student_name,
                "cga_total": str(cga_total) if cga_total is not None else "—",
                "cga_grade": cga_grade,
                "cga_result": cga_result,
                "status": status,
            }
        )

    covered_keys = {
        (row.get("section"), row.get("student_number"))
        for row in comparison_rows
        if row.get("student_number")
    }
    for key, cga_row in sorted(cga_by_key.items()):
        if key in covered_keys:
            continue
        section, student_number = key
        if not cga_row.is_ready:
            comparison_rows.append(
                {
                    "section": section,
                    "student_number": student_number,
                    "student_name": cga_row.roster_entry.student_name,
                    "cims_student_name": "",
                    "cga_total": "—",
                    "cims_marks": None,
                    "cga_grade": "—",
                    "cims_grade": None,
                    "cga_result": None,
                    "cims_result": None,
                    "status": STATUS_CGA_INCOMPLETE,
                }
            )
            metadata_warnings.append(
                f"CGA row incomplete for {student_number} in section {section}; excluded from match."
            )
            continue

        comparison_rows.append(
            {
                "section": section,
                "student_number": student_number,
                "student_name": cga_row.roster_entry.student_name,
                "cims_student_name": "",
                "cga_total": str(cga_row.final_total),
                "cims_marks": None,
                "cga_grade": cga_row.final_grade,
                "cims_grade": None,
                "cga_result": _cga_result_label(cga_row.final_grade, pass_grade),
                "cims_result": None,
                "status": STATUS_MISSING_IN_CIMS,
            }
        )

    status_counts = defaultdict(int)
    for row in comparison_rows:
        status_counts[row.get("status")] += 1

    mismatch_count = sum(
        status_counts[status]
        for status in BLOCKING_STATUSES
        if status not in {STATUS_MISSING_IN_CIMS, STATUS_CGA_INCOMPLETE}
    )

    all_sections_uploaded = not missing_sections
    all_expected_ready = all(row.is_ready for row in expected_rows)
    no_blockers = not any(row.get("status") in BLOCKING_STATUSES for row in comparison_rows)

    if (
        all_sections_uploaded
        and all_expected_ready
        and status_counts[STATUS_MISSING_IN_CIMS] == 0
        and status_counts[STATUS_MATCH] == len([row for row in expected_rows if row.is_ready])
        and no_blockers
    ):
        package_status = PACKAGE_MATCHED
    elif missing_sections or status_counts[STATUS_MISSING_IN_CIMS] > 0:
        package_status = PACKAGE_PARTIALLY_UPLOADED
    elif no_blockers and status_counts[STATUS_MATCH] > 0:
        package_status = PACKAGE_MATCHED
    else:
        package_status = PACKAGE_DIFFERENCES_FOUND

    summary = {
        "assigned_sections": assigned,
        "uploaded_sections": uploaded_sections,
        "missing_sections": missing_sections,
        "expected_student_count": len(expected_rows),
        "uploaded_cims_row_count": len(flattened_rows),
        "matched_count": status_counts[STATUS_MATCH],
        "mismatch_count": mismatch_count,
        "missing_in_cims_count": status_counts[STATUS_MISSING_IN_CIMS],
        "missing_in_cga_count": status_counts[STATUS_MISSING_IN_CGA],
        "blank_cims_mark_count": status_counts[STATUS_BLANK_CIMS_MARK],
        "duplicate_row_count": status_counts[STATUS_DUPLICATE_CIMS_ROW],
        "wrong_section_count": status_counts[STATUS_WRONG_SECTION_FOR_HANDLER],
        "package_status": package_status,
        "can_submit_to_ac_head": package_status == PACKAGE_MATCHED,
        "metadata_warnings": metadata_warnings,
    }

    return {
        "comparison_summary_json": summary,
        "comparison_rows_json": comparison_rows,
    }
