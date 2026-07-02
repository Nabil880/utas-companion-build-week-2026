"""Recover and classify chart duties in special pre-semester session columns."""

from __future__ import annotations

from apps.exams_invigilation.models import PdfExtractionIssue
from apps.exams_invigilation.parser import ParseIssue, RowProcessorResult
from apps.exams_invigilation.parser.duty_code_classifier import CLASS_REGULAR_EXAM_INDEX
from apps.exams_invigilation.parser.exam_index_scanner import ExamIndexMap
from apps.exams_invigilation.parser.special_session import (
    LINK_STATUS_LINKED,
    LINK_STATUS_SPECIAL_CHART_ONLY,
    classify_special_session_link,
    is_eseries_code,
)
from apps.exams_invigilation.parser.staff_duty_chart_parser import StaffDutyChartParseResult
from apps.exams_invigilation.services.staff_matching import match_staff_name


def _info(code: str, message: str, *, row_index=None) -> ParseIssue:
    return ParseIssue(
        severity=PdfExtractionIssue.SEVERITY_INFO,
        issue_code=code,
        message=message,
        row_index=row_index,
    )


def _build_duties_by_index(processor_result: RowProcessorResult) -> dict[str, list[dict]]:
    from apps.exams_invigilation.parser.duty_code_classifier import normalize_duty_code

    duties_by_index: dict[str, list[dict]] = {}
    for duty in processor_result.duties:
        code = normalize_duty_code(duty.get("exam_index", ""))
        if code:
            duties_by_index.setdefault(code, []).append(duty)
    return duties_by_index


def recover_special_chart_sessions(
    processor_result: RowProcessorResult,
    chart_result: StaffDutyChartParseResult | None,
    index_map: ExamIndexMap | None,
) -> dict:
    """
    Investigate special-session chart cells (e.g. 17 and May / E-series).
    Creates reviewable chart-only duties when no detailed schedule row exists.
    """
    summary = {
        "special_session_codes_parsed": 0,
        "special_session_duties_added": 0,
        "eseries_status": {},
        "special_sessions": [],
    }
    if not chart_result or not chart_result.chart_found:
        return summary

    duties_by_index = _build_duties_by_index(processor_result)
    next_row_index = max((d["source_row_index"] for d in processor_result.duties), default=-1) + 1
    seen_codes: dict[str, dict] = {}

    for chart_row in chart_result.rows:
        for cell in chart_row.cells:
            if not cell.is_special_session:
                continue
            if cell.code_classification != CLASS_REGULAR_EXAM_INDEX:
                continue
            code = cell.duty_code_normalized
            summary["special_session_codes_parsed"] += 1
            has_detailed = bool(duties_by_index.get(code))
            link_status, reason = classify_special_session_link(
                duty_code=code,
                has_detailed_duty=has_detailed,
                is_special_column=True,
            )

            # Search index map for any schedule evidence.
            index_candidate = index_map.get(code) if index_map else None
            if index_candidate and not has_detailed:
                link_status = LINK_STATUS_LINKED
                reason = f"Index map entry found via {index_candidate.source_method} but no detailed duty row yet."

            entry = {
                "duty_code": code,
                "staff_name_raw": chart_row.staff_name_raw,
                "raw_date_label": cell.raw_date_label or cell.date_label,
                "raw_session_label": cell.raw_session_label or cell.session_label,
                "normalized_session_label": cell.normalized_session_label,
                "special_session_key": cell.special_session_key,
                "source_page": chart_row.source_page,
                "confidence": cell.special_session_confidence,
                "link_status": link_status,
                "reason": reason,
                "linked_to_detailed_duty": has_detailed,
            }
            summary["special_sessions"].append(entry)

            if is_eseries_code(code):
                existing = seen_codes.get(code)
                if existing:
                    existing.setdefault("staff_names", []).append(chart_row.staff_name_raw)
                else:
                    seen_codes[code] = {**entry, "staff_names": [chart_row.staff_name_raw]}

            if has_detailed or link_status == LINK_STATUS_LINKED:
                processor_result.issues.append(
                    _info(
                        "SPECIAL_SESSION_LINKED",
                        f"Special-session chart code {code} for {chart_row.staff_name_raw!r} linked to detailed duty.",
                    )
                )
                continue

            if link_status != LINK_STATUS_SPECIAL_CHART_ONLY:
                continue

            # Chart-only special session duty for Head review — does not block regular publish.
            staff_match = match_staff_name(chart_row.staff_name_raw)
            duty = {
                "session_key": cell.special_session_key or "",
                "source_row_index": next_row_index,
                "course_code": "",
                "course_title": "",
                "section": "",
                "student_count": None,
                "teacher_name_raw": "",
                "teacher_profile_id": None,
                "room_number": "",
                "exam_index": code,
                "is_section_continuation": False,
                "row_kind": "SPECIAL_SESSION_CHART_ONLY",
                "special_session_key": cell.special_session_key,
                "special_session_label": cell.normalized_session_label,
                "raw_row_json": {
                    "chart_staff_name": chart_row.staff_name_raw,
                    "raw_date_label": cell.raw_date_label or cell.date_label,
                    "raw_session_label": cell.raw_session_label or cell.session_label,
                    "source_page": chart_row.source_page,
                    "link_status": link_status,
                    "confidence": cell.special_session_confidence,
                },
            }
            processor_result.duties.append(duty)
            processor_result.assignments.append(
                {
                    "session_key": cell.special_session_key or "",
                    "source_row_index": next_row_index,
                    "role": "INVIGILATOR_1",
                    "staff_name_raw": chart_row.staff_name_raw,
                    "staff_profile_id": staff_match.profile_id,
                    "match_status": staff_match.status,
                    "special_session": True,
                }
            )
            next_row_index += 1
            summary["special_session_duties_added"] += 1
            processor_result.issues.append(
                _info(
                    "SPECIAL_SESSION_CHART_ONLY",
                    (
                        f"Chart-only special session {code} ({chart_row.staff_name_raw!r}) "
                        f"under {cell.normalized_session_label}; flagged for review, not a publish blocker."
                    ),
                )
            )

    for code in sorted(seen_codes):
        item = seen_codes[code]
        summary["eseries_status"][code] = {
            "staff_names": item.get("staff_names", []),
            "raw_date_label": item.get("raw_date_label", ""),
            "raw_session_label": item.get("raw_session_label", ""),
            "link_status": item.get("link_status", ""),
            "reason": item.get("reason", ""),
            "linked_to_detailed_duty": item.get("linked_to_detailed_duty", False),
        }

    return summary
