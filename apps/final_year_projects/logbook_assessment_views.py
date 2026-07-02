"""FYP Project Logbook assessment views (C6H)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from . import logbook_assessment_services as la_services
from . import permissions as perm
from .forms import FYPProjectLogbookAssessmentForm
from .views import _get_scoped_workspace, _guard_entry, _workspace_page_context


def _logbook_assessment_page_context(*, workspace, summary, page_title: str) -> dict:
    return {
        **_workspace_page_context(workspace=workspace, page_title=page_title),
        "summary": summary,
        "evidence": summary["evidence"],
        "assessment": summary.get("assessment"),
        "detail_url": reverse(
            "final_year_projects:logbook_assessment_detail",
            args=[workspace.pk],
        ),
        "edit_url": reverse(
            "final_year_projects:logbook_assessment_edit",
            args=[workspace.pk],
        ),
        "finalize_url": reverse(
            "final_year_projects:logbook_assessment_finalize",
            args=[workspace.pk],
        ),
        "logbook_assessment_excluded_note": (
            la_services.LOGBOOK_ASSESSMENT_EXCLUDED_NOTE
            if summary["excluded_from_plan"]
            else ""
        ),
        "logbook_assessment_ownership_note": la_services.LOGBOOK_ASSESSMENT_OWNERSHIP_NOTE,
        "logbook_assessment_edit_guidance": la_services.LOGBOOK_ASSESSMENT_EDIT_GUIDANCE,
    }


@login_required
def fyp_logbook_assessment_detail(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_view_logbook_assessment(request.user, workspace):
        return HttpResponseForbidden("You cannot view this logbook assessment.")
    summary = la_services.get_workspace_logbook_assessment_summary(workspace)
    can_edit = summary["assessment"] is not None and perm.user_may_edit_logbook_assessment(
        request.user, summary["assessment"]
    )
    if summary["assessment"] is None and perm.user_may_edit_logbook_assessment(request.user, workspace):
        can_edit = True
    return render(
        request,
        "final_year_projects/logbook_assessment_detail.html",
        {
            **_logbook_assessment_page_context(
                workspace=workspace,
                summary=summary,
                page_title="Project logbook score",
            ),
            "can_edit": can_edit,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_logbook_assessment_edit(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_edit_logbook_assessment(request.user, workspace):
        if perm.user_may_view_logbook_assessment(request.user, workspace):
            return redirect(
                "final_year_projects:logbook_assessment_detail",
                workspace_pk=workspace.pk,
            )
        return HttpResponseForbidden("You cannot edit this logbook assessment.")
    try:
        assessment, _created = la_services.get_or_create_logbook_assessment(
            workspace, user=request.user
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)
    if not perm.user_may_edit_logbook_assessment(request.user, assessment):
        return redirect(
            "final_year_projects:logbook_assessment_detail",
            workspace_pk=workspace.pk,
        )
    summary = la_services.get_workspace_logbook_assessment_summary(workspace)
    if request.method == "POST":
        form = FYPProjectLogbookAssessmentForm(request.POST)
        if form.is_valid():
            try:
                la_services.update_logbook_assessment(
                    assessment,
                    form.cleaned_data,
                    user=request.user,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Logbook score draft saved.")
                return redirect(
                    "final_year_projects:logbook_assessment_edit",
                    workspace_pk=workspace.pk,
                )
    else:
        form = FYPProjectLogbookAssessmentForm(
            initial={
                "score": assessment.score,
                "comments": assessment.comments,
            }
        )
    return render(
        request,
        "final_year_projects/logbook_assessment_edit.html",
        {
            **_logbook_assessment_page_context(
                workspace=workspace,
                summary=summary,
                page_title="Enter logbook score",
            ),
            "form": form,
            "assessment": assessment,
        },
    )


@login_required
@require_POST
def fyp_logbook_assessment_finalize(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    assessment = getattr(workspace, "logbook_assessment", None)
    if assessment is None:
        messages.error(request, "Save a logbook score draft before finalizing.")
        return redirect(
            "final_year_projects:logbook_assessment_edit",
            workspace_pk=workspace.pk,
        )
    if not perm.user_may_finalize_logbook_assessment(request.user, assessment):
        if perm.user_may_view_logbook_assessment(request.user, workspace):
            return redirect(
                "final_year_projects:logbook_assessment_detail",
                workspace_pk=workspace.pk,
            )
        return HttpResponseForbidden("You cannot finalize this logbook assessment.")
    try:
        la_services.finalize_logbook_assessment(assessment, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(
            "final_year_projects:logbook_assessment_edit",
            workspace_pk=workspace.pk,
        )
    messages.success(request, "Logbook score finalized.")
    return redirect(
        "final_year_projects:logbook_assessment_detail",
        workspace_pk=workspace.pk,
    )
