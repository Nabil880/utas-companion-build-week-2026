"""Chart-informed invigilator suggestions and chart-code gap investigation."""

from __future__ import annotations

from dataclasses import dataclass, field

from apps.exams_invigilation.parser.duty_code_classifier import CLASS_REGULAR_EXAM_INDEX, normalize_duty_code
from apps.exams_invigilation.parser.staff_duty_chart_parser import StaffDutyChartParseResult
from apps.exams_invigilation.services.staff_matching import match_staff_name

SUGGESTION_SOURCE_CHART = "CHART_SUGGESTION"


@dataclass
class ChartInvigilatorSuggestion:
    source_row_index: int
    exam_index: str
    course_code: str
    course_title: str
    exam_date: str
    time: str
    room_number: str
    issue_resolved: str
    current_invigilators: list[str]
    chart_candidates: list[dict]
    source: str = SUGGESTION_SOURCE_CHART

    def to_dict(self) -> dict:
        return {
            "source_row_index": self.source_row_index,
            "exam_index": self.exam_index,
            "course_code": self.course_code,
            "course_title": self.course_title,
            "exam_date": self.exam_date,
            "time": self.time,
            "room_number": self.room_number,
            "issue_resolved": self.issue_resolved,
            "current_invigilators": self.current_invigilators,
            "chart_candidates": self.chart_candidates,
            "source": self.source,
            "auto_applied": False,
        }


@dataclass
class GapClosureAttempt:
    chart_code: str
    staff_name_raw: str
    date_label: str
    session_label: str
    linked: bool
    link_reason: str
    matched_row_index: int | None = None

    def to_dict(self) -> dict:
        return {
            "chart_code": self.chart_code,
            "staff_name_raw": self.staff_name_raw,
            "date_label": self.date_label,
            "session_label": self.session_label,
            "linked": self.linked,
            "link_reason": self.link_reason,
            "matched_row_index": self.matched_row_index,
        }


@dataclass
class ChartInformedRefinement:
    suggestions: list[ChartInvigilatorSuggestion] = field(default_factory=list)
    gap_attempts: list[GapClosureAttempt] = field(default_factory=list)
    unresolved_chart_codes: list[dict] = field(default_factory=list)
    suggestion_row_indexes: set[int] = field(default_factory=set)
    linked_via_gap_count: int = 0

    @property
    def suggestion_count(self) -> int:
        return len(self.suggestions)


def _chart_staff_by_index(chart_result: StaffDutyChartParseResult) -> dict[str, list[dict]]:
    by_index: dict[str, list[dict]] = {}
    for row in chart_result.rows:
        for cell in row.cells:
            if cell.code_classification != CLASS_REGULAR_EXAM_INDEX:
                continue
            code = cell.duty_code_normalized
            by_index.setdefault(code, []).append(
                {
                    "staff_name_raw": row.staff_name_raw,
                    "mobile_number": row.mobile_number,
                    "chart_serial": row.serial_number,
                    "date_label": cell.date_label,
                    "session_label": cell.session_label,
                    "staff_profile_id": row.staff_profile_id,
                    "match_status": row.match_status,
                }
            )
    return by_index


def _duty_invigilator_names(assignments_by_row: dict[int, list[dict]], row_index: int) -> list[str]:
    return [a["staff_name_raw"] for a in assignments_by_row.get(row_index, []) if a.get("staff_name_raw")]


def build_chart_invigilator_suggestions(
    processor_result,
    chart_result: StaffDutyChartParseResult,
) -> ChartInformedRefinement:
    refinement = ChartInformedRefinement()
    if not chart_result.chart_found:
        return refinement

    chart_staff = _chart_staff_by_index(chart_result)
    assignments_by_row: dict[int, list[dict]] = {}
    for assignment in processor_result.assignments:
        assignments_by_row.setdefault(assignment["source_row_index"], []).append(assignment)

    preview_by_row = {row["row_index"]: row for row in processor_result.preview_rows}

    for duty in processor_result.duties:
        row_kind = duty.get("row_kind", "PRIMARY_EXAM_DUTY")
        if row_kind not in {"PRIMARY_EXAM_DUTY", "SECTION_CONTINUATION"}:
            continue
        index = normalize_duty_code(duty.get("exam_index", ""))
        if not index:
            continue
        current = _duty_invigilator_names(assignments_by_row, duty["source_row_index"])
        if current:
            continue
        candidates = chart_staff.get(index, [])
        if not candidates:
            continue
        preview = preview_by_row.get(duty["source_row_index"], {})
        refinement.suggestions.append(
            ChartInvigilatorSuggestion(
                source_row_index=duty["source_row_index"],
                exam_index=index,
                course_code=duty.get("course_code", ""),
                course_title=duty.get("course_title", ""),
                exam_date=preview.get("exam_date", ""),
                time=preview.get("time", ""),
                room_number=duty.get("room_number", ""),
                issue_resolved="MISSING_INVIGILATOR",
                current_invigilators=current,
                chart_candidates=candidates,
            )
        )
        refinement.suggestion_row_indexes.add(duty["source_row_index"])

    return refinement


def investigate_chart_code_gaps(
    processor_result,
    chart_result: StaffDutyChartParseResult,
    *,
    duties_by_index: dict[str, list[dict]],
) -> ChartInformedRefinement:
    refinement = ChartInformedRefinement()
    if not chart_result.chart_found:
        return refinement

    duties_without_index = [d for d in processor_result.duties if not normalize_duty_code(d.get("exam_index", ""))]
    duties_by_row = {d["source_row_index"]: d for d in processor_result.duties}

    seen_unlinked: set[tuple[str, str]] = set()

    for chart_row in chart_result.rows:
        for cell in chart_row.cells:
            if cell.code_classification != CLASS_REGULAR_EXAM_INDEX:
                continue
            if cell.is_special_session:
                continue
            code = cell.duty_code_normalized
            if duties_by_index.get(code):
                continue
            key = (code, chart_row.staff_name_raw)
            if key in seen_unlinked:
                continue
            seen_unlinked.add(key)

            attempt = GapClosureAttempt(
                chart_code=code,
                staff_name_raw=chart_row.staff_name_raw,
                date_label=cell.date_label,
                session_label=cell.session_label,
                linked=False,
                link_reason="No detailed ExamDuty with this exam index.",
            )

            for duty in duties_without_index:
                if duty.get("row_kind") == "COURSE_COMPONENT":
                    continue
                preview_match = _fragment_matches_chart_cell(duty, chart_row, cell, duties_by_row)
                if preview_match:
                    attempt.linked = True
                    attempt.link_reason = (
                        f"Possible schedule fragment at row {duty['source_row_index']} "
                        f"({duty.get('course_code', '')}) missing exam index; chart has {code}."
                    )
                    attempt.matched_row_index = duty["source_row_index"]
                    refinement.linked_via_gap_count += 1
                    break

            if not attempt.linked:
                staff_match = match_staff_name(chart_row.staff_name_raw)
                refinement.unresolved_chart_codes.append(
                    {
                        "chart_code": code,
                        "staff_name_raw": chart_row.staff_name_raw,
                        "date_label": cell.date_label,
                        "session_label": cell.session_label,
                        "mobile_number": chart_row.mobile_number,
                        "reason": attempt.link_reason,
                        "staff_profile_id": staff_match.profile_id,
                    }
                )

            refinement.gap_attempts.append(attempt)

    return refinement


def _fragment_matches_chart_cell(duty: dict, chart_row, cell, duties_by_row: dict[int, dict]) -> bool:
    """Heuristic: continuation fragment may belong to chart cell when staff name appears on duty row."""
    row_index = duty["source_row_index"]
    duty_names = set()
    for key in ("invigilator_1", "invigilator_2"):
        name = (duty.get("raw_row_json") or {}).get(key) or ""
        if name:
            duty_names.add(name.casefold())
    for sibling in duties_by_row.values():
        if sibling["source_row_index"] == row_index:
            continue
        if sibling.get("course_code") != duty.get("course_code"):
            continue
    chart_name = chart_row.staff_name_raw.casefold()
    if chart_name in duty_names:
        return True
    if duty.get("is_section_continuation") and duty.get("room_number"):
        return True
    return False


def merge_refinements(*parts: ChartInformedRefinement) -> ChartInformedRefinement:
    merged = ChartInformedRefinement()
    seen_suggestion_rows: set[int] = set()
    for part in parts:
        for suggestion in part.suggestions:
            if suggestion.source_row_index in seen_suggestion_rows:
                continue
            seen_suggestion_rows.add(suggestion.source_row_index)
            merged.suggestions.append(suggestion)
            merged.suggestion_row_indexes.add(suggestion.source_row_index)
        merged.gap_attempts.extend(part.gap_attempts)
        merged.unresolved_chart_codes.extend(part.unresolved_chart_codes)
        merged.linked_via_gap_count += part.linked_via_gap_count
    return merged
