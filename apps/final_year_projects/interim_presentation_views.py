"""Interim presentation panel workflow views (C6D.1)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.models import StaffProfile

from . import interim_presentation_services as ip_services
from . import permissions as perm
from .forms import FYPInterimAssignmentForm, FYPInterimPanelForm, FYPInterimScheduleForm
from . import document_exports as doc_exports
from .models import (
    FYPInterimPresentationAssignment,
    FYPInterimPresentationAssignmentStatus,
    FYPInterimPresentationPanel,
    FYPInterimPresentationPanelMemberRole,
    FYPInterimPresentationPanelSubmission,
    FYPInterimPresentationSubmissionStatus,
    FYPProjectInterimPresentationAssessmentStatus,
    ProjectCoordinatorLevel,
)
from .views import (
    _get_scoped_cycle_template,
    _get_scoped_workspace,
    _guard_entry,
    _workspace_page_context,
)


def _interim_setup_page_context(*, template, cycle, page_title: str) -> dict:
    return {
        "page_title": page_title,
        "template": template,
        "cycle": cycle,
        "home_url": reverse("final_year_projects:home"),
        "setup_url": reverse(
            "final_year_projects:interim_presentation_setup",
            args=[cycle.pk, template.pk],
        ),
        "specialization_url": reverse(
            "final_year_projects:specialization_dashboard",
            args=[cycle.pk, template.pk],
        ),
    }


def _staff_choices_for_template(template):
    qs = StaffProfile.objects.filter(
        unit=template.unit,
        specialization=template.specialization,
        branch=template.branch,
    ).select_related("user")
    return [
        (sp.user_id, sp.name or sp.user.get_full_name() or sp.user.username)
        for sp in qs.order_by("name", "pk")
    ]


def _level_choices_for_user(user, template):
    if user.is_superuser or perm.user_is_upc_for_template(user, template) or perm.user_is_program_coordinator_for_template(user, template):
        return ProjectCoordinatorLevel.choices
    return [
        (level, label)
        for level, label in ProjectCoordinatorLevel.choices
        if perm.user_is_level_coordinator_for_template_level(user, template, level)
    ]


@login_required
def fyp_interim_presentation_setup(request, cycle_pk: int, template_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    level_choices = _level_choices_for_user(request.user, template)
    if not level_choices:
        return HttpResponseForbidden("You cannot manage interim presentation panels.")
    selected_level = (request.GET.get("level") or level_choices[0][0]).strip()
    if selected_level not in [value for value, _label in level_choices]:
        selected_level = level_choices[0][0]
    can_manage = perm.user_may_manage_interim_panels(request.user, template, selected_level)
    if not can_manage:
        return HttpResponseForbidden("You cannot manage interim presentation panels for this level.")
    panels = list(
        template.interim_presentation_panels.filter(level=selected_level)
        .prefetch_related("members__user")
        .order_by("name", "pk")
    )
    assignments = list(
        FYPInterimPresentationAssignment.objects.filter(
            workspace__template=template,
            workspace__level=selected_level,
        )
        .select_related("workspace", "panel")
        .order_by("-scheduled_date", "-pk")[:50]
    )
    return render(
        request,
        "final_year_projects/interim_presentation_setup.html",
        {
            **_interim_setup_page_context(template=template, cycle=cycle, page_title="Interim presentation setup"),
            "level_choices": level_choices,
            "selected_level": selected_level,
            "panels": panels,
            "assignments": assignments,
            "staff_choices": _staff_choices_for_template(template),
            "panel_create_url": reverse(
                "final_year_projects:interim_panel_create",
                args=[cycle.pk, template.pk],
            ),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_interim_panel_create(request, cycle_pk: int, template_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    level_choices = _level_choices_for_user(request.user, template)
    if not level_choices:
        return HttpResponseForbidden("You cannot manage interim presentation panels.")
    initial_level = (request.GET.get("level") or level_choices[0][0]).strip()
    form = FYPInterimPanelForm(level_choices=level_choices, initial={"level": initial_level})
    if request.method == "POST":
        form = FYPInterimPanelForm(request.POST, level_choices=level_choices)
        if form.is_valid():
            level = form.cleaned_data["level"]
            if not perm.user_may_create_interim_panel(request.user, template, level):
                return HttpResponseForbidden("You cannot create interim presentation panels for this level.")
            try:
                panel = ip_services.create_interim_panel(
                    template=template,
                    level=level,
                    name=form.cleaned_data["name"],
                    user=request.user,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Interim presentation panel created.")
                return redirect(
                    "final_year_projects:interim_panel_edit",
                    panel_pk=panel.pk,
                )
    return render(
        request,
        "final_year_projects/interim_panel_form.html",
        {
            **_interim_setup_page_context(template=template, cycle=cycle, page_title="Create interim panel"),
            "form": form,
            "panel": None,
            "submit_label": "Create panel",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_interim_panel_edit(request, panel_pk: int):
    _guard_entry(request.user)
    panel = get_object_or_404(
        FYPInterimPresentationPanel.objects.select_related("template__unit_cycle"),
        pk=panel_pk,
    )
    template = panel.template
    cycle = template.unit_cycle
    if not perm.user_may_manage_interim_panels(request.user, template, panel.level):
        return HttpResponseForbidden("You cannot edit this interim presentation panel.")
    form = FYPInterimPanelForm(
        initial={"name": panel.name, "level": panel.level},
        level_choices=[(panel.level, panel.get_level_display())],
    )
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "update_panel":
            form = FYPInterimPanelForm(request.POST, level_choices=[(panel.level, panel.get_level_display())])
            if form.is_valid():
                try:
                    ip_services.update_interim_panel(
                        panel=panel,
                        name=form.cleaned_data["name"],
                        user=request.user,
                    )
                except ValueError as exc:
                    messages.error(request, str(exc))
                else:
                    messages.success(request, "Panel updated.")
                    return redirect("final_year_projects:interim_panel_edit", panel_pk=panel.pk)
        elif action == "add_member":
            try:
                ip_services.add_interim_panel_member(
                    panel=panel,
                    user_id=int(request.POST.get("user_id") or 0),
                    role=request.POST.get("role") or FYPInterimPresentationPanelMemberRole.MEMBER,
                    display_order=int(request.POST.get("display_order") or 1),
                    actor=request.user,
                )
            except (ValueError, TypeError) as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Panel member added.")
                return redirect("final_year_projects:interim_panel_edit", panel_pk=panel.pk)
        elif action == "remove_member":
            member_pk = request.POST.get("member_pk")
            member = panel.members.filter(pk=member_pk).first()
            if member is None:
                messages.error(request, "Panel member not found.")
            else:
                try:
                    ip_services.remove_interim_panel_member(member=member, actor=request.user)
                except ValueError as exc:
                    messages.error(request, str(exc))
                else:
                    messages.success(request, "Panel member removed.")
                    return redirect("final_year_projects:interim_panel_edit", panel_pk=panel.pk)
    members = list(panel.members.select_related("user").order_by("display_order", "pk"))
    return render(
        request,
        "final_year_projects/interim_panel_form.html",
        {
            **_interim_setup_page_context(template=template, cycle=cycle, page_title="Edit interim panel"),
            "form": form,
            "panel": panel,
            "members": members,
            "staff_choices": _staff_choices_for_template(template),
            "submit_label": "Save panel",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_interim_assignment_create(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_assign_interim_panel(request.user, workspace):
        return HttpResponseForbidden("You cannot assign interim presentation panels for this workspace.")
    panels = workspace.template.interim_presentation_panels.filter(
        level=workspace.level,
        status__in=("DRAFT", "ACTIVE"),
    ).order_by("name", "pk")
    panel_choices = [(p.pk, p.name) for p in panels]
    form = FYPInterimAssignmentForm(panel_choices=panel_choices)
    if request.method == "POST":
        form = FYPInterimAssignmentForm(request.POST, panel_choices=panel_choices)
        if form.is_valid():
            panel = get_object_or_404(panels, pk=int(form.cleaned_data["panel_id"]))
            try:
                assignment = ip_services.assign_interim_panel_to_workspace(
                    workspace=workspace,
                    panel=panel,
                    scheduled_date=form.cleaned_data["scheduled_date"],
                    start_time=form.cleaned_data["start_time"],
                    end_time=form.cleaned_data.get("end_time"),
                    venue=form.cleaned_data.get("venue") or "",
                    user=request.user,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Interim presentation panel assigned.")
                return redirect(
                    "final_year_projects:interim_assignment_detail",
                    assignment_pk=assignment.pk,
                )
    return render(
        request,
        "final_year_projects/interim_assignment_form.html",
        {
            **_workspace_page_context(workspace=workspace, page_title="Assign interim presentation panel"),
            "form": form,
            "workspace": workspace,
        },
    )


@login_required
def fyp_interim_assignment_detail(request, assignment_pk: int):
    _guard_entry(request.user)
    assignment = get_object_or_404(
        FYPInterimPresentationAssignment.objects.select_related(
            "workspace__template__unit_cycle",
            "workspace__supervisor",
            "panel",
        ),
        pk=assignment_pk,
    )
    if not perm.user_may_view_interim_assignment(request.user, assignment):
        return HttpResponseForbidden("You cannot view this interim presentation assignment.")
    workspace = assignment.workspace
    summary = ip_services.get_interim_assignment_submission_summary(assignment)
    averaged_rows = (
        ip_services.calculate_final_interim_averages(assignment)
        if summary["all_submitted"]
        else []
    )
    merged_comments = (
        ip_services.merge_interim_panel_comments(assignment) if summary["all_submitted"] else ""
    )
    signatures = ip_services.submission_signature_rows(assignment)
    can_issue = perm.user_may_issue_interim_marking_tasks(request.user, assignment)
    can_finalize = perm.user_may_finalize_interim_assignment(request.user, assignment)
    can_schedule = perm.user_may_update_interim_assignment_schedule(request.user, assignment)
    schedule_form = FYPInterimScheduleForm(
        initial={
            "scheduled_date": assignment.scheduled_date,
            "start_time": assignment.start_time,
            "end_time": assignment.end_time,
            "venue": assignment.venue,
        }
    )
    return render(
        request,
        "final_year_projects/interim_assignment_detail.html",
        {
            **_workspace_page_context(workspace=workspace, page_title="Interim presentation assignment"),
            "assignment": assignment,
            "summary": summary,
            "averaged_rows": averaged_rows,
            "merged_comments": merged_comments,
            "signatures": signatures,
            "can_issue": can_issue,
            "can_finalize": can_finalize,
            "can_schedule": can_schedule,
            "schedule_form": schedule_form,
            "issue_tasks_url": reverse(
                "final_year_projects:interim_issue_tasks",
                args=[assignment.pk],
            ),
            "finalize_url": reverse(
                "final_year_projects:interim_finalize_assignment",
                args=[assignment.pk],
            ),
            "workspace_detail_url": reverse(
                "final_year_projects:project_workspace_detail",
                args=[workspace.pk],
            ),
            "plan_pending_note": ip_services.get_workspace_interim_presentation_summary(workspace)[
                "plan_pending_note"
            ],
        },
    )


@login_required
@require_POST
def fyp_interim_issue_tasks(request, assignment_pk: int):
    _guard_entry(request.user)
    assignment = get_object_or_404(FYPInterimPresentationAssignment, pk=assignment_pk)
    try:
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Interim presentation marking tasks issued.")
    return redirect("final_year_projects:interim_assignment_detail", assignment_pk=assignment.pk)


@login_required
@require_http_methods(["GET", "POST"])
def fyp_interim_assignment_schedule(request, assignment_pk: int):
    _guard_entry(request.user)
    assignment = get_object_or_404(FYPInterimPresentationAssignment, pk=assignment_pk)
    if not perm.user_may_update_interim_assignment_schedule(request.user, assignment):
        return HttpResponseForbidden("You cannot update this interim presentation schedule.")
    if request.method == "POST":
        form = FYPInterimScheduleForm(request.POST)
        if form.is_valid():
            try:
                ip_services.update_interim_assignment_schedule(
                    assignment=assignment,
                    scheduled_date=form.cleaned_data["scheduled_date"],
                    start_time=form.cleaned_data["start_time"],
                    end_time=form.cleaned_data.get("end_time"),
                    venue=form.cleaned_data.get("venue") or "",
                    user=request.user,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Interim presentation schedule updated.")
                return redirect(
                    "final_year_projects:interim_assignment_detail",
                    assignment_pk=assignment.pk,
                )
    return redirect("final_year_projects:interim_assignment_detail", assignment_pk=assignment.pk)


@login_required
@require_POST
def fyp_interim_finalize_assignment(request, assignment_pk: int):
    _guard_entry(request.user)
    assignment = get_object_or_404(FYPInterimPresentationAssignment, pk=assignment_pk)
    try:
        ip_services.finalize_interim_assignment(assignment=assignment, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:interim_assignment_detail", assignment_pk=assignment.pk)
    messages.success(request, "Interim presentation marks finalized.")
    return redirect(
        "final_year_projects:interim_presentation_detail",
        workspace_pk=assignment.workspace_id,
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_interim_submission_edit(request, submission_pk: int):
    _guard_entry(request.user)
    submission = get_object_or_404(
        FYPInterimPresentationPanelSubmission.objects.select_related(
            "assignment__workspace__template__unit_cycle",
            "assignment__workspace__supervisor",
            "assignment__panel",
            "panel_member__user",
            "assessor",
        ),
        pk=submission_pk,
    )
    assignment = submission.assignment
    workspace = assignment.workspace
    if not perm.user_may_view_interim_submission(request.user, submission):
        return HttpResponseForbidden("You cannot view this interim presentation submission.")
    if submission.status == FYPInterimPresentationSubmissionStatus.SUBMITTED:
        return render(
            request,
            "final_year_projects/interim_submission_detail.html",
            _submission_page_context(submission=submission, read_only=True),
        )
    can_edit = perm.user_may_edit_interim_submission(request.user, submission)
    marks_enabled = ip_services.interim_marks_entry_enabled(assignment)
    mark_rows = list(
        submission.student_marks.select_related("proposal_student").order_by(
            "student_name_snapshot", "pk"
        )
    )
    if request.method == "POST" and can_edit:
        action = (request.POST.get("action") or "save_draft").strip()
        try:
            if action == "submit":
                ip_services.submit_interim_panel_submission(
                    submission, request.POST, user=request.user
                )
                messages.success(request, "Interim presentation marks submitted.")
                return redirect(
                    "final_year_projects:interim_submission_edit",
                    submission_pk=submission.pk,
                )
            ip_services.save_interim_panel_submission_draft(
                submission, request.POST, user=request.user
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Interim presentation draft saved.")
            return redirect(
                "final_year_projects:interim_submission_edit",
                submission_pk=submission.pk,
            )
    ctx = _submission_page_context(
        submission=submission,
        read_only=not can_edit or not marks_enabled,
        mark_rows=mark_rows,
    )
    ctx["marks_enabled"] = marks_enabled
    ctx["date_gate_message"] = ip_services.MARKS_DATE_GATE_MESSAGE
    ctx["can_submit"] = can_edit and marks_enabled
    return render(request, "final_year_projects/interim_submission_edit.html", ctx)


def _submission_page_context(*, submission, read_only=False, mark_rows=None):
    assignment = submission.assignment
    workspace = assignment.workspace
    template = workspace.template
    panel_member = submission.panel_member
    assessor = submission.assessor or panel_member.user
    role_label = (
        "Panel Head"
        if panel_member.role == FYPInterimPresentationPanelMemberRole.HEAD
        else "Panel Member"
    )
    if mark_rows is None:
        mark_rows = list(
            submission.student_marks.select_related("proposal_student").order_by(
                "student_name_snapshot", "pk"
            )
        )
    supervisor_name = workspace.supervisor_name or (
        workspace.supervisor.get_full_name() if workspace.supervisor else "—"
    )
    return {
        **_workspace_page_context(workspace=workspace, page_title="Interim presentation marks"),
        "submission": submission,
        "assignment": assignment,
        "workspace": workspace,
        "template": template,
        "mark_rows": mark_rows,
        "read_only": read_only,
        "supervisor_name": supervisor_name,
        "panel_name": assignment.panel.name,
        "assessor_name": assessor.get_full_name() if assessor else "—",
        "role_label": role_label,
        "schedule_label": ip_services._schedule_label(assignment),
        "assignment_detail_url": reverse(
            "final_year_projects:interim_assignment_detail",
            args=[assignment.pk],
        ),
    }


@login_required
def fyp_interim_presentation_detail(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_view_interim_presentation_assessment(request.user, workspace):
        return HttpResponseForbidden("You cannot view this interim presentation assessment.")
    summary = ip_services.get_workspace_interim_presentation_summary(workspace)
    assessment = summary.get("assessment")
    assignment = summary.get("assignment")
    mark_rows = []
    if assessment and assessment.status == FYPProjectInterimPresentationAssessmentStatus.FINALIZED:
        mark_rows = list(
            assessment.student_marks.select_related("proposal_student").order_by(
                "student_name_snapshot", "pk"
            )
        )
    can_manage = perm.user_may_assign_interim_panel(request.user, workspace)
    can_view_assignment = assignment and perm.user_may_view_interim_assignment(
        request.user, assignment
    )
    exports_enabled = doc_exports.require_fyp_docx_exports_enabled()
    can_export_interim_presentation_marks = (
        exports_enabled
        and perm.user_may_export_interim_presentation_marks_docx(request.user, workspace)
        and summary.get("status_code") == "FINALIZED"
    )
    return render(
        request,
        "final_year_projects/interim_presentation_detail.html",
        {
            **_workspace_page_context(workspace=workspace, page_title="Interim presentation"),
            "assessment": assessment,
            "summary": summary,
            "mark_rows": mark_rows,
            "assignment": assignment,
            "can_manage": can_manage,
            "can_view_assignment": can_view_assignment,
            "can_export_interim_presentation_marks": can_export_interim_presentation_marks,
            "interim_presentation_marks_export_url": reverse(
                "final_year_projects:interim_presentation_marks_docx_export",
                args=[workspace.pk],
            ),
            "show_interim_presentation_marks_pending_note": (
                exports_enabled
                and perm.user_may_export_interim_presentation_marks_docx(request.user, workspace)
                and summary.get("status_code") != "FINALIZED"
            ),
            "assign_url": reverse(
                "final_year_projects:interim_assignment_create",
                args=[workspace.pk],
            ),
            "assignment_detail_url": (
                reverse("final_year_projects:interim_assignment_detail", args=[assignment.pk])
                if assignment
                else ""
            ),
            "setup_url": reverse(
                "final_year_projects:interim_presentation_setup",
                args=[workspace.unit_cycle_id, workspace.template_id],
            ),
            "interim_presentation_excluded_note": (
                ip_services.INTERIM_PRESENTATION_EXCLUDED_NOTE
                if summary["excluded_from_plan"]
                else ""
            ),
        },
    )
