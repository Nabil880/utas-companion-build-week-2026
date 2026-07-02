"""FYP Report Review workflow views (C6F)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from . import permissions as perm
from . import report_review_services as rr_services
from . import document_exports as doc_exports
from .forms import FYPReportReviewSignatureForm, FYPReportReviewUploadForm
from .models import FYPProjectReportReview, FYPProjectReportReviewStatus
from .views import _get_scoped_workspace, _guard_entry, _workspace_page_context


def _report_review_page_context(*, workspace, report_review, page_title: str) -> dict:
    summary = rr_services.get_workspace_report_review_summary(workspace)
    ai_result = summary.get("ai_result")
    criteria = []
    if report_review is not None:
        criteria = list(
            report_review.criteria_set.chapter_criteria.filter(is_active=True).order_by(
                "display_order", "pk"
            )
        )
    mark_rows = []
    if report_review is not None:
        mark_rows = list(
            report_review.student_marks.select_related("proposal_student").order_by(
                "student_name_snapshot", "pk"
            )
        )
    return {
        **_workspace_page_context(workspace=workspace, page_title=page_title),
        "report_review": report_review,
        "summary": summary,
        "ai_result": ai_result,
        "criteria": criteria,
        "mark_rows": mark_rows,
        "detail_url": reverse("final_year_projects:report_review_detail", args=[workspace.pk]),
        "upload_url": reverse("final_year_projects:report_review_upload", args=[workspace.pk]),
        "request_ai_url": reverse("final_year_projects:report_review_request_ai", args=[workspace.pk]),
        "reviewer_1_url": reverse("final_year_projects:report_review_reviewer_1", args=[workspace.pk]),
        "reviewer_1_submit_url": reverse(
            "final_year_projects:report_review_reviewer_1_submit",
            args=[workspace.pk],
        ),
        "reviewer_2_url": reverse("final_year_projects:report_review_reviewer_2", args=[workspace.pk]),
        "finalize_url": reverse("final_year_projects:report_review_finalize", args=[workspace.pk]),
        "report_review_excluded_note": (
            rr_services.REPORT_REVIEW_EXCLUDED_NOTE if summary["excluded_from_plan"] else ""
        ),
    }


@login_required
def fyp_report_review_detail(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_view_report_review(request.user, workspace):
        return HttpResponseForbidden("You cannot view this report review.")
    try:
        report_review, _created = rr_services.get_or_create_report_review(
            workspace, user=request.user
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)
    upload_form = FYPReportReviewUploadForm()
    exports_enabled = doc_exports.require_fyp_docx_exports_enabled()
    can_export_report_review_committee_marks = (
        exports_enabled
        and perm.user_may_export_report_review_committee_marks_docx(request.user, workspace)
        and report_review.status == FYPProjectReportReviewStatus.FINALIZED
    )
    return render(
        request,
        "final_year_projects/report_review_detail.html",
        {
            **_report_review_page_context(
                workspace=workspace,
                report_review=report_review,
                page_title="Final report review",
            ),
            "upload_form": upload_form,
            "can_upload": perm.user_may_upload_report_for_review(request.user, workspace),
            "can_request_ai": perm.user_may_request_ai_report_review(request.user, report_review),
            "can_reviewer_1": perm.user_may_perform_report_reviewer_1(request.user, report_review),
            "can_reviewer_2": perm.user_may_perform_report_reviewer_2(request.user, report_review),
            "can_finalize": perm.user_may_finalize_report_review(request.user, report_review),
            "locked": report_review.status == FYPProjectReportReviewStatus.FINALIZED,
            "can_export_report_review_committee_marks": can_export_report_review_committee_marks,
            "report_review_committee_marks_export_url": reverse(
                "final_year_projects:report_review_committee_marks_docx_export",
                args=[workspace.pk],
            ),
            "show_report_review_committee_marks_pending_note": (
                exports_enabled
                and perm.user_may_export_report_review_committee_marks_docx(
                    request.user, workspace
                )
                and report_review.status != FYPProjectReportReviewStatus.FINALIZED
            ),
        },
    )


@login_required
@require_POST
def fyp_report_review_upload(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    report_review, _created = rr_services.get_or_create_report_review(workspace, user=request.user)
    if not perm.user_may_upload_report_for_review(request.user, workspace):
        return HttpResponseForbidden("You cannot upload a report for this workspace.")
    form = FYPReportReviewUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, "Select a valid report file to upload.")
        return redirect("final_year_projects:report_review_detail", workspace_pk=workspace.pk)
    try:
        rr_services.upload_report_file(
            report_review,
            form.cleaned_data["report_file"],
            user=request.user,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Final report uploaded.")
    return redirect("final_year_projects:report_review_detail", workspace_pk=workspace.pk)


@login_required
@require_POST
def fyp_report_review_request_ai(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    report_review = get_object_or_404(
        FYPProjectReportReview.objects.select_related("workspace__template"),
        workspace=workspace,
    )
    try:
        rr_services.request_ai_report_review(report_review, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        report_review.refresh_from_db()
        if report_review.status == FYPProjectReportReviewStatus.AI_REVIEW_FAILED:
            messages.error(
                request,
                report_review.ai_user_message or "AI-assisted report review could not be completed.",
            )
        else:
            messages.success(request, "AI-assisted report review completed. Reviewer 1 may proceed.")
    return redirect("final_year_projects:report_review_detail", workspace_pk=workspace.pk)


@login_required
@require_http_methods(["GET", "POST"])
def fyp_report_review_reviewer_1(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    report_review = get_object_or_404(
        FYPProjectReportReview.objects.select_related("workspace__template"),
        workspace=workspace,
    )
    if not perm.user_may_perform_report_reviewer_1(request.user, report_review):
        if perm.user_may_view_report_review(request.user, workspace):
            return redirect("final_year_projects:report_review_detail", workspace_pk=workspace.pk)
        return HttpResponseForbidden("You cannot perform Reviewer 1 review.")
    if request.method == "POST":
        try:
            rr_services.save_reviewer_1_draft(report_review, request.POST, user=request.user)
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Reviewer 1 draft saved.")
            return redirect("final_year_projects:report_review_reviewer_1", workspace_pk=workspace.pk)
    report_review.refresh_from_db()
    return render(
        request,
        "final_year_projects/report_review_reviewer_1.html",
        {
            **_report_review_page_context(
                workspace=workspace,
                report_review=report_review,
                page_title="Reviewer 1 — final report review",
            ),
            "signature_form": FYPReportReviewSignatureForm(),
        },
    )


@login_required
@require_POST
def fyp_report_review_reviewer_1_submit(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    report_review = get_object_or_404(
        FYPProjectReportReview.objects.select_related("workspace__template"),
        workspace=workspace,
    )
    if not perm.user_may_perform_report_reviewer_1(request.user, report_review):
        return HttpResponseForbidden("You cannot submit Reviewer 1 review.")
    form = FYPReportReviewSignatureForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Signature confirmation is required.")
        return redirect("final_year_projects:report_review_reviewer_1", workspace_pk=workspace.pk)
    try:
        rr_services.submit_reviewer_1_review(
            report_review,
            request.POST,
            user=request.user,
            signature_name=form.cleaned_data["signature_name"],
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:report_review_reviewer_1", workspace_pk=workspace.pk)
    messages.success(request, "Reviewer 1 review submitted.")
    return redirect("final_year_projects:report_review_detail", workspace_pk=workspace.pk)


@login_required
@require_http_methods(["GET", "POST"])
def fyp_report_review_reviewer_2(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    report_review = get_object_or_404(
        FYPProjectReportReview.objects.select_related("workspace__template"),
        workspace=workspace,
    )
    if not perm.user_may_perform_report_reviewer_2(request.user, report_review):
        if perm.user_may_view_report_review(request.user, workspace):
            return redirect("final_year_projects:report_review_detail", workspace_pk=workspace.pk)
        return HttpResponseForbidden("You cannot perform Reviewer 2 review.")
    if request.method == "POST":
        try:
            rr_services.save_reviewer_2_draft(report_review, request.POST, user=request.user)
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Reviewer 2 draft saved.")
            return redirect("final_year_projects:report_review_reviewer_2", workspace_pk=workspace.pk)
    report_review.refresh_from_db()
    return render(
        request,
        "final_year_projects/report_review_reviewer_2.html",
        {
            **_report_review_page_context(
                workspace=workspace,
                report_review=report_review,
                page_title="Reviewer 2 — finalize report review",
            ),
            "signature_form": FYPReportReviewSignatureForm(),
            "finalize_blocked_note": (
                rr_services.report_review_finalization_allowed(workspace)[1]
                if not rr_services.report_review_finalization_allowed(workspace)[0]
                else ""
            ),
        },
    )


@login_required
@require_POST
def fyp_report_review_finalize(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    report_review = get_object_or_404(
        FYPProjectReportReview.objects.select_related("workspace__template"),
        workspace=workspace,
    )
    if not perm.user_may_finalize_report_review(request.user, report_review):
        return HttpResponseForbidden("You cannot finalize this report review.")
    form = FYPReportReviewSignatureForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Signature confirmation is required.")
        return redirect("final_year_projects:report_review_reviewer_2", workspace_pk=workspace.pk)
    try:
        rr_services.finalize_report_review(
            report_review,
            request.POST,
            user=request.user,
            signature_name=form.cleaned_data["signature_name"],
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:report_review_reviewer_2", workspace_pk=workspace.pk)
    messages.success(request, "Final report review finalized and locked.")
    return redirect("final_year_projects:report_review_detail", workspace_pk=workspace.pk)
