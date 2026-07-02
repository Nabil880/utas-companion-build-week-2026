from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ParseIssue:
    severity: str
    issue_code: str
    message: str
    row_index: int | None = None
    field_name: str = ""
    raw_value: str = ""


@dataclass
class NormalizedScheduleRow:
    row_index: int
    exam_day: str = ""
    exam_date: str = ""
    time: str = ""
    course_code: str = ""
    course_title: str = ""
    section: str = ""
    student_count: str = ""
    teacher_name: str = ""
    room_number: str = ""
    exam_index: str = ""
    invigilator_1: str = ""
    invigilator_2: str = ""
    is_section_continuation: bool = False
    is_course_component: bool = False
    raw: dict = field(default_factory=dict)


@dataclass
class RowProcessorResult:
    sessions: list[dict]
    duties: list[dict]
    assignments: list[dict]
    issues: list[ParseIssue]
    preview_rows: list[dict]

    @property
    def blocking_issue_count(self) -> int:
        from apps.exams_invigilation.models import PdfExtractionIssue

        return sum(1 for i in self.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING)
