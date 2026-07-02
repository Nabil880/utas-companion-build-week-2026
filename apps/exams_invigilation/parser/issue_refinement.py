"""Downgrade non-primary duty issues after merge and special-session recovery."""

from __future__ import annotations

from apps.exams_invigilation.models import PdfExtractionIssue
from apps.exams_invigilation.parser import ParseIssue, RowProcessorResult
from apps.exams_invigilation.parser.exam_index_tokens import extract_index_token


def _warning(code: str, message: str, *, row_index=None, field_name: str = "", raw_value: str = "") -> ParseIssue:
    return ParseIssue(
        severity=PdfExtractionIssue.SEVERITY_WARNING,
        issue_code=code,
        message=message,
        row_index=row_index,
        field_name=field_name,
        raw_value=raw_value,
    )


def _info(code: str, message: str, *, row_index=None, field_name: str = "", raw_value: str = "") -> ParseIssue:
    return ParseIssue(
        severity=PdfExtractionIssue.SEVERITY_INFO,
        issue_code=code,
        message=message,
        row_index=row_index,
        field_name=field_name,
        raw_value=raw_value,
    )


def classify_missing_index(duty: dict) -> str:
    row_kind = duty.get("row_kind", "PRIMARY_EXAM_DUTY")
    if row_kind == "COURSE_COMPONENT":
        return "COURSE_COMPONENT"
    if row_kind in {"MERGED_FRAGMENT"} or duty.get("merged_into_row_index"):
        return "COURSE_COMPONENT"
    if row_kind == "SECTION_CONTINUATION" or duty.get("is_section_continuation"):
        return "SECTION_CONTINUATION"
    if row_kind == "SPECIAL_SESSION_CHART_ONLY":
        return "SPECIAL_SESSION"
    if duty.get("missing_index_class"):
        return duty["missing_index_class"]
    if not duty.get("course_code"):
        return "NOISE"
    return "TRUE_MISSING_INDEX"


def refine_blocking_issues_after_merge(processor_result: RowProcessorResult) -> list[ParseIssue]:
    duties_by_row = {d["source_row_index"]: d for d in processor_result.duties}
    merged_rows = set()
    for duty in processor_result.duties:
        for comp in (duty.get("raw_row_json") or {}).get("merged_components", []):
            merged_rows.add(comp.get("source_row_index"))

    refined: list[ParseIssue] = []
    for issue in processor_result.issues:
        row_index = issue.row_index
        duty = duties_by_row.get(row_index) if row_index is not None else None

        if row_index in merged_rows:
            if issue.issue_code in {"MISSING_EXAM_INDEX", "MISSING_INVIGILATOR"}:
                refined.append(
                    _info(
                        f"{issue.issue_code}_MERGED_FRAGMENT",
                        issue.message + " Row merged into a primary duty.",
                        row_index=row_index,
                        field_name=issue.field_name,
                    )
                )
                continue

        if issue.issue_code == "MISSING_EXAM_INDEX" and duty:
            classification = classify_missing_index(duty)
            duty["missing_index_class"] = classification
            if classification in {"COURSE_COMPONENT", "SECTION_CONTINUATION", "SPECIAL_SESSION", "NOISE"}:
                refined.append(
                    _warning(
                        "MISSING_EXAM_INDEX_DOWNGRADED",
                        f"{issue.message} Classified as {classification}.",
                        row_index=row_index,
                    )
                )
                continue
            if extract_index_token(duty.get("exam_index", "")):
                refined.append(
                    _info(
                        "MISSING_EXAM_INDEX_RECOVERED",
                        f"Exam index present on duty row ({duty.get('exam_index')}).",
                        row_index=row_index,
                    )
                )
                continue

        if issue.issue_code == "MISSING_INVIGILATOR" and duty:
            row_kind = duty.get("row_kind", "PRIMARY_EXAM_DUTY")
            raw = duty.get("raw_row_json") or {}
            if raw.get("invigilator_1") or raw.get("invigilator_2"):
                continue
            if row_kind in {"COURSE_COMPONENT", "SECTION_CONTINUATION", "MERGED_FRAGMENT", "SPECIAL_SESSION_CHART_ONLY"}:
                refined.append(
                    _warning(
                        "MISSING_INVIGILATOR_DOWNGRADED",
                        f"{issue.message} Classified as non-primary ({row_kind}).",
                        row_index=row_index,
                        field_name=issue.field_name,
                    )
                )
                continue

        refined.append(issue)

    return refined


def count_true_primary_blockers(processor_result: RowProcessorResult) -> dict:
    duties_by_row = {d["source_row_index"]: d for d in processor_result.duties}
    counts = {
        "MISSING_EXAM_INDEX": 0,
        "MISSING_INVIGILATOR": 0,
        "CHART_CODE_UNLINKED": 0,
        "other": 0,
    }
    for issue in processor_result.issues:
        if issue.severity != PdfExtractionIssue.SEVERITY_BLOCKING:
            continue
        code = issue.issue_code
        if code not in counts:
            counts["other"] += 1
            continue
        duty = duties_by_row.get(issue.row_index) if issue.row_index is not None else None
        if code == "MISSING_EXAM_INDEX" and duty:
            if classify_missing_index(duty) != "TRUE_MISSING_INDEX":
                continue
        if code == "MISSING_INVIGILATOR" and duty:
            if duty.get("row_kind") != "PRIMARY_EXAM_DUTY":
                continue
        counts[code] += 1
    return counts
