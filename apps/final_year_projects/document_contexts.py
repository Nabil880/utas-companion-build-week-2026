"""
FYP workspace DOCX placeholder context builders (C6J1+).
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from .models import (
    FYPFinalPresentationAssignmentStatus,
    FYPInterimPresentationAssignmentStatus,
    FYPProjectFinalPresentationAssessmentStatus,
    FYPProjectInterimPresentationAssessmentStatus,
    FYPProjectReportReviewStatus,
    FYPProjectSupervisorAssessmentStatus,
)

MAX_SUPERVISOR_MARK_LIST_STUDENTS = 3
MAX_INTERIM_PRESENTATION_MARKS_STUDENTS = 3
MAX_FINAL_PRESENTATION_POSTER_MARKS_STUDENTS = 3
MAX_REPORT_REVIEW_COMMITTEE_MARKS_STUDENTS = 3
MAX_PROJECT_GROUP_LOGBOOK_STUDENTS = 4
REPORT_REVIEW_CHAPTER_SECTION_LABEL = "Chapter Section"
EXPORT_MODE_FINALIZED = "finalized"
EXPORT_MODE_WORKING_COPY = "working_copy"


def _display_name(user) -> str:
    if not user:
        return ""
    profile = getattr(user, "staff_profile", None)
    if profile and profile.name:
        return profile.name
    return user.get_full_name() or user.username or ""


def _workspace_department(workspace) -> str:
    template = workspace.template
    profile = getattr(template.created_by, "staff_profile", None)
    if profile and profile.department:
        return profile.department
    return workspace.unit or template.unit or ""


def format_decimal_mark(value) -> str:
    """Format assessment marks without ugly trailing zeros (8 not 8.00; 7.5 preserved)."""
    if value is None:
        return ""
    dec = Decimal(value)
    text = format(dec, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def build_workspace_header_context(workspace, *, assessment=None) -> dict:
    template = workspace.template
    unit_cycle = workspace.unit_cycle
    assessment_date = ""
    if assessment is not None and assessment.status == FYPProjectSupervisorAssessmentStatus.FINALIZED:
        if assessment.finalized_at:
            assessment_date = assessment.finalized_at.date().isoformat()
    group_no = (workspace.reference_code or "").strip() or f"FYP-WS-{workspace.pk}"
    supervisor_name = (workspace.supervisor_name or "").strip()
    if not supervisor_name and workspace.supervisor_id:
        supervisor_name = _display_name(workspace.supervisor)
    project_title = (workspace.approved_title or workspace.title or "").strip()
    return {
        "department": _workspace_department(workspace),
        "unit_name": workspace.unit or template.unit or "",
        "specialization_name": workspace.specialization or template.specialization or "",
        "course_code": "",
        "course_name": workspace.get_level_display() if workspace.level else "",
        "semester": template.semester or getattr(unit_cycle, "semester", "") or "",
        "academic_year": template.academic_year or getattr(unit_cycle, "academic_year", "") or "",
        "group_no": group_no,
        "supervisor_name": supervisor_name,
        "project_title": project_title,
        "assessment_date": assessment_date,
    }


def _blank_student_placeholders(index: int) -> dict:
    prefix = f"student_{index}_"
    keys = [
        "id",
        "name",
        "task_1_mark",
        "task_2_mark",
        "task_3_mark",
        "task_4_mark",
        "final_report_mark",
        "supervisor_total",
    ]
    return {f"{prefix}{key}": "" for key in keys}


def _student_row_context(index: int, mark_row) -> dict:
    prefix = f"student_{index}_"
    return {
        f"{prefix}id": mark_row.student_id_snapshot or "",
        f"{prefix}name": mark_row.student_name_snapshot or "",
        f"{prefix}task_1_mark": format_decimal_mark(mark_row.task_1_mark),
        f"{prefix}task_2_mark": format_decimal_mark(mark_row.task_2_mark),
        f"{prefix}task_3_mark": format_decimal_mark(mark_row.task_3_mark),
        f"{prefix}task_4_mark": format_decimal_mark(mark_row.task_4_mark),
        f"{prefix}final_report_mark": format_decimal_mark(mark_row.final_report_mark),
        f"{prefix}supervisor_total": format_decimal_mark(mark_row.total_mark),
    }


def _supervisor_signature(assessment, workspace) -> str:
    supervisor_name = (workspace.supervisor_name or "").strip()
    if supervisor_name:
        return supervisor_name
    if workspace.supervisor_id:
        return _display_name(workspace.supervisor)
    if assessment.finalized_by_id:
        return _display_name(assessment.finalized_by)
    return ""


def build_supervisor_mark_list_context(workspace, *, mode: str = EXPORT_MODE_FINALIZED) -> dict:
    assessment = getattr(workspace, "supervisor_assessment", None)
    if assessment is None:
        raise ValueError("Supervisor assessment is not available for this workspace.")
    if mode == EXPORT_MODE_FINALIZED:
        if assessment.status != FYPProjectSupervisorAssessmentStatus.FINALIZED:
            raise ValueError(
                "Supervisor Mark List is available only after supervisor assessment is finalized."
            )
    elif mode != EXPORT_MODE_WORKING_COPY:
        raise ValueError("Invalid export mode.")
    mark_rows = list(
        assessment.student_marks.order_by("student_name_snapshot", "pk")
    )
    if len(mark_rows) > MAX_SUPERVISOR_MARK_LIST_STUDENTS:
        raise ValueError(
            f"The Supervisor Mark List template supports up to {MAX_SUPERVISOR_MARK_LIST_STUDENTS} "
            "students per group."
        )
    context = build_workspace_header_context(workspace, assessment=assessment)
    for index in range(1, MAX_SUPERVISOR_MARK_LIST_STUDENTS + 1):
        context.update(_blank_student_placeholders(index))
    for index, mark_row in enumerate(mark_rows[:MAX_SUPERVISOR_MARK_LIST_STUDENTS], start=1):
        context.update(_student_row_context(index, mark_row))
    context["supervisor_comments"] = assessment.comments or ""
    context["supervisor_signature"] = _supervisor_signature(assessment, workspace)
    context["signature_date"] = (
        assessment.finalized_at.date().isoformat() if assessment.finalized_at else ""
    )
    return context


def _finalized_interim_export_source(workspace):
    assessment = getattr(workspace, "interim_presentation_assessment", None)
    if assessment is None or assessment.status != FYPProjectInterimPresentationAssessmentStatus.FINALIZED:
        raise ValueError(
            "Interim Presentation Marks are available only after interim marks are finalized."
        )
    assignment = assessment.source_assignment
    if assignment is None:
        assignment = (
            workspace.interim_presentation_assignments.filter(
                status=FYPInterimPresentationAssignmentStatus.FINALIZED
            )
            .order_by("-finalized_at", "-pk")
            .first()
        )
    if assignment is None:
        raise ValueError("Finalized interim presentation assignment is not available.")
    return assessment, assignment


def _interim_assessment_date(assignment, assessment) -> str:
    if assignment and assignment.scheduled_date:
        return assignment.scheduled_date.isoformat()
    if assessment.finalized_at:
        return assessment.finalized_at.date().isoformat()
    return ""


def _blank_interim_student_placeholders(index: int) -> dict:
    prefix = f"student_{index}_"
    keys = [
        "id",
        "name",
        "technical_skills_mark",
        "questions_answers_mark",
        "communication_skills_mark",
        "time_management_mark",
        "progress_mark",
        "interim_total",
    ]
    return {f"{prefix}{key}": "" for key in keys}


def _interim_student_row_context(index: int, mark_row) -> dict:
    prefix = f"student_{index}_"
    return {
        f"{prefix}id": mark_row.student_id_snapshot or "",
        f"{prefix}name": mark_row.student_name_snapshot or "",
        f"{prefix}technical_skills_mark": format_decimal_mark(mark_row.technical_skills_mark),
        f"{prefix}questions_answers_mark": format_decimal_mark(mark_row.questions_answers_mark),
        f"{prefix}communication_skills_mark": format_decimal_mark(
            mark_row.communication_skills_mark
        ),
        f"{prefix}time_management_mark": format_decimal_mark(mark_row.time_management_mark),
        f"{prefix}progress_mark": format_decimal_mark(mark_row.progress_mark),
        f"{prefix}interim_total": format_decimal_mark(mark_row.total_mark),
    }


def _interim_panel_signature_context(assignment) -> dict:
    from . import interim_presentation_services as ip_services

    rows = ip_services.submission_signature_rows(assignment)
    context = {
        "panel_1_name": "",
        "panel_1_signature": "",
        "panel_2_name": "",
        "panel_2_signature": "",
    }
    for index, row in enumerate(rows[:2], start=1):
        signature = (row.get("name") or "").strip()
        context[f"panel_{index}_name"] = signature
        context[f"panel_{index}_signature"] = signature
    return context


def _interim_working_copy_source(workspace):
    from . import interim_presentation_services as ip_services

    assignment = (
        workspace.interim_presentation_assignments.order_by("-pk").first()
    )
    if assignment is None:
        raise ValueError("Interim presentation assignment is not available.")
    averaged = ip_services.calculate_final_interim_averages(assignment)
    if not averaged:
        raise ValueError("No interim presentation mark data is available yet.")
    mark_rows = [SimpleNamespace(**row) for row in averaged]
    return assignment, mark_rows, ip_services.merge_interim_panel_comments(assignment)


def build_interim_presentation_marks_context(
    workspace, *, mode: str = EXPORT_MODE_FINALIZED
) -> dict:
    if mode == EXPORT_MODE_FINALIZED:
        assessment, assignment = _finalized_interim_export_source(workspace)
        mark_rows = list(assessment.student_marks.order_by("student_name_snapshot", "pk"))
        panel_comments = (assessment.panel_comments or "").strip()
        assessment_date = _interim_assessment_date(assignment, assessment)
    elif mode == EXPORT_MODE_WORKING_COPY:
        assignment, mark_rows, panel_comments = _interim_working_copy_source(workspace)
        assessment = getattr(workspace, "interim_presentation_assessment", None)
        assessment_date = _interim_assessment_date(assignment, assessment)
    else:
        raise ValueError("Invalid export mode.")
    if len(mark_rows) > MAX_INTERIM_PRESENTATION_MARKS_STUDENTS:
        raise ValueError(
            f"The Interim Presentation Marks template supports up to "
            f"{MAX_INTERIM_PRESENTATION_MARKS_STUDENTS} students per group."
        )
    context = build_workspace_header_context(workspace)
    context["assessment_date"] = assessment_date
    for index in range(1, MAX_INTERIM_PRESENTATION_MARKS_STUDENTS + 1):
        context.update(_blank_interim_student_placeholders(index))
    for index, mark_row in enumerate(
        mark_rows[:MAX_INTERIM_PRESENTATION_MARKS_STUDENTS], start=1
    ):
        context.update(_interim_student_row_context(index, mark_row))
    context["panel_comments"] = panel_comments
    context.update(_interim_panel_signature_context(assignment))
    return context


def _final_presentation_working_copy_source(workspace):
    from . import final_presentation_services as fp_services

    assignment = workspace.final_presentation_assignments.order_by("-pk").first()
    if assignment is None:
        raise ValueError("Final presentation assignment is not available.")
    averaged = fp_services.calculate_final_presentation_averages(assignment)
    if not averaged:
        raise ValueError("No final presentation mark data is available yet.")
    mark_rows = [SimpleNamespace(**row) for row in averaged]
    return assignment, mark_rows, fp_services.merge_final_presentation_panel_comments(assignment)


def _finalized_final_presentation_export_source(workspace):
    assessment = getattr(workspace, "final_presentation_assessment", None)
    if (
        assessment is None
        or assessment.status != FYPProjectFinalPresentationAssessmentStatus.FINALIZED
    ):
        raise ValueError(
            "Final Presentation / Poster Marks are available only after final "
            "presentation marks are finalized."
        )
    assignment = assessment.source_assignment
    if assignment is None:
        assignment = (
            workspace.final_presentation_assignments.filter(
                status=FYPFinalPresentationAssignmentStatus.FINALIZED
            )
            .order_by("-finalized_at", "-pk")
            .first()
        )
    if assignment is None:
        raise ValueError("Finalized final presentation assignment is not available.")
    return assessment, assignment


def _final_presentation_assessment_date(assignment, assessment) -> str:
    if assignment and assignment.scheduled_date:
        return assignment.scheduled_date.isoformat()
    if assessment.finalized_at:
        return assessment.finalized_at.date().isoformat()
    return ""


def _blank_final_presentation_student_placeholders(index: int) -> dict:
    prefix = f"student_{index}_"
    keys = [
        "id",
        "name",
        "technical_skills_mark",
        "questions_answers_mark",
        "communication_skills_mark",
        "time_management_mark",
        "objective_achievement_mark",
        "poster_mark",
        "final_presentation_total",
    ]
    return {f"{prefix}{key}": "" for key in keys}


def _final_presentation_student_row_context(index: int, mark_row) -> dict:
    prefix = f"student_{index}_"
    return {
        f"{prefix}id": mark_row.student_id_snapshot or "",
        f"{prefix}name": mark_row.student_name_snapshot or "",
        f"{prefix}technical_skills_mark": format_decimal_mark(mark_row.technical_skills_mark),
        f"{prefix}questions_answers_mark": format_decimal_mark(mark_row.questions_answers_mark),
        f"{prefix}communication_skills_mark": format_decimal_mark(
            mark_row.communication_skills_mark
        ),
        f"{prefix}time_management_mark": format_decimal_mark(mark_row.time_management_mark),
        f"{prefix}objective_achievement_mark": format_decimal_mark(
            mark_row.objective_achievement_mark
        ),
        f"{prefix}poster_mark": format_decimal_mark(mark_row.poster_mark),
        f"{prefix}final_presentation_total": format_decimal_mark(mark_row.total_mark),
    }


def _final_presentation_panel_signature_context(assignment) -> dict:
    from . import final_presentation_services as fp_services

    sig_map = fp_services.get_final_presentation_signature_map(assignment)
    return {
        "panel_1_name": sig_map.get("panel_1_name") or "",
        "panel_1_signature": sig_map.get("panel_1_signature") or "",
        "panel_2_name": sig_map.get("panel_2_name") or "",
        "panel_2_signature": sig_map.get("panel_2_signature") or "",
        "external_panel_name": sig_map.get("external_panel_name") or "",
        "external_panel_signature": sig_map.get("external_panel_signature") or "",
    }


def build_final_presentation_poster_marks_context(
    workspace, *, mode: str = EXPORT_MODE_FINALIZED
) -> dict:
    if mode == EXPORT_MODE_FINALIZED:
        assessment, assignment = _finalized_final_presentation_export_source(workspace)
        mark_rows = list(assessment.student_marks.order_by("student_name_snapshot", "pk"))
        panel_comments = (assessment.merged_panel_comments or "").strip()
        assessment_date = _final_presentation_assessment_date(assignment, assessment)
    elif mode == EXPORT_MODE_WORKING_COPY:
        assignment, mark_rows, panel_comments = _final_presentation_working_copy_source(workspace)
        assessment = getattr(workspace, "final_presentation_assessment", None)
        assessment_date = _final_presentation_assessment_date(assignment, assessment)
    else:
        raise ValueError("Invalid export mode.")
    if len(mark_rows) > MAX_FINAL_PRESENTATION_POSTER_MARKS_STUDENTS:
        raise ValueError(
            f"The Final Presentation / Poster Marks template supports up to "
            f"{MAX_FINAL_PRESENTATION_POSTER_MARKS_STUDENTS} students per group."
        )
    context = build_workspace_header_context(workspace)
    context["assessment_date"] = assessment_date
    for index in range(1, MAX_FINAL_PRESENTATION_POSTER_MARKS_STUDENTS + 1):
        context.update(_blank_final_presentation_student_placeholders(index))
    for index, mark_row in enumerate(
        mark_rows[:MAX_FINAL_PRESENTATION_POSTER_MARKS_STUDENTS], start=1
    ):
        context.update(_final_presentation_student_row_context(index, mark_row))
    context["panel_comments"] = panel_comments
    context.update(_final_presentation_panel_signature_context(assignment))
    return context


def _report_review_has_exportable_marks(report_review) -> bool:
    mark_fields = (
        "chapter_section_mark",
        "spelling_mark",
        "structure_formatting_mark",
        "citations_references_mark",
        "reviewer_1_chapter_section_mark",
        "reviewer_1_spelling_mark",
        "reviewer_1_structure_formatting_mark",
        "reviewer_1_citations_references_mark",
        "ai_suggested_chapter_section_mark",
        "ai_suggested_spelling_mark",
        "ai_suggested_structure_formatting_mark",
        "ai_suggested_citations_references_mark",
    )
    for mark_row in report_review.student_marks.all():
        if any(getattr(mark_row, field) is not None for field in mark_fields):
            return True
    return False


def _effective_report_review_mark_row(mark_row):
    def _pick(*values):
        for value in values:
            if value is not None:
                return value
        return None

    chapter = _pick(
        mark_row.chapter_section_mark,
        mark_row.reviewer_1_chapter_section_mark,
        mark_row.ai_suggested_chapter_section_mark,
    )
    spelling = _pick(
        mark_row.spelling_mark,
        mark_row.reviewer_1_spelling_mark,
        mark_row.ai_suggested_spelling_mark,
    )
    structure = _pick(
        mark_row.structure_formatting_mark,
        mark_row.reviewer_1_structure_formatting_mark,
        mark_row.ai_suggested_structure_formatting_mark,
    )
    citations = _pick(
        mark_row.citations_references_mark,
        mark_row.reviewer_1_citations_references_mark,
        mark_row.ai_suggested_citations_references_mark,
    )
    total = mark_row.total_mark
    if total is None:
        total = _pick(
            mark_row.reviewer_1_total_mark,
            mark_row.ai_suggested_total_mark,
        )
    return SimpleNamespace(
        student_id_snapshot=mark_row.student_id_snapshot,
        student_name_snapshot=mark_row.student_name_snapshot,
        chapter_section_mark=chapter,
        spelling_mark=spelling,
        structure_formatting_mark=structure,
        citations_references_mark=citations,
        total_mark=total,
    )


def build_report_review_committee_marks_context(
    workspace, *, mode: str = EXPORT_MODE_FINALIZED
) -> dict:
    from . import report_review_services as rr_services

    report_review = getattr(workspace, "report_review", None)
    if report_review is None:
        raise ValueError("Report review is not available for this workspace.")
    if mode == EXPORT_MODE_FINALIZED:
        if report_review.status != FYPProjectReportReviewStatus.FINALIZED:
            raise ValueError(
                "Report Review Committee Marks are available only after report review is finalized."
            )
        mark_rows = list(report_review.student_marks.order_by("student_name_snapshot", "pk"))
    elif mode == EXPORT_MODE_WORKING_COPY:
        if not _report_review_has_exportable_marks(report_review):
            raise ValueError("No report review mark data is available yet.")
        mark_rows = [
            _effective_report_review_mark_row(row)
            for row in report_review.student_marks.order_by("student_name_snapshot", "pk")
        ]
    else:
        raise ValueError("Invalid export mode.")
    if len(mark_rows) > MAX_REPORT_REVIEW_COMMITTEE_MARKS_STUDENTS:
        raise ValueError(
            f"The Report Review Committee Marks template supports up to "
            f"{MAX_REPORT_REVIEW_COMMITTEE_MARKS_STUDENTS} students per group."
        )
    context = build_workspace_header_context(workspace)
    context["assessment_date"] = _report_review_assessment_date(report_review)
    context["chapter_1_4_name"] = REPORT_REVIEW_CHAPTER_SECTION_LABEL
    context["chapter_2_5_name"] = ""
    context["chapter_3_6_name"] = ""
    for index in range(1, MAX_REPORT_REVIEW_COMMITTEE_MARKS_STUDENTS + 1):
        context.update(_blank_report_review_student_placeholders(index))
    for index, mark_row in enumerate(
        mark_rows[:MAX_REPORT_REVIEW_COMMITTEE_MARKS_STUDENTS], start=1
    ):
        context.update(_report_review_student_row_context(index, mark_row))
    context["reviewer_1_name"] = _display_name(report_review.reviewer_1)
    context["reviewer_1_signature"] = (report_review.reviewer_1_signature_name or "").strip()
    context["reviewer_2_name"] = _display_name(report_review.reviewer_2)
    context["reviewer_2_signature"] = (report_review.reviewer_2_signature_name or "").strip()
    merged = (report_review.merged_reviewer_comments or "").strip()
    if not merged:
        merged = rr_services.merge_report_reviewer_comments(report_review)
    context["reviewer_comments"] = merged
    return context


def _report_review_assessment_date(report_review) -> str:
    if report_review.reviewer_2_finalized_at:
        return report_review.reviewer_2_finalized_at.date().isoformat()
    if report_review.updated_at:
        return report_review.updated_at.date().isoformat()
    return ""


def _blank_report_review_student_placeholders(index: int) -> dict:
    prefix = f"student_{index}_"
    keys = [
        "id",
        "name",
        "chapter_1_4_mark",
        "chapter_2_5_mark",
        "chapter_3_6_mark",
        "spelling_mark",
        "structure_formatting_mark",
        "citations_references_mark",
        "report_review_total",
    ]
    return {f"{prefix}{key}": "" for key in keys}


def _report_review_student_row_context(index: int, mark_row) -> dict:
    prefix = f"student_{index}_"
    return {
        f"{prefix}id": mark_row.student_id_snapshot or "",
        f"{prefix}name": mark_row.student_name_snapshot or "",
        f"{prefix}chapter_1_4_mark": format_decimal_mark(mark_row.chapter_section_mark),
        f"{prefix}chapter_2_5_mark": "",
        f"{prefix}chapter_3_6_mark": "",
        f"{prefix}spelling_mark": format_decimal_mark(mark_row.spelling_mark),
        f"{prefix}structure_formatting_mark": format_decimal_mark(
            mark_row.structure_formatting_mark
        ),
        f"{prefix}citations_references_mark": format_decimal_mark(
            mark_row.citations_references_mark
        ),
        f"{prefix}report_review_total": format_decimal_mark(mark_row.total_mark),
    }


def _logbook_entry_signature(entry, workspace) -> str:
    if entry.reviewed_by_id:
        return _display_name(entry.reviewed_by)
    supervisor_name = (workspace.supervisor_name or "").strip()
    if supervisor_name:
        return supervisor_name
    if workspace.supervisor_id:
        return _display_name(workspace.supervisor)
    return ""


def _blank_logbook_student_placeholders(index: int) -> dict:
    prefix = f"student_{index}_"
    return {
        f"{prefix}id": "",
        f"{prefix}name": "",
        f"{prefix}attendance_status": "",
    }


def build_project_group_logbook_entry_context(
    logbook_entry, *, mode: str = EXPORT_MODE_FINALIZED
) -> dict:
    from .logbook_services import attendance_status_docx_label, get_logbook_entry_attendance_rows
    from .models import FYPProjectLogbookEntryStatus

    if mode == EXPORT_MODE_FINALIZED:
        if logbook_entry.status != FYPProjectLogbookEntryStatus.REVIEWED:
            raise ValueError(
                "Project Group Logbook is available only after this logbook entry is finalized."
            )
    elif mode != EXPORT_MODE_WORKING_COPY:
        raise ValueError("Invalid export mode.")
    workspace = logbook_entry.workspace
    students = list(workspace.proposal.students.order_by("student_name", "pk"))
    if len(students) > MAX_PROJECT_GROUP_LOGBOOK_STUDENTS:
        raise ValueError(
            f"The Project Group Logbook template supports up to "
            f"{MAX_PROJECT_GROUP_LOGBOOK_STUDENTS} students per group."
        )
    attendance_rows = get_logbook_entry_attendance_rows(logbook_entry)
    attendance_by_student = {
        row.proposal_student_id: row
        for row in attendance_rows
        if row.proposal_student_id
    }
    context = build_workspace_header_context(workspace)
    context["section"] = workspace.unit or workspace.template.unit or ""
    context["meeting_date"] = (
        logbook_entry.entry_date.isoformat() if logbook_entry.entry_date else ""
    )
    context["meeting_no"] = str(logbook_entry.entry_no) if logbook_entry.entry_no else ""
    context["week_no"] = str(logbook_entry.week_no) if logbook_entry.week_no else ""
    context["task_no"] = str(logbook_entry.entry_no) if logbook_entry.entry_no else ""
    context["task_1_description"] = (logbook_entry.work_completed or "").strip()
    context["task_2_description"] = (logbook_entry.next_actions or "").strip()
    context["task_3_description"] = (logbook_entry.issues_or_challenges or "").strip()
    context["task_4_description"] = ""
    context["task_5_description"] = ""
    supervisor_feedback = (logbook_entry.supervisor_feedback or "").strip()
    context["task_1_supervisor_feedback"] = supervisor_feedback
    for index in range(2, 6):
        context[f"task_{index}_supervisor_feedback"] = ""
        context[f"task_{index}_status"] = ""
    context["task_1_status"] = ""
    context["supervisor_signature"] = _logbook_entry_signature(logbook_entry, workspace)
    for index in range(1, MAX_PROJECT_GROUP_LOGBOOK_STUDENTS + 1):
        context.update(_blank_logbook_student_placeholders(index))
    for index, student in enumerate(students[:MAX_PROJECT_GROUP_LOGBOOK_STUDENTS], start=1):
        prefix = f"student_{index}_"
        att_row = attendance_by_student.get(student.pk)
        status = att_row.attendance_status if att_row else ""
        context[f"{prefix}id"] = student.student_id or ""
        context[f"{prefix}name"] = student.student_name or ""
        context[f"{prefix}attendance_status"] = attendance_status_docx_label(status)
    return context
