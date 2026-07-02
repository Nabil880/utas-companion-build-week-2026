"""Process normalized schedule rows into session/duty/assignment structures."""

from __future__ import annotations

from apps.exams_invigilation.models import PdfExtractionIssue
from apps.exams_invigilation.services.staff_matching import match_staff_name

from apps.exams_invigilation.parser.scope_classifier import resolve_row_kind
from apps.exams_invigilation.parser.staff_name_fragment_guard import (
    ACTION_QUARANTINE,
    assess_invigilator_raw_name,
)

from . import NormalizedScheduleRow, ParseIssue, RowProcessorResult
from apps.exams_invigilation.parser.table_normalizer import carry_forward_rows, parse_date_string, parse_time_string, session_sort_key


def _blocking(code: str, message: str, *, row_index=None, field_name="", raw_value="") -> ParseIssue:
    return ParseIssue(
        severity=PdfExtractionIssue.SEVERITY_BLOCKING,
        issue_code=code,
        message=message,
        row_index=row_index,
        field_name=field_name,
        raw_value=raw_value,
    )


def _warning(code: str, message: str, *, row_index=None, field_name="", raw_value="") -> ParseIssue:
    return ParseIssue(
        severity=PdfExtractionIssue.SEVERITY_WARNING,
        issue_code=code,
        message=message,
        row_index=row_index,
        field_name=field_name,
        raw_value=raw_value,
    )


def _info(code: str, message: str, *, row_index=None) -> ParseIssue:
    return ParseIssue(
        severity=PdfExtractionIssue.SEVERITY_INFO,
        issue_code=code,
        message=message,
        row_index=row_index,
    )


def _evaluate_row_issues(row: NormalizedScheduleRow) -> tuple[list[ParseIssue], bool]:
    """
    Return row issues and whether a duty record should be created.
    Course-component fragments are skipped; section continuations use softer gates.
    """
    row_kind = resolve_row_kind(
        is_course_component=row.is_course_component,
        is_section_continuation=row.is_section_continuation,
    )
    if row.is_course_component:
        return (
            [
                _info(
                    "COURSE_COMPONENT_SKIPPED",
                    (
                        f"Section/component row for {row.course_code} section {row.section or '—'} "
                        "skipped (no exam index, room, or invigilator)."
                    ),
                    row_index=row.row_index,
                )
            ],
            False,
        )

    row_issues: list[ParseIssue] = []
    is_primary = row_kind == "PRIMARY_EXAM_DUTY"
    is_section = row_kind == "SECTION_CONTINUATION"

    if not row.exam_date:
        row_issues.append(
            _blocking("MISSING_EXAM_DATE", "Missing exam date.", row_index=row.row_index, field_name="exam_date")
        )
    if not row.time:
        row_issues.append(
            _blocking("MISSING_TIME", "Missing exam time.", row_index=row.row_index, field_name="time")
        )
    if not row.course_code:
        row_issues.append(
            _blocking("MISSING_COURSE_CODE", "Missing course code.", row_index=row.row_index, field_name="course_code")
        )

    if not row.exam_index:
        if is_primary:
            row_issues.append(
                _blocking(
                    "MISSING_EXAM_INDEX",
                    "Missing exam index.",
                    row_index=row.row_index,
                    field_name="exam_index",
                )
            )
        else:
            row_issues.append(
                _warning(
                    "MISSING_EXAM_INDEX",
                    "Missing exam index.",
                    row_index=row.row_index,
                    field_name="exam_index",
                )
            )
    if not row.invigilator_1 and not row.invigilator_2:
        if is_primary:
            row_issues.append(
                _blocking(
                    "MISSING_INVIGILATOR",
                    "At least one invigilator is required.",
                    row_index=row.row_index,
                    field_name="invigilator",
                )
            )
        else:
            row_issues.append(
                _warning(
                    "MISSING_INVIGILATOR",
                    "At least one invigilator is required.",
                    row_index=row.row_index,
                    field_name="invigilator",
                )
            )
    if not row.course_title:
        row_issues.append(
            _warning(
                "MISSING_COURSE_TITLE",
                "Course title is missing.",
                row_index=row.row_index,
                field_name="course_title",
            )
        )
    if not row.room_number:
        row_issues.append(
            _warning("MISSING_ROOM", "Room number is missing.", row_index=row.row_index, field_name="room_number")
        )
    if is_section and row.exam_index:
        row_issues.append(
            _info(
                "SECTION_CONTINUATION_PARSED",
                f"Section continuation row parsed for {row.course_code} index {row.exam_index}.",
                row_index=row.row_index,
            )
        )

    return row_issues, True


def process_schedule_rows(
    rows: list[NormalizedScheduleRow],
    *,
    skipped_sections: list[str] | None = None,
) -> RowProcessorResult:
    issues: list[ParseIssue] = []
    if skipped_sections:
        for label in skipped_sections:
            issues.append(
                _info(
                    "UNSUPPORTED_SECTION_SKIPPED",
                    f"Unsupported section skipped (standby/RHS): {label}",
                )
            )
    if not rows:
        issues.append(_blocking("NO_SCHEDULE_ROWS", "No exam schedule rows were extracted from the PDF."))
        return RowProcessorResult(sessions=[], duties=[], assignments=[], issues=issues, preview_rows=[])

    carried = carry_forward_rows(
        [
            {
                "exam_day": row.exam_day,
                "exam_date": row.exam_date,
                "time": row.time,
                "course_code": row.course_code,
                "course_title": row.course_title,
                "section": row.section,
                "student_count": row.student_count,
                "teacher_name": row.teacher_name,
                "room_number": row.room_number,
                "exam_index": row.exam_index,
                "invigilator_1": row.invigilator_1,
                "invigilator_2": row.invigilator_2,
            }
            for row in rows
        ]
    )
    normalized_rows = [
        NormalizedScheduleRow(
            row_index=rows[idx].row_index,
            exam_day=item.get("exam_day", ""),
            exam_date=item.get("exam_date", ""),
            time=item.get("time", ""),
            course_code=item.get("course_code", ""),
            course_title=item.get("course_title", ""),
            section=item.get("section", ""),
            student_count=item.get("student_count", ""),
            teacher_name=item.get("teacher_name", ""),
            room_number=item.get("room_number", ""),
            exam_index=item.get("exam_index", ""),
            invigilator_1=item.get("invigilator_1", ""),
            invigilator_2=item.get("invigilator_2", ""),
            is_section_continuation=rows[idx].is_section_continuation,
            is_course_component=rows[idx].is_course_component,
            raw=rows[idx].raw,
        )
        for idx, item in enumerate(carried)
    ]

    sessions: dict[str, dict] = {}
    duties: list[dict] = []
    assignments: list[dict] = []
    preview_rows: list[dict] = []

    for row in normalized_rows:
        row_issues, create_duty = _evaluate_row_issues(row)
        issues.extend(row_issues)
        if not create_duty:
            continue

        parsed_date = parse_date_string(row.exam_date)
        parsed_time = parse_time_string(row.time)
        session_key = session_sort_key(parsed_date, parsed_time)
        if session_key not in sessions:
            sessions[session_key] = {
                "key": session_key,
                "exam_day": row.exam_day,
                "exam_date": parsed_date,
                "start_time": parsed_time,
                "end_time": None,
                "sort_key": session_key,
            }

        student_count = None
        if row.student_count:
            digits = "".join(ch for ch in row.student_count if ch.isdigit())
            if digits:
                try:
                    student_count = int(digits)
                except ValueError:
                    pass

        row_kind = resolve_row_kind(
            is_course_component=row.is_course_component,
            is_section_continuation=row.is_section_continuation,
        )

        teacher_match = match_staff_name(row.teacher_name) if row.teacher_name else None
        duty = {
            "session_key": session_key,
            "source_row_index": row.row_index,
            "course_code": row.course_code,
            "course_title": row.course_title,
            "section": row.section,
            "student_count": student_count,
            "teacher_name_raw": row.teacher_name,
            "teacher_profile_id": teacher_match.profile_id if teacher_match and teacher_match.profile_id else None,
            "room_number": row.room_number,
            "exam_index": row.exam_index,
            "is_section_continuation": row.is_section_continuation,
            "row_kind": row_kind,
            "raw_row_json": {**row.raw, "invigilator_1": row.invigilator_1, "invigilator_2": row.invigilator_2},
        }
        duties.append(duty)

        for role, name in (
            ("INVIGILATOR_1", row.invigilator_1),
            ("INVIGILATOR_2", row.invigilator_2),
        ):
            if not name:
                continue
            assessment = assess_invigilator_raw_name(name)
            if assessment.action == ACTION_QUARANTINE:
                issues.append(
                    _warning(
                        "PARSER_FRAGMENT_QUARANTINED",
                        (
                            f"Invigilator name {name!r} quarantined as parser fragment "
                            f"({assessment.reason})."
                        ),
                        row_index=row.row_index,
                        field_name=role,
                        raw_value=name,
                    )
                )
                continue
            match_name = assessment.effective_name
            if assessment.reason:
                issues.append(
                    _info(
                        "PARSER_NAME_PREFIX_CLEANED",
                        (
                            f"Invigilator name {name!r} cleaned to {match_name!r} "
                            f"({assessment.reason})."
                        ),
                        row_index=row.row_index,
                    )
                )
            staff_match = match_staff_name(match_name)
            if staff_match.status == "AMBIGUOUS":
                issues.append(
                    _warning(
                        "AMBIGUOUS_STAFF",
                        f"Ambiguous staff match for {match_name!r} (raw {name!r}).",
                        row_index=row.row_index,
                        field_name=role,
                        raw_value=name,
                    )
                )
            elif staff_match.status == "UNMATCHED":
                issues.append(
                    _warning(
                        "UNMATCHED_STAFF",
                        f"No staff profile match for {match_name!r} (raw {name!r}).",
                        row_index=row.row_index,
                        field_name=role,
                        raw_value=name,
                    )
                )
            assignments.append(
                {
                    "session_key": session_key,
                    "source_row_index": row.row_index,
                    "role": role,
                    "staff_name_raw": name,
                    "staff_name_effective": match_name,
                    "staff_profile_id": staff_match.profile_id,
                    "match_status": staff_match.status,
                }
            )

        preview_rows.append(
            {
                "row_index": row.row_index,
                "exam_day": row.exam_day,
                "exam_date": row.exam_date,
                "time": row.time,
                "course_code": row.course_code,
                "course_title": row.course_title,
                "room_number": row.room_number,
                "exam_index": row.exam_index,
                "invigilator_1": row.invigilator_1,
                "invigilator_2": row.invigilator_2,
                "is_section_continuation": row.is_section_continuation,
                "row_kind": row_kind,
                "issue_count": len(
                    [i for i in row_issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING]
                ),
            }
        )

    return RowProcessorResult(
        sessions=list(sessions.values()),
        duties=duties,
        assignments=assignments,
        issues=issues,
        preview_rows=preview_rows,
    )
