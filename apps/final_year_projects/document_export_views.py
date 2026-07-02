"""FYP workspace DOCX export HTTP views (C6J1+).

Kept separate from views.py so document_exports.py changes reload a small module
instead of the full FYP views module during runserver autoreload.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect

from .audit import log_fyp
from . import document_exports as doc_exports
from .document_contexts import EXPORT_MODE_FINALIZED, EXPORT_MODE_WORKING_COPY
from . import permissions as perm
from .models import (
    FYPProjectFinalPresentationAssessmentStatus,
    FYPProjectInterimPresentationAssessmentStatus,
    FYPProjectLogbookEntry,
    FYPProjectLogbookEntryStatus,
    FYPProjectReportReviewStatus,
    FYPProjectSupervisorAssessmentStatus,
    FYPProjectWorkspace,
)
from .view_helpers import _get_scoped_workspace, _guard_entry


def _docx_response(data: bytes, filename: str) -> HttpResponse:
    resp = HttpResponse(
        data,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def _zip_response(data: bytes, filename: str) -> HttpResponse:
    resp = HttpResponse(data, content_type="application/zip")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def _log_working_copy_export(
    request,
    *,
    entity_type: str,
    entity_pk: int,
    workspace_pk: int,
    template_name: str,
    export_type: str,
    source_status: str,
) -> None:
    log_fyp(
        request.user,
        "FYP_WORKING_COPY_DOCX_EXPORTED",
        entity_type,
        entity_pk,
        after={
            "workspace_id": workspace_pk,
            "template_name": template_name,
            "export_type": export_type,
            "source_status": source_status,
        },
    )


@login_required
def supervisor_mark_list_docx_export(request, workspace_pk: int):
    _guard_entry(request.user)
    if not doc_exports.require_fyp_docx_exports_enabled():
        raise Http404("Not found")
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied

    assessment = getattr(workspace, "supervisor_assessment", None)
    mode = None
    if (
        assessment is not None
        and assessment.status == FYPProjectSupervisorAssessmentStatus.FINALIZED
        and perm.user_may_export_supervisor_mark_list_docx(request.user, workspace)
    ):
        mode = EXPORT_MODE_FINALIZED
    elif (
        assessment is not None
        and perm.user_may_export_working_copy_fyp_docx(request.user, workspace)
    ):
        mode = EXPORT_MODE_WORKING_COPY
    elif not perm.user_may_export_supervisor_mark_list_docx(request.user, workspace):
        return HttpResponseForbidden("You cannot export this Supervisor Mark List.")
    else:
        messages.error(
            request,
            "Supervisor Mark List is available only after supervisor assessment is finalized.",
        )
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)

    try:
        data, filename = doc_exports.build_supervisor_mark_list_docx_bytes(workspace, mode=mode)
    except FileNotFoundError:
        messages.error(
            request,
            "The Supervisor Mark List Word template is not installed on the server. "
            "Place supervisor_mark_list_template.docx under media/fyp_templates/.",
        )
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)

    if mode == EXPORT_MODE_FINALIZED:
        log_fyp(
            request.user,
            "FYP_SUPERVISOR_MARK_LIST_DOCX_EXPORTED",
            "FYPProjectWorkspace",
            workspace.pk,
            after={
                "workspace_id": workspace.pk,
                "template_name": doc_exports.SUPERVISOR_MARK_LIST_TEMPLATE,
                "export_type": doc_exports.SUPERVISOR_MARK_LIST_EXPORT_TYPE,
            },
        )
    else:
        _log_working_copy_export(
            request,
            entity_type="FYPProjectWorkspace",
            entity_pk=workspace.pk,
            workspace_pk=workspace.pk,
            template_name=doc_exports.SUPERVISOR_MARK_LIST_TEMPLATE,
            export_type=doc_exports.SUPERVISOR_MARK_LIST_EXPORT_TYPE,
            source_status=assessment.status if assessment else "missing",
        )
    return _docx_response(data, filename)


@login_required
def interim_presentation_marks_docx_export(request, workspace_pk: int):
    _guard_entry(request.user)
    if not doc_exports.require_fyp_docx_exports_enabled():
        raise Http404("Not found")
    workspace = get_object_or_404(
        FYPProjectWorkspace.objects.select_related(
            "proposal",
            "template",
            "unit_cycle",
            "supervisor",
        ),
        pk=workspace_pk,
    )

    assessment = getattr(workspace, "interim_presentation_assessment", None)
    mode = None
    if (
        assessment is not None
        and assessment.status == FYPProjectInterimPresentationAssessmentStatus.FINALIZED
        and perm.user_may_export_interim_presentation_marks_docx(request.user, workspace)
    ):
        mode = EXPORT_MODE_FINALIZED
    elif perm.user_may_export_working_copy_fyp_docx(request.user, workspace):
        if workspace.interim_presentation_assignments.exists():
            mode = EXPORT_MODE_WORKING_COPY
    if mode is None:
        if not perm.user_may_export_interim_presentation_marks_docx(request.user, workspace):
            return HttpResponseForbidden(
                "You cannot export this Interim Presentation Marks document."
            )
        messages.error(
            request,
            "Interim Presentation Marks are available only after interim marks are finalized.",
        )
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)

    try:
        data, filename = doc_exports.build_interim_presentation_marks_docx_bytes(
            workspace, mode=mode
        )
    except FileNotFoundError:
        messages.error(
            request,
            "The Interim Presentation Marks Word template is not installed on the server. "
            "Place interim_presentation_marks_template.docx under media/fyp_templates/.",
        )
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)

    if mode == EXPORT_MODE_FINALIZED:
        log_fyp(
            request.user,
            "FYP_INTERIM_PRESENTATION_MARKS_DOCX_EXPORTED",
            "FYPProjectWorkspace",
            workspace.pk,
            after={
                "workspace_id": workspace.pk,
                "template_name": doc_exports.INTERIM_PRESENTATION_MARKS_TEMPLATE,
                "export_type": doc_exports.INTERIM_PRESENTATION_MARKS_EXPORT_TYPE,
            },
        )
    else:
        _log_working_copy_export(
            request,
            entity_type="FYPProjectWorkspace",
            entity_pk=workspace.pk,
            workspace_pk=workspace.pk,
            template_name=doc_exports.INTERIM_PRESENTATION_MARKS_TEMPLATE,
            export_type=doc_exports.INTERIM_PRESENTATION_MARKS_EXPORT_TYPE,
            source_status=assessment.status if assessment else "draft",
        )
    return _docx_response(data, filename)


@login_required
def final_presentation_poster_marks_docx_export(request, workspace_pk: int):
    _guard_entry(request.user)
    if not doc_exports.require_fyp_docx_exports_enabled():
        raise Http404("Not found")
    workspace = get_object_or_404(
        FYPProjectWorkspace.objects.select_related(
            "proposal",
            "template",
            "unit_cycle",
            "supervisor",
        ),
        pk=workspace_pk,
    )

    assessment = getattr(workspace, "final_presentation_assessment", None)
    mode = None
    if (
        assessment is not None
        and assessment.status == FYPProjectFinalPresentationAssessmentStatus.FINALIZED
        and perm.user_may_export_final_presentation_poster_marks_docx(request.user, workspace)
    ):
        mode = EXPORT_MODE_FINALIZED
    elif perm.user_may_export_working_copy_fyp_docx(request.user, workspace):
        if workspace.final_presentation_assignments.exists():
            mode = EXPORT_MODE_WORKING_COPY
    if mode is None:
        if not perm.user_may_export_final_presentation_poster_marks_docx(request.user, workspace):
            return HttpResponseForbidden(
                "You cannot export this Final Presentation / Poster Marks document."
            )
        messages.error(
            request,
            "Final Presentation / Poster Marks are available only after final "
            "presentation marks are finalized.",
        )
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)

    try:
        data, filename = doc_exports.build_final_presentation_poster_marks_docx_bytes(
            workspace, mode=mode
        )
    except FileNotFoundError:
        messages.error(
            request,
            "The Final Presentation / Poster Marks Word template is not installed on the server. "
            "Place final_presentation_poster_marks_template.docx under media/fyp_templates/.",
        )
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)

    if mode == EXPORT_MODE_FINALIZED:
        log_fyp(
            request.user,
            "FYP_FINAL_PRESENTATION_POSTER_MARKS_DOCX_EXPORTED",
            "FYPProjectWorkspace",
            workspace.pk,
            after={
                "workspace_id": workspace.pk,
                "template_name": doc_exports.FINAL_PRESENTATION_POSTER_MARKS_TEMPLATE,
                "export_type": doc_exports.FINAL_PRESENTATION_POSTER_MARKS_EXPORT_TYPE,
            },
        )
    else:
        _log_working_copy_export(
            request,
            entity_type="FYPProjectWorkspace",
            entity_pk=workspace.pk,
            workspace_pk=workspace.pk,
            template_name=doc_exports.FINAL_PRESENTATION_POSTER_MARKS_TEMPLATE,
            export_type=doc_exports.FINAL_PRESENTATION_POSTER_MARKS_EXPORT_TYPE,
            source_status=assessment.status if assessment else "draft",
        )
    return _docx_response(data, filename)


@login_required
def report_review_committee_marks_docx_export(request, workspace_pk: int):
    _guard_entry(request.user)
    if not doc_exports.require_fyp_docx_exports_enabled():
        raise Http404("Not found")
    workspace = get_object_or_404(
        FYPProjectWorkspace.objects.select_related(
            "proposal",
            "template",
            "unit_cycle",
            "supervisor",
            "report_review",
        ),
        pk=workspace_pk,
    )

    report_review = getattr(workspace, "report_review", None)
    mode = None
    if (
        report_review is not None
        and report_review.status == FYPProjectReportReviewStatus.FINALIZED
        and perm.user_may_export_report_review_committee_marks_docx(request.user, workspace)
    ):
        mode = EXPORT_MODE_FINALIZED
    elif report_review is not None and perm.user_may_export_working_copy_fyp_docx(
        request.user, workspace
    ):
        mode = EXPORT_MODE_WORKING_COPY
    if mode is None:
        if not perm.user_may_export_report_review_committee_marks_docx(request.user, workspace):
            return HttpResponseForbidden(
                "You cannot export this Report Review Committee Marks document."
            )
        messages.error(
            request,
            "Report Review Marks are available only after Reviewer 2 finalizes the report review.",
        )
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)

    try:
        data, filename = doc_exports.build_report_review_committee_marks_docx_bytes(
            workspace, mode=mode
        )
    except FileNotFoundError:
        messages.error(
            request,
            "The Report Review Committee Marks Word template is not installed on the server. "
            "Place report_review_committee_marks_template.docx under media/fyp_templates/.",
        )
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)

    if mode == EXPORT_MODE_FINALIZED:
        log_fyp(
            request.user,
            "FYP_REPORT_REVIEW_MARKS_DOCX_EXPORTED",
            "FYPProjectWorkspace",
            workspace.pk,
            after={
                "workspace_id": workspace.pk,
                "template_name": doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_TEMPLATE,
                "export_type": doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_EXPORT_TYPE,
            },
        )
    else:
        _log_working_copy_export(
            request,
            entity_type="FYPProjectWorkspace",
            entity_pk=workspace.pk,
            workspace_pk=workspace.pk,
            template_name=doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_TEMPLATE,
            export_type=doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_EXPORT_TYPE,
            source_status=report_review.status if report_review else "missing",
        )
    return _docx_response(data, filename)


@login_required
def project_group_logbook_entry_docx_export(request, entry_pk: int):
    _guard_entry(request.user)
    if not doc_exports.require_fyp_docx_exports_enabled():
        raise Http404("Not found")
    entry = get_object_or_404(
        FYPProjectLogbookEntry.objects.select_related(
            "workspace__proposal",
            "workspace__template",
            "workspace__unit_cycle",
            "workspace__supervisor",
            "reviewed_by",
            "created_by",
        ),
        pk=entry_pk,
    )

    mode = None
    if entry.status == FYPProjectLogbookEntryStatus.REVIEWED:
        if perm.user_may_export_project_group_logbook_entry_docx(request.user, entry):
            mode = EXPORT_MODE_FINALIZED
    elif perm.user_may_export_working_copy_fyp_docx(request.user, entry.workspace):
        mode = EXPORT_MODE_WORKING_COPY

    if mode is None:
        if not perm.user_may_export_project_group_logbook_entry_docx(request.user, entry):
            return HttpResponseForbidden(
                "You cannot export this Project Group Logbook document."
            )
        messages.error(
            request,
            "Project Group Logbook will be available after this logbook entry is finalized.",
        )
        return redirect("final_year_projects:logbook_entry_detail", entry_pk=entry.pk)

    try:
        data, filename = doc_exports.build_project_group_logbook_entry_docx_bytes(
            entry, mode=mode
        )
    except FileNotFoundError:
        messages.error(
            request,
            "The Project Group Logbook Word template is not installed on the server. "
            "Place fyp_project_group_logbook_template.docx under media/fyp_templates/.",
        )
        return redirect("final_year_projects:logbook_entry_detail", entry_pk=entry.pk)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:logbook_entry_detail", entry_pk=entry.pk)

    if mode == EXPORT_MODE_FINALIZED:
        log_fyp(
            request.user,
            "FYP_PROJECT_GROUP_LOGBOOK_DOCX_EXPORTED",
            "FYPProjectLogbookEntry",
            entry.pk,
            after={
                "workspace_id": entry.workspace_id,
                "logbook_entry_id": entry.pk,
                "entry_no": entry.entry_no,
                "template_name": doc_exports.PROJECT_GROUP_LOGBOOK_TEMPLATE,
                "export_type": doc_exports.PROJECT_GROUP_LOGBOOK_EXPORT_TYPE,
            },
        )
    else:
        _log_working_copy_export(
            request,
            entity_type="FYPProjectLogbookEntry",
            entity_pk=entry.pk,
            workspace_pk=entry.workspace_id,
            template_name=doc_exports.PROJECT_GROUP_LOGBOOK_TEMPLATE,
            export_type=doc_exports.PROJECT_GROUP_LOGBOOK_EXPORT_TYPE,
            source_status=entry.status,
        )
    return _docx_response(data, filename)


@login_required
def bulk_workspace_fyp_docx_export(request, workspace_pk: int):
    _guard_entry(request.user)
    if not doc_exports.require_fyp_docx_exports_enabled():
        raise Http404("Not found")
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_export_bulk_workspace_fyp_docx(request.user, workspace):
        return HttpResponseForbidden("You cannot download the workspace DOCX bundle.")

    try:
        result = doc_exports.build_workspace_bulk_docx_zip_bytes(workspace, request.user)
    except FileNotFoundError:
        messages.error(
            request,
            "One or more FYP Word templates are not installed on the server.",
        )
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)

    export_types = []
    for name in result.included_filenames:
        if "Supervisor_Mark_List" in name:
            export_types.append(doc_exports.SUPERVISOR_MARK_LIST_EXPORT_TYPE)
        elif "Interim_Presentation" in name:
            export_types.append(doc_exports.INTERIM_PRESENTATION_MARKS_EXPORT_TYPE)
        elif "Final_Presentation" in name:
            export_types.append(doc_exports.FINAL_PRESENTATION_POSTER_MARKS_EXPORT_TYPE)
        elif "Report_Review" in name:
            export_types.append(doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_EXPORT_TYPE)
        elif "Project_Group_Logbook" in name:
            export_types.append(doc_exports.PROJECT_GROUP_LOGBOOK_EXPORT_TYPE)

    filename = doc_exports.workspace_bulk_docx_export_filename(workspace)
    log_fyp(
        request.user,
        "FYP_WORKSPACE_BULK_DOCX_EXPORTED",
        "FYPProjectWorkspace",
        workspace.pk,
        after={
            "workspace_id": workspace.pk,
            "export_type": doc_exports.WORKSPACE_BULK_DOCX_EXPORT_TYPE,
            "included_count": len(result.included_filenames),
            "included_types": sorted(set(export_types)),
        },
    )
    return _zip_response(result.zip_bytes, filename)
