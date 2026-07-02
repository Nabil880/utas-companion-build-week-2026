"""Reconcile detailed schedule extraction with consolidated staff-duty chart."""

from __future__ import annotations

from dataclasses import dataclass, field

from apps.exams_invigilation.models import PdfExtractionIssue
from apps.exams_invigilation.parser import ParseIssue, RowProcessorResult
from apps.exams_invigilation.parser.chart_informed_refinement import (
    build_chart_invigilator_suggestions,
    investigate_chart_code_gaps,
    merge_refinements,
)
from apps.exams_invigilation.parser.duty_code_classifier import (
    CLASS_REGULAR_EXAM_INDEX,
    normalize_duty_code,
    chart_duty_count_codes_from_cells,
)
from apps.exams_invigilation.parser.parser_profile import chart_required_for_profile, detect_parser_profile
from apps.exams_invigilation.parser.scope_classifier import (
    SCOPE_EXPECTED_OUT_OF_CHART,
    SCOPE_POSSIBLE_GAP,
    SCOPE_TRUE_RECONCILIATION_GAP,
    classify_schedule_only_index,
)
from apps.exams_invigilation.parser.staff_duty_chart_parser import StaffDutyChartParseResult
from apps.exams_invigilation.services.staff_matching import match_staff_name


@dataclass
class ReconciliationResult:
    issues: list[ParseIssue] = field(default_factory=list)
    linked_cell_count: int = 0
    unlinked_regular_code_count: int = 0
    chart_row_count: int = 0
    chart_cell_count: int = 0
    chart_found: bool = False
    parser_profile: str = ""
    summary: dict = field(default_factory=dict)
    suggestions: list[dict] = field(default_factory=list)

    @property
    def blocking_issue_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING)


def _blocking(code: str, message: str, *, row_index=None, field_name: str = "", raw_value: str = "") -> ParseIssue:
    return ParseIssue(
        severity=PdfExtractionIssue.SEVERITY_BLOCKING,
        issue_code=code,
        message=message,
        row_index=row_index,
        field_name=field_name,
        raw_value=raw_value,
    )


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


def _normalize_exam_index(value: str) -> str:
    return normalize_duty_code(value)


def _is_detailed_schedule_duty(duty: dict) -> bool:
    return duty.get("row_kind") not in {"SPECIAL_SESSION_CHART_ONLY", "MERGED_FRAGMENT"}


def _refine_processor_issues(
    processor_result: RowProcessorResult,
    *,
    refinement,
    chart_staff_by_index: dict[str, set[str]],
    duties_by_index: dict[str, list[dict]],
    index_duty_counts: dict[str, int],
    chart_regular_indexes: set[str],
    blocking_before: int,
) -> list[ParseIssue]:
    """Apply chart-informed downgrades and scope-aware reclassification."""
    refined: list[ParseIssue] = []
    suggestion_rows = refinement.suggestion_row_indexes
    gap_linked_codes = {
        a.chart_code
        for a in refinement.gap_attempts
        if a.linked and a.chart_code
    }
    unresolved_keys = {
        (item["chart_code"], item["staff_name_raw"]) for item in refinement.unresolved_chart_codes
    }

    for issue in processor_result.issues:
        code = issue.issue_code
        row_index = issue.row_index

        if code == "MISSING_INVIGILATOR" and row_index in suggestion_rows:
            refined.append(
                _warning(
                    "MISSING_INVIGILATOR_CHART_SUGGESTION",
                    issue.message + " Chart staff candidate(s) available for Head review.",
                    row_index=row_index,
                    field_name=issue.field_name,
                    raw_value=issue.raw_value,
                )
            )
            continue

        if code == "MISSING_INVIGILATOR" and row_index is not None:
            duty = next((d for d in processor_result.duties if d["source_row_index"] == row_index), None)
            if duty and duty.get("row_kind") == "SECTION_CONTINUATION":
                refined.append(
                    _warning(
                        code,
                        issue.message,
                        row_index=row_index,
                        field_name=issue.field_name,
                        raw_value=issue.raw_value,
                    )
                )
                continue

        if code == "CHART_CODE_UNLINKED":
            from apps.exams_invigilation.parser.special_session import is_eseries_code

            if is_eseries_code(issue.raw_value or ""):
                item = next(
                    (u for u in refinement.unresolved_chart_codes if u["chart_code"] == issue.raw_value),
                    None,
                )
                if item and "17" in (item.get("date_label") or "").casefold():
                    refined.append(
                        _info(
                            "SPECIAL_SESSION_CHART_ONLY",
                            issue.message.replace(
                                "has no matching detailed ExamDuty.",
                                "is a chart-only pre-semester special session (review, not a publish blocker).",
                            ),
                            field_name=issue.field_name,
                            raw_value=issue.raw_value,
                        )
                    )
                    continue
            raw_key = (issue.raw_value, "")
            for item in refinement.unresolved_chart_codes:
                if item["chart_code"] == issue.raw_value:
                    raw_key = (item["chart_code"], item["staff_name_raw"])
                    break
            if issue.raw_value in gap_linked_codes:
                refined.append(
                    _info(
                        "CHART_CODE_FRAGMENT_LINK",
                        issue.message.replace(
                            "has no matching detailed ExamDuty.",
                            "may match a schedule fragment missing exam index (review required).",
                        ),
                        field_name=issue.field_name,
                        raw_value=issue.raw_value,
                    )
                )
                continue
            if raw_key in unresolved_keys or issue.raw_value:
                item = next(
                    (u for u in refinement.unresolved_chart_codes if u["chart_code"] == issue.raw_value),
                    None,
                )
                detail = ""
                if item:
                    detail = (
                        f" Staff: {item['staff_name_raw']}; "
                        f"date/session: {item.get('date_label', '')} {item.get('session_label', '')}; "
                        f"reason: {item.get('reason', '')}"
                    )
                refined.append(
                    _blocking(
                        "CHART_CODE_UNLINKED",
                        issue.message + detail,
                        field_name=issue.field_name,
                        raw_value=issue.raw_value,
                    )
                )
            continue

        if code == "SCHEDULE_INDEX_NOT_IN_CHART":
            index = issue.raw_value
            duty = (duties_by_index.get(index) or [{}])[0]
            scope = classify_schedule_only_index(
                index,
                duty=duty,
                chart_regular_indexes=chart_regular_indexes,
                index_duty_counts=index_duty_counts,
            )
            if scope == SCOPE_EXPECTED_OUT_OF_CHART:
                refined.append(
                    _info(
                        "SCHEDULE_INDEX_EXPECTED_OUT_OF_CHART",
                        issue.message + f" Classified as {scope}.",
                        field_name=issue.field_name,
                        raw_value=index,
                    )
                )
            elif scope == SCOPE_POSSIBLE_GAP:
                refined.append(
                    _warning(
                        "SCHEDULE_INDEX_POSSIBLE_SCOPE_GAP",
                        issue.message + f" Classified as {scope}.",
                        field_name=issue.field_name,
                        raw_value=index,
                    )
                )
            else:
                refined.append(
                    _warning(
                        "SCHEDULE_INDEX_TRUE_RECONCILIATION_GAP",
                        issue.message + f" Classified as {scope}.",
                        field_name=issue.field_name,
                        raw_value=index,
                    )
                )
            continue

        refined.append(issue)

    return refined


def reconcile_schedule_with_chart(
    processor_result: RowProcessorResult,
    chart_result: StaffDutyChartParseResult,
) -> ReconciliationResult:
    blocking_before = processor_result.blocking_issue_count
    parser_profile = detect_parser_profile(chart_found=chart_result.chart_found)
    issues: list[ParseIssue] = []
    linked_cell_count = 0
    unlinked_regular_codes: list[str] = []

    if not chart_result.chart_found:
        if chart_required_for_profile(parser_profile):
            issues.append(
                _blocking(
                    "CHART_NOT_FOUND",
                    "Consolidated staff-duty chart was not found in the PDF (expected pages with EECE UNIT-Exam & invigilation Duties title).",
                )
            )
        return ReconciliationResult(
            issues=issues,
            chart_found=False,
            parser_profile=parser_profile,
            summary={
                "chart_found": False,
                "parser_profile": parser_profile,
                "blocking_before_refinement": blocking_before,
                "blocking_after_refinement": blocking_before + len(issues),
            },
        )

    issues.append(
        _info(
            "CHART_PARSED",
            f"Consolidated staff-duty chart parsed from page(s) {', '.join(str(p) for p in chart_result.source_pages)}.",
        )
    )

    duties_by_index: dict[str, list[dict]] = {}
    index_duty_counts: dict[str, int] = {}
    for duty in processor_result.duties:
        if not _is_detailed_schedule_duty(duty):
            continue
        index = _normalize_exam_index(duty.get("exam_index", ""))
        if not index:
            continue
        duties_by_index.setdefault(index, []).append(duty)
        index_duty_counts[index] = index_duty_counts.get(index, 0) + 1

    assignments_by_row: dict[int, list[dict]] = {}
    for assignment in processor_result.assignments:
        assignments_by_row.setdefault(assignment["source_row_index"], []).append(assignment)

    linked_codes: set[str] = set()
    chart_staff_by_index: dict[str, set[str]] = {}
    chart_issue_keys: set[tuple[str, str]] = set()

    for chart_row in chart_result.rows:
        if chart_row.match_status == "UNMATCHED" and chart_row.staff_name_raw:
            issues.append(
                _warning(
                    "CHART_UNMATCHED_STAFF",
                    f"Chart staff {chart_row.staff_name_raw!r} could not be matched to a StaffProfile.",
                    field_name="staff_name",
                    raw_value=chart_row.staff_name_raw,
                )
            )

        chart_duty_codes = chart_duty_count_codes_from_cells(chart_row.cells)
        regular_codes = [
            cell.duty_code_normalized
            for cell in chart_row.cells
            if cell.code_classification == CLASS_REGULAR_EXAM_INDEX
        ]
        if chart_row.duty_count is not None and len(chart_duty_codes) != chart_row.duty_count:
            issues.append(
                _warning(
                    "CHART_DUTY_COUNT_MISMATCH",
                    (
                        f"Chart row {chart_row.serial_number} ({chart_row.staff_name_raw}): "
                        f"declared {chart_row.duty_count} duties but {len(chart_duty_codes)} "
                        f"chart duty slots were parsed."
                    ),
                    field_name="duty_count",
                    raw_value=str(chart_row.duty_count),
                )
            )

        for cell in chart_row.cells:
            code = cell.duty_code_normalized
            if cell.code_classification != CLASS_REGULAR_EXAM_INDEX:
                continue
            if cell.is_special_session:
                linked_cell_count += 1
                linked_codes.add(code)
                issues.append(
                    _info(
                        "SPECIAL_SESSION_CHART_CELL",
                        (
                            f"Special-session chart code {code} for {chart_row.staff_name_raw!r} "
                            f"under {cell.normalized_session_label or cell.date_label}."
                        ),
                        field_name="exam_index",
                        raw_value=code,
                    )
                )
                continue
            chart_staff_by_index.setdefault(code, set()).add(chart_row.staff_name_raw)
            matching_duties = duties_by_index.get(code, [])
            if matching_duties:
                linked_cell_count += 1
                linked_codes.add(code)
                for duty in matching_duties:
                    row_assignments = assignments_by_row.get(duty["source_row_index"], [])
                    assigned_names = {a["staff_name_raw"].casefold() for a in row_assignments}
                    chart_name = chart_row.staff_name_raw.casefold()
                    if assigned_names and chart_name not in assigned_names:
                        staff_match = match_staff_name(chart_row.staff_name_raw)
                        profile_ids = {a.get("staff_profile_id") for a in row_assignments if a.get("staff_profile_id")}
                        if staff_match.profile_id not in profile_ids:
                            issues.append(
                                _warning(
                                    "SCHEDULE_CHART_STAFF_MISMATCH",
                                    (
                                        f"Exam index {code}: chart assigns {chart_row.staff_name_raw!r} "
                                        f"but detailed schedule lists {', '.join(sorted(assigned_names))}."
                                    ),
                                    field_name="exam_index",
                                    raw_value=code,
                                )
                            )
            else:
                issue_key = (code, chart_row.staff_name_raw)
                if issue_key not in chart_issue_keys:
                    chart_issue_keys.add(issue_key)
                    unlinked_regular_codes.append(code)
                    issues.append(
                        _blocking(
                            "CHART_CODE_UNLINKED",
                            f"Chart regular exam index {code} for {chart_row.staff_name_raw!r} has no matching detailed ExamDuty.",
                            field_name="exam_index",
                            raw_value=code,
                        )
                    )

    schedule_indexes = set(duties_by_index)
    chart_regular_indexes = set(chart_staff_by_index)
    missing_from_chart = schedule_indexes - chart_regular_indexes
    schedule_only_by_scope: dict[str, int] = {
        SCOPE_EXPECTED_OUT_OF_CHART: 0,
        SCOPE_POSSIBLE_GAP: 0,
        SCOPE_TRUE_RECONCILIATION_GAP: 0,
    }
    for index in sorted(missing_from_chart):
        duty = duties_by_index[index][0]
        scope = classify_schedule_only_index(
            index,
            duty=duty,
            chart_regular_indexes=chart_regular_indexes,
            index_duty_counts=index_duty_counts,
        )
        schedule_only_by_scope[scope] = schedule_only_by_scope.get(scope, 0) + 1
        issues.append(
            _warning(
                "SCHEDULE_INDEX_NOT_IN_CHART",
                f"Detailed schedule exam index {index} was not found on the consolidated staff-duty chart.",
                field_name="exam_index",
                raw_value=index,
            )
        )

    suggestion_refinement = build_chart_invigilator_suggestions(processor_result, chart_result)
    gap_refinement = investigate_chart_code_gaps(
        processor_result,
        chart_result,
        duties_by_index=duties_by_index,
    )
    refinement = merge_refinements(suggestion_refinement, gap_refinement)

    processor_result.issues.extend(issues)
    processor_result.issues = _refine_processor_issues(
        processor_result,
        refinement=refinement,
        chart_staff_by_index=chart_staff_by_index,
        duties_by_index=duties_by_index,
        index_duty_counts=index_duty_counts,
        chart_regular_indexes=chart_regular_indexes,
        blocking_before=blocking_before,
    )

    blocking_after = sum(
        1 for i in processor_result.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING
    )

    summary = {
        "chart_found": True,
        "parser_profile": parser_profile,
        "chart_row_count": len(chart_result.rows),
        "chart_cell_count": chart_result.duty_cell_count,
        "linked_regular_code_count": linked_cell_count,
        "unlinked_regular_code_count": len(unlinked_regular_codes),
        "unique_linked_codes": len(linked_codes),
        "source_pages": chart_result.source_pages,
        "chart_suggestions_count": refinement.suggestion_count,
        "chart_suggestions_auto_applied": 0,
        "schedule_only_by_scope": schedule_only_by_scope,
        "gap_fragment_links": refinement.linked_via_gap_count,
        "blocking_before_refinement": blocking_before,
        "blocking_after_refinement": blocking_after,
        "unresolved_chart_codes_count": len(refinement.unresolved_chart_codes),
    }

    return ReconciliationResult(
        issues=processor_result.issues,
        linked_cell_count=linked_cell_count,
        unlinked_regular_code_count=len(unlinked_regular_codes),
        chart_row_count=len(chart_result.rows),
        chart_cell_count=chart_result.duty_cell_count,
        chart_found=True,
        parser_profile=parser_profile,
        summary=summary,
        suggestions=[s.to_dict() for s in refinement.suggestions],
    )


def merge_reconciliation_issues(
    processor_result: RowProcessorResult,
    reconciliation: ReconciliationResult,
) -> RowProcessorResult:
    """Issues are already merged inside reconcile_schedule_with_chart."""
    return processor_result
