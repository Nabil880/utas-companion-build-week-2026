"""Views for exam forms export (envelope cover, attendance list, door list)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.exam_moderation.exam_forms_docx import templates_available
from apps.exam_moderation.exam_forms_services import (
    confirm_exam_forms_attendance,
    generate_exam_forms_zip,
    get_or_create_exam_forms_export,
    parse_classabsentlist_upload,
    save_exam_forms_manual_fields,
    user_may_manage_exam_forms_export,
)
from apps.exam_moderation.exam_forms_staff import (
    invigilator_initial_selection,
    invigilator_staff_choices,
    invigilator_staff_choices_json,
)
from apps.exam_moderation.forms import ExamFormsClassAbsentPdfUploadForm, ExamFormsManualFieldsForm
from apps.exam_moderation.models import ExamModerationExamFormsExport, ExamModerationRequest


def _build_manual_fields_form(req: ExamModerationRequest, *args, **kwargs) -> ExamFormsManualFieldsForm:
    choices = invigilator_staff_choices(req)
    return ExamFormsManualFieldsForm(*args, invigilator_staff_choices=choices, **kwargs)


def _exam_forms_invigilator_context(req: ExamModerationRequest, manual_initial: dict) -> dict:
    choices = invigilator_staff_choices(req)
    return {
        "invigilator_staff_choices_json": invigilator_staff_choices_json(req),
        "invigilator_initial_1": invigilator_initial_selection(
            manual_initial.get("invigilator_1_name"), choices
        ),
        "invigilator_initial_2": invigilator_initial_selection(
            manual_initial.get("invigilator_2_name"), choices
        ),
    }


def _audit_exam_forms(user, action, export: ExamModerationExamFormsExport, after=None):
    from apps.exam_moderation.views import _audit

    _audit(
        user,
        action,
        "ExamModerationExamFormsExport",
        export.pk,
        after=after or {"moderation_request_id": export.moderation_request_id, "status": export.status},
    )


@login_required
@require_http_methods(["GET", "POST"])
def exam_moderation_exam_forms(request, pk):
    req = get_object_or_404(ExamModerationRequest, pk=pk)
    if not user_may_manage_exam_forms_export(request.user, req):
        return HttpResponseForbidden("Exam forms export is available after moderation is approved.")

    export = get_or_create_exam_forms_export(req, user=request.user)

    if request.method == "POST":
        if request.POST.get("action") == "upload_pdf":
            form = ExamFormsClassAbsentPdfUploadForm(request.POST, request.FILES)
            if not form.is_valid():
                for err in form.errors.get("pdf_file", ["Invalid file."]):
                    messages.error(request, err)
                return redirect("exam_moderation_exam_forms", pk=pk)
            try:
                students, summary = parse_classabsentlist_upload(
                    export,
                    pdf_file=form.cleaned_data["pdf_file"],
                    uploaded_by=request.user,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect("exam_moderation_exam_forms", pk=pk)
            _audit_exam_forms(
                request.user,
                "EXAM_MODERATION_EXAM_FORMS_ABSENTLIST_PARSED",
                export,
                after={"student_count": len(students), "course_code": summary.get("course_code")},
            )
            messages.success(
                request,
                f"Class Absent List uploaded — {len(students)} students found. Review the student list, then confirm.",
            )
            return redirect("exam_moderation_exam_forms", pk=pk)

        if request.POST.get("action") == "confirm_attendance":
            if export.status not in (
                ExamModerationExamFormsExport.STATUS_ROSTER_PARSED,
                ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED,
            ):
                messages.error(request, "Upload the Class Absent List PDF first.")
                return redirect("exam_moderation_exam_forms", pk=pk)
            try:
                confirm_exam_forms_attendance(export)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect("exam_moderation_exam_forms", pk=pk)
            export.refresh_from_db()
            _audit_exam_forms(request.user, "EXAM_MODERATION_EXAM_FORMS_ATTENDANCE_CONFIRMED", export)
            messages.success(request, "Student list confirmed. Complete the exam details below, then download the forms.")
            return redirect("exam_moderation_exam_forms", pk=pk)

        if request.POST.get("action") == "download":
            if export.status != ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED:
                messages.error(request, "Confirm the student list before downloading exam forms.")
                return redirect("exam_moderation_exam_forms", pk=pk)
            manual_form = _build_manual_fields_form(
                req,
                request.POST,
                initial=export.manual_fields_json or {},
            )
            if not manual_form.is_valid():
                messages.error(request, "Please complete the required exam details before downloading.")
                return redirect("exam_moderation_exam_forms", pk=pk)
            save_exam_forms_manual_fields(export, manual_form.cleaned_manual_dict())
            export.refresh_from_db()
            try:
                zip_bytes = generate_exam_forms_zip(export)
            except FileNotFoundError:
                raise Http404(
                    "Exam form templates are not installed. Ask an administrator to add the template pack."
                ) from None
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect("exam_moderation_exam_forms", pk=pk)
            _audit_exam_forms(
                request.user,
                "EXAM_MODERATION_EXAM_FORMS_DOWNLOADED",
                export,
                after={"student_count": len(export.students_json or [])},
            )
            safe_code = "".join(
                c if c.isalnum() or c in "-_" else "_" for c in (req.course_code or "exam")
            )
            filename = f"ExamForms-{safe_code}-{timezone.localdate().strftime('%Y%m%d')}.zip"
            response = HttpResponse(zip_bytes, content_type="application/zip")
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            return response

    manual_initial = dict(export.manual_fields_json or {})
    if manual_initial.get("exam_date") and hasattr(manual_initial["exam_date"], "isoformat"):
        manual_initial["exam_date"] = manual_initial["exam_date"].isoformat()
    manual_form = _build_manual_fields_form(req, initial=manual_initial)
    students = list(export.students_json or [])
    summary = dict(export.parsed_summary_json or {})
    confirmed_student_count = sum(1 for s in students if s.get("attending", True))
    return render(
        request,
        "exam_moderation/exam_forms.html",
        {
            "request_obj": req,
            "export_obj": export,
            "students": students,
            "summary": summary,
            "manual_form": manual_form,
            "templates_available": templates_available(),
            "step_upload_done": export.status != ExamModerationExamFormsExport.STATUS_UPLOAD_REQUIRED,
            "step_attendance_done": export.status == ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED,
            "confirmed_student_count": confirmed_student_count,
            "total_student_count": len(students),
            **_exam_forms_invigilator_context(req, manual_initial),
        },
    )
