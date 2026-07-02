"""Exam forms export workflow services (ClassAbsentList upload → attendance → DOCX zip)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.utils import timezone

from apps.artifacts.models import Artifact
from apps.final_results.absent_percentage_pdf import parse_class_absent_percentage_pdf

from .exam_forms_docx import generate_exam_forms_zip_bytes
from .models import ExamModerationExamFormsExport, ExamModerationRequest


def user_may_manage_exam_forms_export(user, req: ExamModerationRequest) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if req.status != "MODERATION_APPROVED":
        return False
    if user.is_superuser:
        return True
    return user.id in {req.owner_id, req.program_coordinator_id}


def get_or_create_exam_forms_export(req: ExamModerationRequest, *, user: User) -> ExamModerationExamFormsExport:
    export, created = ExamModerationExamFormsExport.objects.get_or_create(
        moderation_request=req,
        defaults={"created_by": user, "status": ExamModerationExamFormsExport.STATUS_UPLOAD_REQUIRED},
    )
    if created:
        export.manual_fields_json = default_manual_fields(req, export)
        export.save(update_fields=["manual_fields_json", "updated_at"])
    return export


def _staff_display_name(user) -> str:
    if not user:
        return ""
    profile = getattr(user, "staff_profile", None)
    if profile and getattr(profile, "name", None):
        return (profile.name or "").strip()
    return (user.get_full_name() or user.username or "").strip()


def default_manual_fields(
    req: ExamModerationRequest,
    export: ExamModerationExamFormsExport | None = None,
) -> dict[str, str]:
    summary = dict((export.parsed_summary_json if export else None) or {})
    level = (req.level or "").strip()
    spec = (req.specialization or "").strip()
    level_spec = " / ".join(x for x in [level, spec] if x)
    exam_type = "Final Exam" if req.template_used_for == "FINAL" else "Mid Semester Exam"
    section = (summary.get("default_section") or "").strip()
    if not section:
        section = (req.section_numbers_text or "").strip()
        if section and "," in section:
            section = section.split(",")[0].strip()
    dept = ""
    if req.source_course_id:
        dept = (getattr(req.source_course, "department", None) or "").strip()
    return {
        "department": dept or "Department of Engineering",
        "unit": (req.unit or "").strip(),
        "exam_type": exam_type,
        "semester": (req.semester or "").strip(),
        "academic_year": (req.academic_year or "").strip(),
        "level_specialization": level_spec,
        "course_code": (req.course_code or summary.get("course_code") or "").strip(),
        "course_name": (req.course_title or summary.get("course_title") or "").strip(),
        "section_number": section,
        "lecturer_name": _staff_display_name(req.owner) or (summary.get("lecturer_name") or "").strip(),
        "lecturer_mobile": "",
        "exam_hall": "",
        "exam_date": "",
        "exam_time": "",
        "exam_duration": "",
        "invigilator_1_name": "",
        "invigilator_2_name": "",
        "exam_coordinator_1_name": "",
        "exam_coordinator_1_phone": "",
        "exam_coordinator_2_name": "",
        "exam_coordinator_2_phone": "",
        "college_emergency_phone": "",
        "clinic_phone": "",
    }


def parse_classabsentlist_upload(
    export: ExamModerationExamFormsExport,
    *,
    pdf_file,
    uploaded_by: User,
) -> tuple[list[dict], dict]:
    pdf_bytes = pdf_file.read()
    if hasattr(pdf_file, "seek"):
        pdf_file.seek(0)

    artifact = Artifact.objects.create(
        artifact_type="EXAM_MODERATION_CLASSABSENTLIST_PDF",
        workflow=export.moderation_request.workflow,
        uploaded_by=uploaded_by,
        file=pdf_file,
        original_name=getattr(pdf_file, "name", "") or "classabsentlist.pdf",
        metadata={"exam_moderation_request_id": export.moderation_request_id},
    )
    parsed = parse_class_absent_percentage_pdf(pdf_bytes)
    summary = dict(parsed.get("summary") or {})
    rows = list(parsed.get("rows") or [])
    students = [
        {
            "student_number": (r.get("student_number") or "").strip(),
            "student_name": (r.get("student_name") or "").strip(),
            "section_number": (r.get("section_number") or summary.get("default_section") or "").strip(),
            "attending": True,
        }
        for r in rows
        if (r.get("student_number") or "").strip()
    ]
    if not students:
        raise ValueError("No student rows were found in the Class Absent List PDF.")

    export.classabsentlist_artifact = artifact
    export.parsed_summary_json = summary
    export.students_json = students
    export.status = ExamModerationExamFormsExport.STATUS_ROSTER_PARSED
    export.attendance_confirmed_at = None
    manual = default_manual_fields(export.moderation_request, export)
    if summary.get("course_code"):
        manual["course_code"] = summary["course_code"]
    if summary.get("course_title"):
        manual["course_name"] = summary["course_title"]
    if summary.get("lecturer_name") and not manual.get("lecturer_name"):
        manual["lecturer_name"] = summary["lecturer_name"]
    if students and students[0].get("section_number"):
        manual["section_number"] = students[0]["section_number"]
    export.manual_fields_json = manual
    export.save(
        update_fields=[
            "classabsentlist_artifact",
            "parsed_summary_json",
            "students_json",
            "status",
            "attendance_confirmed_at",
            "manual_fields_json",
            "updated_at",
        ]
    )
    return students, summary


def confirm_exam_forms_attendance(export: ExamModerationExamFormsExport) -> None:
    students = list(export.students_json or [])
    if not students:
        raise ValueError("Upload the Class Absent List PDF first.")
    updated = [{**row, "attending": True} for row in students]

    manual = dict(export.manual_fields_json or {})
    manual["absent_student_count"] = "0"
    export.students_json = updated
    export.manual_fields_json = manual
    export.status = ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED
    export.attendance_confirmed_at = timezone.now()
    export.save(
        update_fields=[
            "students_json",
            "manual_fields_json",
            "status",
            "attendance_confirmed_at",
            "updated_at",
        ]
    )


def save_exam_forms_manual_fields(export: ExamModerationExamFormsExport, fields: dict[str, str]) -> None:
    manual = dict(export.manual_fields_json or {})
    manual.update({k: (v or "").strip() for k, v in fields.items()})
    export.manual_fields_json = manual
    export.save(update_fields=["manual_fields_json", "updated_at"])


def generate_exam_forms_zip(export: ExamModerationExamFormsExport) -> bytes:
    if export.status != ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED:
        raise ValueError("Confirm the student list before downloading exam forms.")
    return generate_exam_forms_zip_bytes(export.moderation_request, export)
