"""Apply index-first recovery to table-extracted duties and chart reconciliation."""

from __future__ import annotations

from apps.exams_invigilation.models import PdfExtractionIssue
from apps.exams_invigilation.parser import ParseIssue, RowProcessorResult
from apps.exams_invigilation.parser.duty_code_classifier import normalize_duty_code
from apps.exams_invigilation.parser.exam_index_scanner import ExamIndexMap, IndexCandidate
from apps.exams_invigilation.parser.exam_index_tokens import (
    SOURCE_CHART_BACKFILL,
    SOURCE_INDEX_CELL_RECOVERY,
    SOURCE_TABLE_ROW,
    SOURCE_TEXT_INDEX_SCAN,
    extract_index_token,
)
from apps.exams_invigilation.parser.table_normalizer import parse_date_string, parse_time_string, session_sort_key
from apps.exams_invigilation.parser.staff_duty_chart_parser import StaffDutyChartParseResult
from apps.exams_invigilation.services.staff_matching import match_staff_name


def _info(code: str, message: str, *, row_index=None) -> ParseIssue:
    return ParseIssue(
        severity=PdfExtractionIssue.SEVERITY_INFO,
        issue_code=code,
        message=message,
        row_index=row_index,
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


def build_index_map_from_table_duties(processor_result: RowProcessorResult) -> ExamIndexMap:
    index_map = ExamIndexMap()
    preview_by_row = {row["row_index"]: row for row in processor_result.preview_rows}
    for duty in processor_result.duties:
        raw_index = duty.get("exam_index", "")
        token = extract_index_token(raw_index) or normalize_duty_code(raw_index)
        if not token:
            continue
        preview = preview_by_row.get(duty["source_row_index"], {})
        candidate = IndexCandidate(
            exam_index=token,
            source_page=duty.get("source_page", 0),
            unit_section=duty.get("unit_section", ""),
            exam_day=preview.get("exam_day", ""),
            exam_date=preview.get("exam_date", ""),
            course_code=duty.get("course_code", ""),
            course_title=duty.get("course_title", ""),
            room_number=duty.get("room_number", ""),
            invigilator_1=(duty.get("raw_row_json") or {}).get("invigilator_1", ""),
            invigilator_2=(duty.get("raw_row_json") or {}).get("invigilator_2", ""),
            confidence=0.85 if duty.get("row_kind") == "PRIMARY_EXAM_DUTY" else 0.7,
            source_method=SOURCE_TABLE_ROW,
            raw={"source_row_index": duty["source_row_index"]},
        )
        index_map.add(candidate)
    return index_map


def merge_index_maps(*maps: ExamIndexMap) -> ExamIndexMap:
    merged = ExamIndexMap()
    for index_map in maps:
        for candidate in index_map.all_candidates:
            merged.add(candidate)
    return merged


def _candidate_matches_chart_context(candidate: IndexCandidate, *, date_label: str, session_label: str) -> bool:
    if not date_label and not session_label:
        return True
    if date_label and candidate.exam_date:
        if date_label.replace(" ", "").casefold() not in candidate.exam_date.replace(" ", "").casefold():
            if candidate.exam_date_iso and date_label[:6] not in candidate.exam_date_iso:
                return False
    if session_label and candidate.time:
        session_digits = "".join(ch for ch in session_label if ch.isdigit())
        time_digits = "".join(ch for ch in candidate.time if ch.isdigit())
        if session_digits and time_digits and session_digits[:2] != time_digits[:2]:
            return False
    return True


def apply_index_first_recovery(
    processor_result: RowProcessorResult,
    index_map: ExamIndexMap,
    chart_result: StaffDutyChartParseResult | None = None,
) -> dict:
    """
    Backfill missing indexes/invigilators on duties; add recovered duties for chart-only indexes.
    Returns recovery summary statistics.
    """
    stats = {
        "indexes_recovered_on_rows": 0,
        "invigilators_recovered_on_rows": 0,
        "recovered_duties_added": 0,
        "chart_codes_linked_before": 0,
        "chart_codes_linked_after": 0,
        "missing_exam_index_before": 0,
        "missing_invigilator_before": 0,
        "missing_exam_index_after": 0,
        "missing_invigilator_after": 0,
        "recovered_index_candidates": [],
    }

    duties_by_index: dict[str, list[dict]] = {}
    for duty in processor_result.duties:
        token = extract_index_token(duty.get("exam_index", "")) or normalize_duty_code(duty.get("exam_index", ""))
        if token:
            duties_by_index.setdefault(token, []).append(duty)

    chart_cells: list[tuple[str, str, str, str]] = []
    if chart_result and chart_result.chart_found:
        from apps.exams_invigilation.parser.duty_code_classifier import CLASS_REGULAR_EXAM_INDEX

        for row in chart_result.rows:
            for cell in row.cells:
                if cell.code_classification != CLASS_REGULAR_EXAM_INDEX:
                    continue
                chart_cells.append(
                    (cell.duty_code_normalized, row.staff_name_raw, cell.date_label, cell.session_label)
                )
        stats["chart_codes_linked_before"] = sum(1 for code, _, _, _ in chart_cells if duties_by_index.get(code))

    # Count missing before
    for duty in processor_result.duties:
        row_kind = duty.get("row_kind", "PRIMARY_EXAM_DUTY")
        if row_kind == "COURSE_COMPONENT":
            continue
        if not extract_index_token(duty.get("exam_index", "")):
            if row_kind == "PRIMARY_EXAM_DUTY":
                stats["missing_exam_index_before"] += 1
        inv1 = (duty.get("raw_row_json") or {}).get("invigilator_1", "")
        inv2 = (duty.get("raw_row_json") or {}).get("invigilator_2", "")
        if not inv1 and not inv2 and row_kind == "PRIMARY_EXAM_DUTY":
            stats["missing_invigilator_before"] += 1

    next_row_index = max((d["source_row_index"] for d in processor_result.duties), default=-1) + 1
    new_issues: list[ParseIssue] = []

    # Backfill existing duties from index map.
    for duty in processor_result.duties:
        raw_index = duty.get("exam_index", "")
        token = extract_index_token(raw_index) or normalize_duty_code(raw_index)
        candidate = index_map.get(token) if token else None

        if not token:
            # Try recover index from map using course code + session hints.
            for cand in index_map.all_candidates:
                if cand.course_code and cand.course_code == duty.get("course_code") and cand.exam_index:
                    if duty.get("room_number") and cand.room_number and duty["room_number"] != cand.room_number:
                        continue
                    candidate = cand
                    token = cand.exam_index
                    duty["exam_index"] = token
                    duty["index_recovered"] = True
                    duty["index_recovery_method"] = cand.source_method
                    duty["index_recovery_confidence"] = cand.confidence
                    stats["indexes_recovered_on_rows"] += 1
                    new_issues.append(
                        _info(
                            "INDEX_RECOVERED",
                            f"Recovered exam index {token} for {duty.get('course_code', '')} from {cand.source_method}.",
                            row_index=duty["source_row_index"],
                        )
                    )
                    duties_by_index.setdefault(token, []).append(duty)
                    stats["recovered_index_candidates"].append(cand.to_dict())
                    break
        elif token != raw_index:
            duty["exam_index"] = token
            duty["index_recovered"] = True
            duty["index_recovery_method"] = SOURCE_INDEX_CELL_RECOVERY
            stats["indexes_recovered_on_rows"] += 1

        if candidate and not (duty.get("raw_row_json") or {}).get("invigilator_1"):
            if candidate.invigilator_1:
                duty.setdefault("raw_row_json", {})["invigilator_1"] = candidate.invigilator_1
                stats["invigilators_recovered_on_rows"] += 1
                staff_match = match_staff_name(candidate.invigilator_1)
                processor_result.assignments.append(
                    {
                        "session_key": duty.get("session_key", ""),
                        "source_row_index": duty["source_row_index"],
                        "role": "INVIGILATOR_1",
                        "staff_name_raw": candidate.invigilator_1,
                        "staff_profile_id": staff_match.profile_id,
                        "match_status": staff_match.status,
                        "recovered": True,
                    }
                )
            if candidate.invigilator_2:
                duty.setdefault("raw_row_json", {})["invigilator_2"] = candidate.invigilator_2
                staff_match = match_staff_name(candidate.invigilator_2)
                processor_result.assignments.append(
                    {
                        "session_key": duty.get("session_key", ""),
                        "source_row_index": duty["source_row_index"],
                        "role": "INVIGILATOR_2",
                        "staff_name_raw": candidate.invigilator_2,
                        "staff_profile_id": staff_match.profile_id,
                        "match_status": staff_match.status,
                        "recovered": True,
                    }
                )

    # Add recovered duties for chart codes still missing.
    linked_after = set(duties_by_index.keys())
    for code, staff_name, date_label, session_label in chart_cells:
        if code in linked_after:
            continue
        candidate = index_map.get(code)
        if candidate and _candidate_matches_chart_context(candidate, date_label=date_label, session_label=session_label):
            pass
        elif candidate is None:
            # Search all candidates with matching index
            candidate = index_map.by_index.get(code)

        if not candidate:
            continue

        parsed_date = parse_date_string(candidate.exam_date) if candidate.exam_date else None
        parsed_time = parse_time_string(candidate.time) if candidate.time else None
        session_key = session_sort_key(parsed_date, parsed_time)
        if session_key and session_key not in {s["key"] for s in processor_result.sessions}:
            processor_result.sessions.append(
                {
                    "key": session_key,
                    "exam_day": candidate.exam_day,
                    "exam_date": parsed_date,
                    "start_time": parsed_time,
                    "end_time": None,
                    "sort_key": session_key,
                }
            )

        recovered_duty = {
            "session_key": session_key,
            "source_row_index": next_row_index,
            "course_code": candidate.course_code,
            "course_title": candidate.course_title,
            "section": "",
            "student_count": None,
            "teacher_name_raw": "",
            "teacher_profile_id": None,
            "room_number": candidate.room_number,
            "exam_index": code,
            "is_section_continuation": False,
            "row_kind": "PRIMARY_EXAM_DUTY",
            "recovered_from_index_map": True,
            "index_recovery_method": candidate.source_method,
            "index_recovery_confidence": candidate.confidence,
            "source_page": candidate.source_page,
            "unit_section": candidate.unit_section,
            "raw_row_json": {
                "invigilator_1": candidate.invigilator_1 or staff_name,
                "invigilator_2": candidate.invigilator_2,
                "recovery_source": SOURCE_CHART_BACKFILL,
            },
        }
        processor_result.duties.append(recovered_duty)
        duties_by_index.setdefault(code, []).append(recovered_duty)
        linked_after.add(code)
        next_row_index += 1
        stats["recovered_duties_added"] += 1
        stats["recovered_index_candidates"].append(candidate.to_dict())
        new_issues.append(
            _info(
                "DUTY_RECOVERED_FROM_INDEX",
                (
                    f"Recovered duty for exam index {code} ({candidate.course_code or 'unknown course'}) "
                    f"via {candidate.source_method}."
                ),
            )
        )

        staff_match = match_staff_name(candidate.invigilator_1 or staff_name)
        if candidate.invigilator_1 or staff_name:
            processor_result.assignments.append(
                {
                    "session_key": "",
                    "source_row_index": recovered_duty["source_row_index"],
                    "role": "INVIGILATOR_1",
                    "staff_name_raw": candidate.invigilator_1 or staff_name,
                    "staff_profile_id": staff_match.profile_id,
                    "match_status": staff_match.status,
                    "recovered": True,
                }
            )

    stats["chart_codes_linked_after"] = sum(1 for code, _, _, _ in chart_cells if duties_by_index.get(code))

    # Reclassify duties still missing index after recovery.
    for duty in processor_result.duties:
        if duty.get("row_kind") == "COURSE_COMPONENT":
            continue
        if extract_index_token(duty.get("exam_index", "")):
            continue
        if duty.get("row_kind") == "SECTION_CONTINUATION":
            duty["missing_index_class"] = "SECTION_CONTINUATION"
        elif not duty.get("course_code"):
            duty["missing_index_class"] = "NOISE"
        else:
            duty["missing_index_class"] = "TRUE_MISSING_INDEX"

    for duty in processor_result.duties:
        row_kind = duty.get("row_kind", "PRIMARY_EXAM_DUTY")
        if row_kind == "COURSE_COMPONENT":
            continue
        if not extract_index_token(duty.get("exam_index", "")) and row_kind == "PRIMARY_EXAM_DUTY":
            stats["missing_exam_index_after"] += 1
        inv1 = (duty.get("raw_row_json") or {}).get("invigilator_1", "")
        inv2 = (duty.get("raw_row_json") or {}).get("invigilator_2", "")
        if not inv1 and not inv2 and row_kind == "PRIMARY_EXAM_DUTY":
            stats["missing_invigilator_after"] += 1

    processor_result.issues.extend(new_issues)
    processor_result.issues = refine_issues_after_index_recovery(processor_result)
    return stats


def refine_issues_after_index_recovery(processor_result: RowProcessorResult) -> list[ParseIssue]:
    """Drop or downgrade blocking issues resolved by index-first recovery."""
    recovered_rows = {
        d["source_row_index"]
        for d in processor_result.duties
        if d.get("index_recovered") or d.get("recovered_from_index_map")
    }
    duties_by_row = {d["source_row_index"]: d for d in processor_result.duties}
    refined: list[ParseIssue] = []
    for issue in processor_result.issues:
        row_index = issue.row_index
        duty = duties_by_row.get(row_index) if row_index is not None else None
        if issue.issue_code == "MISSING_EXAM_INDEX" and duty and extract_index_token(duty.get("exam_index", "")):
            refined.append(
                _info(
                    "MISSING_EXAM_INDEX_RECOVERED",
                    f"Exam index {duty.get('exam_index')} recovered after index-first scan.",
                    row_index=row_index,
                )
            )
            continue
        if issue.issue_code == "MISSING_INVIGILATOR" and duty:
            raw = duty.get("raw_row_json") or {}
            if raw.get("invigilator_1") or raw.get("invigilator_2"):
                continue
            if row_index in recovered_rows:
                continue
        refined.append(issue)
    return refined
