"""Final assessment summary / record views (C6G/C6I)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from . import final_assessment_record_services as record_services
from . import final_assessment_summary as summary_services
from . import permissions as perm
from .forms import FYPFinalAssessmentRecordLockForm
from .views import _get_scoped_workspace, _guard_entry, _workspace_page_context


def _summary_page_context(*, workspace, summary, record_summary, page_title: str) -> dict:
    return {
        **_workspace_page_context(workspace=workspace, page_title=page_title),
        "summary": summary,
        "components": summary["components"],
        "student_rows": summary["student_rows"],
        "completion": summary["completion"],
        "record_summary": record_summary,
        "workspace_url": reverse(
            "final_year_projects:project_workspace_detail",
            args=[workspace.pk],
        ),
        "refresh_record_url": reverse(
            "final_year_projects:final_assessment_record_refresh",
            args=[workspace.pk],
        ),
        "lock_record_url": reverse(
            "final_year_projects:final_assessment_record_lock",
            args=[workspace.pk],
        ),
        "locked_record_message": record_services.LOCKED_RECORD_MESSAGE,
    }


@login_required
def fyp_final_assessment_summary(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_view_final_assessment_summary(request.user, workspace):
        return HttpResponseForbidden("You cannot view this assessment summary.")
    summary = summary_services.get_project_final_assessment_summary(workspace)
    record_summary = record_services.get_final_assessment_record_summary(
        workspace, user=request.user
    )
    lock_form = None
    if record_summary["can_lock"]:
        lock_form = FYPFinalAssessmentRecordLockForm()
    return render(
        request,
        "final_year_projects/final_assessment_summary.html",
        {
            **_summary_page_context(
                workspace=workspace,
                summary=summary,
                record_summary=record_summary,
                page_title="Final assessment summary",
            ),
            "lock_form": lock_form,
        },
    )


@login_required
@require_POST
def fyp_final_assessment_record_refresh(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_prepare_final_assessment_record(request.user, workspace):
        return HttpResponseForbidden("You cannot refresh this final assessment record.")
    try:
        record, _created = record_services.get_or_create_final_assessment_record(
            workspace, user=request.user
        )
        record_services.sync_final_assessment_record_preview(record, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Final assessment record preview refreshed.")
    return redirect("final_year_projects:final_assessment_summary", workspace_pk=workspace.pk)


@login_required
@require_http_methods(["GET", "POST"])
def fyp_final_assessment_record_lock(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    record = getattr(workspace, "final_assessment_record", None)
    if record is None:
        messages.error(request, "Refresh the final assessment record preview before locking.")
        return redirect("final_year_projects:final_assessment_summary", workspace_pk=workspace.pk)
    if not perm.user_may_lock_final_assessment_record(request.user, record):
        if perm.user_may_view_final_assessment_record(request.user, workspace):
            messages.error(request, "You cannot lock this final assessment record.")
            return redirect(
                "final_year_projects:final_assessment_summary",
                workspace_pk=workspace.pk,
            )
        return HttpResponseForbidden("You cannot lock this final assessment record.")
    if request.method == "POST":
        form = FYPFinalAssessmentRecordLockForm(request.POST)
        if form.is_valid():
            try:
                record_services.lock_final_assessment_record(
                    record,
                    user=request.user,
                    notes=form.cleaned_data.get("notes") or "",
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Final assessment record locked.")
                return redirect(
                    "final_year_projects:final_assessment_summary",
                    workspace_pk=workspace.pk,
                )
    else:
        form = FYPFinalAssessmentRecordLockForm()
    summary = summary_services.get_project_final_assessment_summary(workspace)
    record_summary = record_services.get_final_assessment_record_summary(
        workspace, user=request.user
    )
    return render(
        request,
        "final_year_projects/final_assessment_summary.html",
        {
            **_summary_page_context(
                workspace=workspace,
                summary=summary,
                record_summary=record_summary,
                page_title="Final assessment summary",
            ),
            "lock_form": form,
            "show_lock_form": True,
        },
    )
