from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.role_policy import user_may_run_advisory_audit as _may_run
from apps.workflows.models import Task

from .advisory_audit_access import advisory_audit_scope_for_user
from .advisory_audit_advisors import eligible_advisor_candidates, selectable_advisor_candidates
from .advisory_audit_docx import (
    AdvisoryAuditTemplateError,
    artifact_file_bytes,
    build_advisory_audit_docx_bytes,
    build_advisory_audit_docx_filename,
)
from .advisory_audit_bulk_zip import (
    build_completed_forms_zip,
    bulk_zip_filename_for_run,
    log_advisory_audit_bulk_exported,
)
from .advisory_audit_checks import CHECK_KEYS, header_checklist_display_items
from .advisory_audit_presentation import (
    advisor_row_status_label,
    advisory_audit_run_status_summary,
)
from .advisory_audit_sample_checks import (
    A_ALLOWED_VALUES,
    EFG_ALLOWED_VALUES,
    apply_manual_sample_correction,
    checks_mapping,
    effective_checks_for_display,
    registrar_may_edit_sample_checks,
    sample_row_remarks,
)
from .advisory_audit_services import (
    generate_advisory_audit_run,
    update_registrar_auditor_comments,
)
from .advisory_audit_signoff import (
    TASK_TYPE_ADVISORY_AUDIT_ADVISOR_SIGN,
    advisor_may_return_row,
    advisor_may_sign_row,
    advisor_row_from_task,
    advisor_row_is_completed,
    bulk_send_advisor_rows_to_advisors,
    latest_advisor_return_for_row,
    record_advisor_signature_and_complete,
    registrar_may_edit_comments,
    registrar_may_resend_row,
    resend_advisor_row_to_advisor,
    return_advisor_row_to_registrar,
    signature_file_from_request,
    task_is_active_for_advisor_row,
    user_may_access_advisory_audit_task,
    user_may_download_signed_advisory_audit_docx,
    user_may_view_advisor_audit_row,
    user_may_view_return_evidence,
)
from .models import (
    AdvisoryAuditAdvisorReturnUpload,
    AdvisoryAuditAdvisorRow,
    AdvisoryAuditRun,
    AdvisoryAuditSampleRow,
)
from .advisory_audit_checks import current_audit_semester_for_user


def _guard_advisory_audit(user):
    if not _may_run(user):
        raise PermissionDenied("You do not have permission to run advisory audit.")


def _user_may_view_audit_run(user, run: AdvisoryAuditRun) -> bool:
    if user.is_superuser:
        return True
    return run.created_by_id == user.id


def _build_sample_sections(
    row: AdvisoryAuditAdvisorRow,
    *,
    registrar_view: bool = False,
) -> list[dict]:
    can_edit_samples = registrar_view and registrar_may_edit_sample_checks(row)
    samples = []
    for sample in row.sample_rows.select_related("profile"):
        profile = sample.profile
        display = effective_checks_for_display(sample.checks_json, profile=profile)
        samples.append(
            {
                "sample": sample,
                "checks": [
                    display.get(key, {"value": "—", "remark": ""})
                    for key in CHECK_KEYS
                ],
                "can_edit_sample": can_edit_samples,
            }
        )
    return samples


@login_required
def advising_advisory_audit(request):
    _guard_advisory_audit(request.user)
    scope = advisory_audit_scope_for_user(request.user)
    audit_semester = current_audit_semester_for_user(request.user)
    candidates = eligible_advisor_candidates(scope_unit=scope.get("target_unit") or "")
    selectable = [c for c in candidates if c.is_selectable]
    selectable_ids = {c.user_id for c in selectable}
    has_selectable_advisors = bool(selectable_ids)

    if request.method == "POST":
        raw_ids = request.POST.getlist("advisor_ids")
        try:
            selected_ids = [int(x) for x in raw_ids if str(x).strip().isdigit()]
        except ValueError:
            selected_ids = []
        selected_ids = [aid for aid in selected_ids if aid in selectable_ids]
        if not selected_ids:
            messages.error(request, "Select at least one eligible advisor.")
            return redirect("advising_advisory_audit")
        try:
            run = generate_advisory_audit_run(actor=request.user, selected_advisor_ids=selected_ids)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect("advising_advisory_audit")
        messages.success(
            request,
            f"Advisory audit run #{run.pk} created with {run.summary_json.get('sample_count', 0)} sampled advisees.",
        )
        return redirect("advising_advisory_audit_run", run_id=run.pk)

    recent_runs = (
        AdvisoryAuditRun.objects.filter(created_by=request.user)
        .order_by("-created_at")[:10]
    )
    if request.user.is_superuser:
        recent_runs = AdvisoryAuditRun.objects.order_by("-created_at")[:10]

    return render(
        request,
        "advising/advisory_audit.html",
        {
            "registrar_scope": scope,
            "audit_semester": audit_semester,
            "candidates": candidates,
            "selectable_ids": selectable_ids,
            "has_selectable_advisors": has_selectable_advisors,
            "recent_runs": recent_runs,
        },
    )


@login_required
def advising_advisory_audit_run(request, run_id: int):
    _guard_advisory_audit(request.user)
    run = get_object_or_404(
        AdvisoryAuditRun.objects.prefetch_related(
            "advisor_rows__advisor",
            "advisor_rows__sample_rows__profile",
            "advisor_rows__related_task",
            "advisor_rows__sent_by",
            "advisor_rows__signed_docx_artifact",
        ),
        pk=run_id,
    )
    if not _user_may_view_audit_run(request.user, run):
        raise PermissionDenied("This advisory audit run is outside your access.")

    if request.method == "POST" and request.POST.get("action") == "send_to_advisors":
        raw_ids = request.POST.getlist("advisor_row_ids")
        try:
            row_ids = [int(x) for x in raw_ids if str(x).strip().isdigit()]
        except ValueError:
            row_ids = []
        sendable_ids = list(
            run.advisor_rows.filter(
                status=AdvisoryAuditAdvisorRow.STATUS_REVIEW_READY,
            ).values_list("pk", flat=True)
        )
        row_ids = [rid for rid in row_ids if rid in sendable_ids]
        if not row_ids:
            messages.error(request, "Select at least one advisor row that is ready to send.")
            return redirect("advising_advisory_audit_run", run_id=run.pk)
        result = bulk_send_advisor_rows_to_advisors(
            run=run,
            actor=request.user,
            advisor_row_ids=row_ids,
        )
        if result.sent_row_ids:
            messages.success(
                request,
                f"Sent {len(result.sent_row_ids)} advisory audit task(s) to advisor(s).",
            )
        if result.already_sent_row_ids:
            messages.info(
                request,
                f"{len(result.already_sent_row_ids)} advisor row(s) were already sent and were not sent again.",
            )
        if result.skipped_row_ids and not result.sent_row_ids:
            messages.warning(request, "No advisor rows were sent.")
        return redirect("advising_advisory_audit_run", run_id=run.pk)

    if request.method == "POST" and request.POST.get("action") == "resend_to_advisor":
        try:
            row_id = int(request.POST.get("advisor_row_id") or "")
        except (TypeError, ValueError):
            row_id = 0
        advisor_row = run.advisor_rows.filter(pk=row_id).first()
        if not advisor_row:
            messages.error(request, "Advisor row not found.")
            return redirect("advising_advisory_audit_run", run_id=run.pk)
        outcome = resend_advisor_row_to_advisor(run=run, row=advisor_row, actor=request.user)
        if outcome == "sent":
            messages.success(request, "Advisory audit resent to advisor.")
        elif outcome == "already_sent":
            messages.info(request, "This advisor already has an open task.")
        else:
            messages.error(request, "This advisor row cannot be resent.")
        return redirect("advising_advisory_audit_run", run_id=run.pk)

    advisor_sections = []
    review_ready_row_ids = []
    for row in run.advisor_rows.all():
        advisor = row.advisor
        if row.status == AdvisoryAuditAdvisorRow.STATUS_REVIEW_READY:
            review_ready_row_ids.append(row.pk)
        latest_return = None
        if row.status == AdvisoryAuditAdvisorRow.STATUS_RETURNED_BY_ADVISOR:
            latest_return = latest_advisor_return_for_row(row)
        return_evidence_count = 0
        if latest_return:
            return_evidence_count = latest_return.uploads.count()
        advisor_sections.append(
            {
                "row": row,
                "advisor_name": advisor.get_full_name().strip() or advisor.username,
                "status_label": advisor_row_status_label(row),
                "header_checklist": header_checklist_display_items(row),
                "samples": _build_sample_sections(row, registrar_view=True),
                "can_edit_comments": registrar_may_edit_comments(row),
                "latest_return": latest_return,
                "return_evidence_count": return_evidence_count,
                "can_resend": registrar_may_resend_row(row),
                "is_returned_highlight": row.status
                == AdvisoryAuditAdvisorRow.STATUS_RETURNED_BY_ADVISOR,
            }
        )

    row_counts = advisory_audit_run_status_summary(run)

    return render(
        request,
        "advising/advisory_audit_run.html",
        {
            "run": run,
            "registrar_scope": run.scope_json or {},
            "summary": run.summary_json or {},
            "advisor_sections": advisor_sections,
            "review_ready_row_ids": review_ready_row_ids,
            "row_counts": row_counts,
            "can_bulk_download_completed": row_counts["completed"] > 0,
        },
    )


@login_required
def advising_advisory_audit_save_comments(request, run_id: int, advisor_row_id: int):
    _guard_advisory_audit(request.user)
    if request.method != "POST":
        return redirect("advising_advisory_audit_run", run_id=run_id)
    run = get_object_or_404(AdvisoryAuditRun, pk=run_id)
    if not _user_may_view_audit_run(request.user, run):
        raise PermissionDenied("This advisory audit run is outside your access.")
    advisor_row = get_object_or_404(
        AdvisoryAuditAdvisorRow.objects.select_related("run"),
        pk=advisor_row_id,
        run_id=run_id,
    )
    try:
        update_registrar_auditor_comments(
            advisor_row=advisor_row,
            actor=request.user,
            registrar_text=request.POST.get("registrar_auditor_comments", ""),
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("advising_advisory_audit_run", run_id=run.pk)
    messages.success(request, "Auditor comments saved for this advisor.")
    return redirect("advising_advisory_audit_run", run_id=run.pk)


@login_required
def advising_advisory_audit_edit_sample(
    request,
    run_id: int,
    advisor_row_id: int,
    sample_id: int,
):
    _guard_advisory_audit(request.user)
    run = get_object_or_404(AdvisoryAuditRun, pk=run_id)
    if not _user_may_view_audit_run(request.user, run):
        raise PermissionDenied("This advisory audit run is outside your access.")
    advisor_row = get_object_or_404(
        AdvisoryAuditAdvisorRow.objects.select_related("advisor", "run"),
        pk=advisor_row_id,
        run_id=run_id,
    )
    sample = get_object_or_404(
        AdvisoryAuditSampleRow.objects.select_related("profile"),
        pk=sample_id,
        advisor_row_id=advisor_row_id,
    )
    if not registrar_may_edit_sample_checks(advisor_row):
        raise PermissionDenied("Sample checks cannot be edited in the current status.")

    if request.method == "POST":
        check_fields = {}
        for key in CHECK_KEYS:
            check_fields[key] = {
                "value": request.POST.get(f"{key}_value", ""),
                "remark": request.POST.get(f"{key}_remark", ""),
            }
        try:
            changed = apply_manual_sample_correction(
                sample=sample,
                actor=request.user,
                check_fields=check_fields,
                row_remarks=request.POST.get("row_remarks", ""),
            )
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect(
                "advising_advisory_audit_edit_sample",
                run_id=run.pk,
                advisor_row_id=advisor_row.pk,
                sample_id=sample.pk,
            )
        except PermissionError:
            raise PermissionDenied("Sample checks cannot be edited.") from None
        if changed:
            messages.success(request, "Sample audit values updated.")
        else:
            messages.info(request, "No changes were saved.")
        return redirect("advising_advisory_audit_run", run_id=run.pk)

    profile = sample.profile
    display = effective_checks_for_display(sample.checks_json, profile=profile)
    stored = checks_mapping(sample.checks_json)
    check_labels = {
        "A": "Transcript",
        "B": "Projection",
        "C": "My Advisee",
        "D": "Timetable",
        "E": "SPS return",
        "F": "Mapping",
        "G": "Withdrawal",
    }
    check_field_rows = []
    for key in CHECK_KEYS:
        chk = display.get(key, {})
        sys = (stored.get(key) or {}).get("system") or {}
        choices = None
        if key == "A":
            choices = sorted(A_ALLOWED_VALUES)
        elif key in ("E", "F", "G"):
            choices = sorted(EFG_ALLOWED_VALUES)
        check_field_rows.append(
            {
                "key": key,
                "label": check_labels[key],
                "value": chk.get("value", ""),
                "remark": chk.get("remark", ""),
                "system_value": sys.get("value", ""),
                "system_remark": sys.get("remark", ""),
                "choices": choices,
            }
        )
    return render(
        request,
        "advising/advisory_audit_edit_sample.html",
        {
            "run": run,
            "advisor_row": advisor_row,
            "sample": sample,
            "advisor_name": advisor_row.advisor.get_full_name().strip()
            or advisor_row.advisor.username,
            "row_remarks": sample_row_remarks(sample.checks_json),
            "check_field_rows": check_field_rows,
        },
    )


@login_required
def advising_advisory_audit_from_task(request, task_id: int):
    task = get_object_or_404(Task, pk=task_id)
    if task.task_type != TASK_TYPE_ADVISORY_AUDIT_ADVISOR_SIGN:
        raise Http404("Not an advisory audit task.")
    if not user_may_access_advisory_audit_task(request.user, task):
        raise PermissionDenied("This task is not assigned to you.")
    row = advisor_row_from_task(task)
    if not row:
        raise Http404("Advisory audit row is not available for this task.")
    if not task_is_active_for_advisor_row(task, row):
        messages.info(
            request,
            "This task is no longer active. Open the current advisory audit task from My Tasks if one is assigned.",
        )
    return redirect("advising_advisory_audit_advisor_review", advisor_row_id=row.pk)


@login_required
def advising_advisory_audit_advisor_review(request, advisor_row_id: int):
    row = get_object_or_404(
        AdvisoryAuditAdvisorRow.objects.select_related(
            "advisor",
            "run",
            "related_task",
            "signed_docx_artifact",
        ).prefetch_related("sample_rows"),
        pk=advisor_row_id,
    )
    if not user_may_view_advisor_audit_row(request.user, row):
        raise PermissionDenied("You may only view your own advisory audit result.")

    if request.method == "POST" and request.POST.get("action") == "advisor_sign":
        sig_file = signature_file_from_request(request)
        if not sig_file:
            messages.error(request, "Draw your signature or upload an image file.")
            return redirect("advising_advisory_audit_advisor_review", advisor_row_id=row.pk)
        if not advisor_may_sign_row(request.user, row):
            raise PermissionDenied("You cannot sign this advisory audit.")
        try:
            record_advisor_signature_and_complete(
                advisor_row=row,
                actor=request.user,
                signature_file=sig_file,
            )
        except PermissionError:
            raise PermissionDenied("You cannot sign this advisory audit.") from None
        messages.success(request, "Advisory audit form signed. You can download the completed form below.")
        return redirect("advising_advisory_audit_advisor_review", advisor_row_id=row.pk)

    if request.method == "POST" and request.POST.get("action") == "advisor_return":
        remarks = request.POST.get("return_remarks", "")
        if not advisor_may_return_row(request.user, row):
            raise PermissionDenied("You cannot return this advisory audit.")
        uploaded_files = request.FILES.getlist("return_files")
        try:
            return_advisor_row_to_registrar(
                advisor_row=row,
                actor=request.user,
                remarks=remarks,
                uploaded_files=uploaded_files,
            )
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect("advising_advisory_audit_advisor_review", advisor_row_id=row.pk)
        except PermissionError:
            raise PermissionDenied("You cannot return this advisory audit.") from None
        messages.success(request, "Returned to the registrar for review.")
        return redirect("advising_advisory_audit_advisor_review", advisor_row_id=row.pk)

    run = row.run
    advisor = row.advisor
    related_task = row.related_task
    task_superseded = bool(
        row.status == AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR
        and related_task
        and not task_is_active_for_advisor_row(related_task, row)
        and not advisor_row_is_completed(row)
    )
    return render(
        request,
        "advising/advisory_audit_advisor_review.html",
        {
            "row": row,
            "run": run,
            "advisor_name": advisor.get_full_name().strip() or advisor.username,
            "status_label": advisor_row_status_label(row),
            "samples": _build_sample_sections(row, registrar_view=False),
            "header_checklist": header_checklist_display_items(row),
            "registrar_scope": run.scope_json or {},
            "can_sign": advisor_may_sign_row(request.user, row),
            "can_return": advisor_may_return_row(request.user, row),
            "is_completed": advisor_row_is_completed(row),
            "is_returned": row.status == AdvisoryAuditAdvisorRow.STATUS_RETURNED_BY_ADVISOR,
            "task_superseded": task_superseded,
        },
    )


@login_required
def advising_advisory_audit_download_return_upload(request, run_id: int, upload_id: int):
    run = get_object_or_404(AdvisoryAuditRun, pk=run_id)
    upload = get_object_or_404(
        AdvisoryAuditAdvisorReturnUpload.objects.select_related(
            "return_event__advisor_row__run",
            "artifact",
        ),
        pk=upload_id,
        return_event__advisor_row__run_id=run_id,
    )
    row = upload.return_event.advisor_row
    if not user_may_view_return_evidence(request.user, row):
        raise PermissionDenied("You do not have permission to download this file.")
    artifact = upload.artifact
    if not artifact or not artifact.file:
        raise Http404("File is not available.")
    content = artifact_file_bytes(artifact)
    if not content:
        raise Http404("File is missing.")
    filename = artifact.original_name or "evidence"
    response = HttpResponse(content, content_type=artifact.mime_type or "application/octet-stream")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def advising_advisory_audit_export_docx(request, run_id: int, advisor_row_id: int):
    _guard_advisory_audit(request.user)
    run = get_object_or_404(AdvisoryAuditRun, pk=run_id)
    if not _user_may_view_audit_run(request.user, run):
        raise PermissionDenied("This advisory audit run is outside your access.")
    advisor_row = get_object_or_404(
        AdvisoryAuditAdvisorRow.objects.select_related("advisor", "run").prefetch_related("sample_rows"),
        pk=advisor_row_id,
        run_id=run_id,
    )
    try:
        docx_bytes = build_advisory_audit_docx_bytes(
            advisor_row,
            auditor_user=request.user,
            signed=False,
        )
    except AdvisoryAuditTemplateError as exc:
        messages.error(request, exc.user_message)
        return redirect("advising_advisory_audit_run", run_id=run.pk)

    filename = build_advisory_audit_docx_filename(advisor_row, signed=False)
    response = HttpResponse(
        docx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def advising_advisory_audit_download_completed_zip(request, run_id: int):
    _guard_advisory_audit(request.user)
    run = get_object_or_404(AdvisoryAuditRun, pk=run_id)
    if not _user_may_view_audit_run(request.user, run):
        raise PermissionDenied("This advisory audit run is outside your access.")

    result = build_completed_forms_zip(run=run)
    if not result.zip_bytes:
        messages.error(
            request,
            "No completed signed advisory audit forms are available to export yet.",
        )
        return redirect("advising_advisory_audit_run", run_id=run.pk)

    log_advisory_audit_bulk_exported(run=run, actor=request.user, result=result)
    filename = bulk_zip_filename_for_run(run)
    response = HttpResponse(result.zip_bytes, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def advising_advisory_audit_download_signed_docx(request, run_id: int, advisor_row_id: int):
    run = get_object_or_404(AdvisoryAuditRun, pk=run_id)
    advisor_row = get_object_or_404(
        AdvisoryAuditAdvisorRow.objects.select_related("signed_docx_artifact", "advisor"),
        pk=advisor_row_id,
        run_id=run_id,
    )
    if not user_may_download_signed_advisory_audit_docx(request.user, advisor_row):
        raise PermissionDenied("You do not have permission to download this completed form.")
    artifact = advisor_row.signed_docx_artifact
    if not artifact or not artifact.file:
        messages.error(request, "Signed form is not available yet.")
        if _may_run(request.user) and _user_may_view_audit_run(request.user, run):
            return redirect("advising_advisory_audit_run", run_id=run.pk)
        return redirect("advising_advisory_audit_advisor_review", advisor_row_id=advisor_row.pk)
    content = artifact_file_bytes(artifact)
    if not content:
        raise Http404("Signed form file is missing.")
    filename = artifact.original_name or build_advisory_audit_docx_filename(advisor_row, signed=True)
    response = HttpResponse(
        content,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
