"""Generate exam envelope, attendance, and door list DOCX files from approved templates."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.utils.formats import date_format

from apps.cdp_builder.docx_template_engine import fill_docx_template, get_template_path

from .footer_context import build_exam_moderation_footer_context
from .exam_forms_contact_context import build_exam_forms_contact_phone_context
from .models import ExamModerationExamFormsExport, ExamModerationRequest

ROW_CAPACITY = 30

TEMPLATE_FILES = {
    "exam_envelope_cover": "01_exam_envelope_cover_template.docx",
    "exam_attendance_signature_list": "02_exam_student_attendance_signature_list_template.docx",
    "exam_door_list": "03_exam_door_list_template.docx",
}


def exam_forms_template_dir() -> Path:
    return get_template_path(settings.EXAM_MODERATION_EXAM_FORMS_TEMPLATE_DIR, settings.BASE_DIR)


def templates_available() -> bool:
    base = exam_forms_template_dir()
    return all((base / name).exists() for name in TEMPLATE_FILES.values())


def _exam_day_from_date(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw, fmt).strftime("%A")
        except ValueError:
            continue
    try:
        return date_format(datetime.fromisoformat(raw).date(), format="l")
    except ValueError:
        return ""


def _student_row_placeholders(students: list[dict], *, start_index: int = 0) -> dict[str, str]:
    text: dict[str, str] = {}
    for i in range(1, ROW_CAPACITY + 1):
        idx = start_index + i - 1
        text[f"student_{i:02d}_no"] = ""
        text[f"student_{i:02d}_name"] = ""
        if idx < len(students):
            text[f"student_{i:02d}_no"] = (students[idx].get("student_number") or "").strip()
            text[f"student_{i:02d}_name"] = (students[idx].get("student_name") or "").strip()
    return text


def build_exam_forms_text_context(
    req: ExamModerationRequest,
    export: ExamModerationExamFormsExport,
    *,
    students_batch: list[dict] | None = None,
    batch_start_index: int = 0,
) -> dict[str, str]:
    manual = dict(export.manual_fields_json or {})
    summary = dict(export.parsed_summary_json or {})
    attending = students_batch if students_batch is not None else [
        s for s in (export.students_json or []) if s.get("attending", True)
    ]
    exam_date = (manual.get("exam_date") or "").strip()
    text = {
        "department": (manual.get("department") or "").strip(),
        "unit": (manual.get("unit") or req.unit or "").strip(),
        "exam_type": (manual.get("exam_type") or "").strip(),
        "semester": (manual.get("semester") or req.semester or "").strip(),
        "academic_year": (manual.get("academic_year") or req.academic_year or "").strip(),
        "level_specialization": (manual.get("level_specialization") or "").strip(),
        "course_code": (manual.get("course_code") or req.course_code or summary.get("course_code") or "").strip(),
        "course_name": (manual.get("course_name") or req.course_title or summary.get("course_title") or "").strip(),
        "exam_hall": (manual.get("exam_hall") or "").strip(),
        "exam_date": exam_date,
        "exam_day": (manual.get("exam_day") or _exam_day_from_date(exam_date)).strip(),
        "exam_time": (manual.get("exam_time") or "").strip(),
        "exam_duration": (manual.get("exam_duration") or "").strip(),
        "section_number": (manual.get("section_number") or "").strip(),
        "total_students": str(len(attending)),
        "lecturer_name": (manual.get("lecturer_name") or "").strip(),
        "lecturer_mobile": (manual.get("lecturer_mobile") or "").strip(),
        "invigilator_1_name": (manual.get("invigilator_1_name") or "").strip(),
        "invigilator_2_name": (manual.get("invigilator_2_name") or "").strip(),
        "exam_coordinator_1_name": (manual.get("exam_coordinator_1_name") or "").strip(),
        "exam_coordinator_1_phone": (manual.get("exam_coordinator_1_phone") or "").strip(),
        "exam_coordinator_2_name": (manual.get("exam_coordinator_2_name") or "").strip(),
        "exam_coordinator_2_phone": (manual.get("exam_coordinator_2_phone") or "").strip(),
        "college_emergency_phone": (manual.get("college_emergency_phone") or "").strip(),
        "clinic_phone": (manual.get("clinic_phone") or "").strip(),
        "absent_student_count": str(manual.get("absent_student_count") or 0),
    }
    text.update(build_exam_forms_contact_phone_context(req, export, manual=manual))
    text.update(_student_row_placeholders(attending, start_index=batch_start_index))
    text.update(build_exam_moderation_footer_context(req, report_code="EXM"))
    return text


def _fill_template(template_name: str, text: dict[str, str]) -> bytes:
    path = exam_forms_template_dir() / template_name
    if not path.exists():
        raise FileNotFoundError(str(path))
    return fill_docx_template(path, text, {})


def generate_exam_forms_zip_bytes(
    req: ExamModerationRequest,
    export: ExamModerationExamFormsExport,
) -> bytes:
    if not templates_available():
        raise FileNotFoundError(str(exam_forms_template_dir()))

    attending = [
        s for s in (export.students_json or []) if s.get("attending", True)
    ]
    if not attending:
        raise ValueError("No attending students selected for export.")

    safe_code = "".join(
        c if c.isalnum() or c in "-_" else "_" for c in (req.course_code or "course")
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        envelope_ctx = build_exam_forms_text_context(req, export, students_batch=attending)
        zf.writestr(
            f"ExamEnvelopeCover-{safe_code}.docx",
            _fill_template(TEMPLATE_FILES["exam_envelope_cover"], envelope_ctx),
        )

        batches = [
            attending[i : i + ROW_CAPACITY] for i in range(0, len(attending), ROW_CAPACITY)
        ]
        for batch_no, batch in enumerate(batches, start=1):
            batch_ctx = build_exam_forms_text_context(
                req,
                export,
                students_batch=batch,
                batch_start_index=0,
            )
            suffix = f"-{batch_no:02d}" if len(batches) > 1 else ""
            zf.writestr(
                f"ExamAttendanceList-{safe_code}{suffix}.docx",
                _fill_template(TEMPLATE_FILES["exam_attendance_signature_list"], batch_ctx),
            )
            zf.writestr(
                f"ExamDoorList-{safe_code}{suffix}.docx",
                _fill_template(TEMPLATE_FILES["exam_door_list"], batch_ctx),
            )

    buf.seek(0)
    return buf.getvalue()
