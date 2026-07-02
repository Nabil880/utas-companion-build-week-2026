"""Final presentation / poster panel workflow views (C6E)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.models import StaffProfile

from . import final_presentation_services as fp_services
from . import permissions as perm
from .forms import (
    FYPFinalAssignmentForm,
    FYPFinalExternalMemberForm,
    FYPFinalPanelForm,
    FYPFinalScheduleForm,
)
from . import document_exports as doc_exports
from .models import (
    FYPFinalPresentationAssignment,
    FYPFinalPresentationAssignmentStatus,
    FYPFinalPresentationPanel,
    FYPFinalPresentationPanelMemberRole,
    FYPFinalPresentationPanelSubmission,
    FYPFinalPresentationSubmissionStatus,
    FYPProjectFinalPresentationAssessmentStatus,
    ProjectCoordinatorLevel,
)
from .views import (
    _get_scoped_cycle_template,
    _get_scoped_workspace,
    _guard_entry,
    _workspace_page_context,
)


def _final_setup_page_context(*, template, cycle, page_title: str) -> dict:
    return {
        "page_title": page_title,
        "template": template,
        "cycle": cycle,
        "home_url": reverse("final_year_projects:home"),
        "setup_url": reverse(
            "final_year_projects:final_presentation_setup",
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


def _submission_role_label(submission) -> str:
    if submission.external_member_id:
        return "External Panel"
    if submission.panel_member.role == FYPFinalPresentationPanelMemberRole.HEAD:
        return "Panel Head"
    return "Panel Member"


def _submission_assessor_name(submission) -> str:
    if submission.assessor_user_id:
        return submission.assessor_user.get_full_name() or submission.assessor_user.username
    return submission.assessor_name_snapshot or "—"


@login_required
def fyp_final_presentation_setup(request, cycle_pk: int, template_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    level_choices = _level_choices_for_user(request.user, template)
    if not level_choices:
        return HttpResponseForbidden("You cannot manage final presentation panels.")
    selected_level = (request.GET.get("level") or level_choices[0][0]).strip()
    if selected_level not in [value for value, _label in level_choices]:
        selected_level = level_choices[0][0]
    if not perm.user_may_manage_final_presentation_panels(request.user, template, selected_level):
        return HttpResponseForbidden("You cannot manage final presentation panels for this level.")
    panels = list(
        template.final_presentation_panels.filter(level=selected_level)
        .prefetch_related("members__user")
        .order_by("name", "pk")
    )
    assignments = list(
        FYPFinalPresentationAssignment.objects.filter(
            workspace__template=template,
            workspace__level=selected_level,
        )
        .select_related("workspace", "panel")
        .order_by("-scheduled_date", "-pk")[:50]
    )
    return render(
        request,
        "final_year_projects/final_presentation_setup.html",
        {
            **_final_setup_page_context(template=template, cycle=cycle, page_title="Final presentation / poster setup"),
            "level_choices": level_choices,
            "selected_level": selected_level,
            "panels": panels,
            "assignments": assignments,
            "panel_create_url": reverse(
                "final_year_projects:final_panel_create",
                args=[cycle.pk, template.pk],
            ),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_final_panel_create(request, cycle_pk: int, template_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    level_choices = _level_choices_for_user(request.user, template)
    if not level_choices:
        return HttpResponseForbidden("You cannot manage final presentation panels.")
    initial_level = (request.GET.get("level") or level_choices[0][0]).strip()
    form = FYPFinalPanelForm(level_choices=level_choices, initial={"level": initial_level})
    if request.method == "POST":
        form = FYPFinalPanelForm(request.POST, level_choices=level_choices)
        if form.is_valid():
            level = form.cleaned_data["level"]
            if not perm.user_may_create_final_presentation_panel(request.user, template, level):
                return HttpResponseForbidden("You cannot create final presentation panels for this level.")
            try:
                panel = fp_services.create_final_presentation_panel(
                    template=template,
                    level=level,
                    name=form.cleaned_data["name"],
                    user=request.user,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Final presentation panel created.")
                return redirect("final_year_projects:final_panel_edit", panel_pk=panel.pk)
    return render(
        request,
        "final_year_projects/final_panel_form.html",
        {
            **_final_setup_page_context(template=template, cycle=cycle, page_title="Create final presentation panel"),
            "form": form,
            "panel": None,
            "submit_label": "Create panel",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_final_panel_edit(request, panel_pk: int):
    _guard_entry(request.user)
    panel = get_object_or_404(
        FYPFinalPresentationPanel.objects.select_related("template__unit_cycle"),
        pk=panel_pk,
    )
    template = panel.template
    cycle = template.unit_cycle
    if not perm.user_may_manage_final_presentation_panels(request.user, template, panel.level):
        return HttpResponseForbidden("You cannot edit this final presentation panel.")
    form = FYPFinalPanelForm(
        initial={"name": panel.name, "level": panel.level},
        level_choices=[(panel.level, panel.get_level_display())],
    )
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "update_panel":
            form = FYPFinalPanelForm(request.POST, level_choices=[(panel.level, panel.get_level_display())])
            if form.is_valid():
                try:
                    fp_services.update_final_presentation_panel(
                        panel=panel,
                        name=form.cleaned_data["name"],
                        user=request.user,
                    )
                except ValueError as exc:
                    messages.error(request, str(exc))
                else:
                    messages.success(request, "Panel updated.")
                    return redirect("final_year_projects:final_panel_edit", panel_pk=panel.pk)
        elif action == "add_member":
            try:
                fp_services.add_final_presentation_panel_member(
                    panel=panel,
                    user_id=int(request.POST.get("user_id") or 0),
                    role=request.POST.get("role") or FYPFinalPresentationPanelMemberRole.MEMBER,
                    display_order=int(request.POST.get("display_order") or 1),
                    actor=request.user,
                )
            except (ValueError, TypeError) as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Panel member added.")
                return redirect("final_year_projects:final_panel_edit", panel_pk=panel.pk)
        elif action == "remove_member":
            member_pk = request.POST.get("member_pk")
            member = panel.members.filter(pk=member_pk).first()
            if member is None:
                messages.error(request, "Panel member not found.")
            else:
                try:
                    fp_services.remove_final_presentation_panel_member(member=member, actor=request.user)
                except ValueError as exc:
                    messages.error(request, str(exc))
                else:
                    messages.success(request, "Panel member removed.")
                    return redirect("final_year_projects:final_panel_edit", panel_pk=panel.pk)
    members = list(panel.members.select_related("user").order_by("display_order", "pk"))
    return render(
        request,
        "final_year_projects/final_panel_form.html",
        {
            **_final_setup_page_context(template=template, cycle=cycle, page_title="Edit final presentation panel"),
            "form": form,
            "panel": panel,
            "members": members,
            "staff_choices": _staff_choices_for_template(template),
            "submit_label": "Save panel",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_final_assignment_create(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_assign_final_presentation_panel(request.user, workspace):
        return HttpResponseForbidden("You cannot assign final presentation panels for this workspace.")
    panels = workspace.template.final_presentation_panels.filter(
        level=workspace.level,
        status__in=("DRAFT", "ACTIVE"),
    ).order_by("name", "pk")
    panel_choices = [(p.pk, p.name) for p in panels]
    form = FYPFinalAssignmentForm(panel_choices=panel_choices)
    if request.method == "POST":
        form = FYPFinalAssignmentForm(request.POST, panel_choices=panel_choices)
        if form.is_valid():
            panel = get_object_or_404(panels, pk=int(form.cleaned_data["panel_id"]))
            try:
                assignment = fp_services.assign_final_presentation_panel_to_workspace(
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
                messages.success(request, "Final presentation panel assigned.")
                return redirect(
                    "final_year_projects:final_assignment_detail",
                    assignment_pk=assignment.pk,
                )
    return render(
        request,
        "final_year_projects/final_assignment_form.html",
        {
            **_workspace_page_context(workspace=workspace, page_title="Assign final presentation panel"),
            "form": form,
            "workspace": workspace,
        },
    )


@login_required
def fyp_final_assignment_detail(request, assignment_pk: int):
    _guard_entry(request.user)
    assignment = get_object_or_404(
        FYPFinalPresentationAssignment.objects.select_related(
            "workspace__template__unit_cycle",
            "workspace__supervisor",
            "panel",
        ).prefetch_related("external_members"),
        pk=assignment_pk,
    )
    if not perm.user_may_view_final_presentation_assignment(request.user, assignment):
        return HttpResponseForbidden("You cannot view this final presentation assignment.")
    workspace = assignment.workspace
    summary = fp_services.get_final_assignment_submission_summary(assignment)
    averaged_rows = (
        fp_services.calculate_final_presentation_averages(assignment)
        if summary["all_submitted"]
        else []
    )
    merged_comments = (
        fp_services.merge_final_presentation_panel_comments(assignment) if summary["all_submitted"] else ""
    )
    signatures = fp_services.submission_signature_rows(assignment)
    signature_map = (
        fp_services.get_final_presentation_signature_map(assignment) if summary["all_submitted"] else {}
    )
    can_issue = perm.user_may_issue_final_presentation_marking_tasks(request.user, assignment)
    can_finalize = perm.user_may_finalize_final_presentation_assignment(request.user, assignment)
    can_schedule = perm.user_may_update_final_presentation_assignment_schedule(request.user, assignment)
    can_external = perm.user_may_add_external_final_panel_member(request.user, assignment)
    schedule_form = FYPFinalScheduleForm(
        initial={
            "scheduled_date": assignment.scheduled_date,
            "start_time": assignment.start_time,
            "end_time": assignment.end_time,
            "venue": assignment.venue,
        }
    )
    external_form = FYPFinalExternalMemberForm()
    external_member = assignment.external_members.filter(is_active=True).first()
    external_link = request.session.pop("fyp_final_external_link", None)
    return render(
        request,
        "final_year_projects/final_assignment_detail.html",
        {
            **_workspace_page_context(workspace=workspace, page_title="Final presentation assignment"),
            "assignment": assignment,
            "summary": summary,
            "averaged_rows": averaged_rows,
            "merged_comments": merged_comments,
            "signatures": signatures,
            "signature_map": signature_map,
            "can_issue": can_issue,
            "can_finalize": can_finalize,
            "can_schedule": can_schedule,
            "can_external": can_external,
            "schedule_form": schedule_form,
            "external_form": external_form,
            "external_member": external_member,
            "external_link": external_link,
            "issue_tasks_url": reverse(
                "final_year_projects:final_issue_tasks",
                args=[assignment.pk],
            ),
            "finalize_url": reverse(
                "final_year_projects:final_finalize_assignment",
                args=[assignment.pk],
            ),
            "workspace_detail_url": reverse(
                "final_year_projects:project_workspace_detail",
                args=[workspace.pk],
            ),
            "plan_pending_note": fp_services.get_workspace_final_presentation_summary(workspace)[
                "plan_pending_note"
            ],
        },
    )


@login_required
@require_POST
def fyp_final_add_external_member(request, assignment_pk: int):
    _guard_entry(request.user)
    assignment = get_object_or_404(FYPFinalPresentationAssignment, pk=assignment_pk)
    form = FYPFinalExternalMemberForm(request.POST)
    if form.is_valid():
        try:
            _external_member, token_result = fp_services.add_external_final_panel_member(
                assignment=assignment,
                name=form.cleaned_data["name"],
                affiliation=form.cleaned_data.get("affiliation") or "",
                email=form.cleaned_data.get("email") or "",
                display_order=form.cleaned_data.get("display_order") or 1,
                user=request.user,
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            request.session["fyp_final_external_link"] = request.build_absolute_uri(token_result.public_path)
            messages.success(request, "External panel member added. Copy the secure link below.")
    else:
        messages.error(request, "Please correct the external member form.")
    return redirect("final_year_projects:final_assignment_detail", assignment_pk=assignment.pk)


@login_required
@require_POST
def fyp_final_regenerate_external_link(request, external_member_pk: int):
    _guard_entry(request.user)
    from .models import FYPFinalPresentationExternalPanelMember

    external_member = get_object_or_404(FYPFinalPresentationExternalPanelMember, pk=external_member_pk)
    try:
        token_result = fp_services.regenerate_external_final_panel_link(
            external_member=external_member,
            user=request.user,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        request.session["fyp_final_external_link"] = request.build_absolute_uri(token_result.public_path)
        messages.success(request, "External link regenerated. Copy the new secure link below.")
    return redirect(
        "final_year_projects:final_assignment_detail",
        assignment_pk=external_member.assignment_id,
    )


@login_required
@require_POST
def fyp_final_revoke_external_link(request, external_member_pk: int):
    _guard_entry(request.user)
    from .models import FYPFinalPresentationExternalPanelMember

    external_member = get_object_or_404(FYPFinalPresentationExternalPanelMember, pk=external_member_pk)
    try:
        fp_services.revoke_external_final_panel_link(external_member=external_member, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "External link revoked.")
    return redirect(
        "final_year_projects:final_assignment_detail",
        assignment_pk=external_member.assignment_id,
    )


@login_required
@require_POST
def fyp_final_issue_tasks(request, assignment_pk: int):
    _guard_entry(request.user)
    assignment = get_object_or_404(FYPFinalPresentationAssignment, pk=assignment_pk)
    try:
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Final presentation marking tasks issued.")
    return redirect("final_year_projects:final_assignment_detail", assignment_pk=assignment.pk)


@login_required
@require_http_methods(["GET", "POST"])
def fyp_final_assignment_schedule(request, assignment_pk: int):
    _guard_entry(request.user)
    assignment = get_object_or_404(FYPFinalPresentationAssignment, pk=assignment_pk)
    if not perm.user_may_update_final_presentation_assignment_schedule(request.user, assignment):
        return HttpResponseForbidden("You cannot update this final presentation schedule.")
    if request.method == "POST":
        form = FYPFinalScheduleForm(request.POST)
        if form.is_valid():
            try:
                fp_services.update_final_presentation_assignment_schedule(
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
                messages.success(request, "Final presentation schedule updated.")
                return redirect(
                    "final_year_projects:final_assignment_detail",
                    assignment_pk=assignment.pk,
                )
    return redirect("final_year_projects:final_assignment_detail", assignment_pk=assignment.pk)


@login_required
@require_POST
def fyp_final_finalize_assignment(request, assignment_pk: int):
    _guard_entry(request.user)
    assignment = get_object_or_404(FYPFinalPresentationAssignment, pk=assignment_pk)
    try:
        fp_services.finalize_final_presentation_assignment(assignment=assignment, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:final_assignment_detail", assignment_pk=assignment.pk)
    messages.success(request, "Final presentation marks finalized.")
    return redirect(
        "final_year_projects:final_presentation_detail",
        workspace_pk=assignment.workspace_id,
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_final_submission_edit(request, submission_pk: int):
    _guard_entry(request.user)
    submission = get_object_or_404(
        FYPFinalPresentationPanelSubmission.objects.select_related(
            "assignment__workspace__template__unit_cycle",
            "assignment__workspace__supervisor",
            "assignment__panel",
            "panel_member__user",
            "assessor_user",
            "external_member",
        ),
        pk=submission_pk,
    )
    if not perm.user_may_view_final_presentation_submission(request.user, submission):
        return HttpResponseForbidden("You cannot view this final presentation submission.")
    if submission.status == FYPFinalPresentationSubmissionStatus.SUBMITTED:
        return render(
            request,
            "final_year_projects/final_submission_detail.html",
            _submission_page_context(submission=submission, read_only=True),
        )
    can_edit = perm.user_may_edit_final_presentation_submission(request.user, submission)
    marks_enabled = fp_services.final_marks_entry_enabled(submission.assignment)
    mark_rows = list(
        submission.student_marks.select_related("proposal_student").order_by(
            "student_name_snapshot", "pk"
        )
    )
    if request.method == "POST" and can_edit and marks_enabled:
        action = (request.POST.get("action") or "save_draft").strip()
        try:
            if action == "submit":
                fp_services.submit_final_panel_submission(
                    submission, request.POST, user=request.user
                )
                messages.success(request, "Final presentation marks submitted.")
                return redirect(
                    "final_year_projects:final_submission_edit",
                    submission_pk=submission.pk,
                )
            fp_services.save_final_panel_submission_draft(
                submission, request.POST, user=request.user
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Final presentation draft saved.")
            return redirect(
                "final_year_projects:final_submission_edit",
                submission_pk=submission.pk,
            )
    ctx = _submission_page_context(
        submission=submission,
        read_only=not can_edit or not marks_enabled,
        mark_rows=mark_rows,
    )
    ctx["marks_enabled"] = marks_enabled
    ctx["date_gate_message"] = fp_services.MARKS_DATE_GATE_MESSAGE
    ctx["can_submit"] = can_edit and marks_enabled
    return render(request, "final_year_projects/final_submission_edit.html", ctx)


def _submission_page_context(*, submission, read_only=False, mark_rows=None, external=False):
    assignment = submission.assignment
    workspace = assignment.workspace
    template = workspace.template
    if mark_rows is None:
        mark_rows = list(
            submission.student_marks.select_related("proposal_student").order_by(
                "student_name_snapshot", "pk"
            )
        )
    supervisor_name = workspace.supervisor_name or (
        workspace.supervisor.get_full_name() if workspace.supervisor else "—"
    )
    ctx = {
        "submission": submission,
        "assignment": assignment,
        "workspace": workspace,
        "template": template,
        "mark_rows": mark_rows,
        "read_only": read_only,
        "supervisor_name": supervisor_name,
        "panel_name": assignment.panel.name,
        "assessor_name": _submission_assessor_name(submission),
        "role_label": _submission_role_label(submission),
        "schedule_label": fp_services._schedule_label(assignment),
        "external_page": external,
    }
    if not external:
        ctx.update(
            _workspace_page_context(workspace=workspace, page_title="Final presentation / poster marks")
        )
        ctx["assignment_detail_url"] = reverse(
            "final_year_projects:final_assignment_detail",
            args=[assignment.pk],
        )
    return ctx


@require_http_methods(["GET", "POST"])
def fyp_external_final_presentation(request, token: str):
    try:
        external_member = fp_services.validate_external_final_panel_access_token(token)
        submission = fp_services.get_external_submission_from_token(token)
    except ValueError:
        return render(
            request,
            "final_year_projects/external_final_presentation_error.html",
            {"message": fp_services.EXTERNAL_TOKEN_INVALID_MESSAGE},
            status=403,
        )
    assignment = submission.assignment
    workspace = assignment.workspace
    if submission.status == FYPFinalPresentationSubmissionStatus.SUBMITTED:
        return render(
            request,
            "final_year_projects/external_final_submission.html",
            _submission_page_context(submission=submission, read_only=True, external=True),
        )
    can_edit = fp_services._can_edit_submission(submission, external_member=external_member)
    marks_enabled = fp_services.final_marks_entry_enabled(assignment)
    mark_rows = list(
        submission.student_marks.select_related("proposal_student").order_by(
            "student_name_snapshot", "pk"
        )
    )
    if request.method == "POST" and can_edit and marks_enabled:
        action = (request.POST.get("action") or "save_draft").strip()
        try:
            if action == "submit":
                fp_services.submit_final_panel_submission(
                    submission, request.POST, external_member=external_member
                )
                messages.success(request, "Final presentation marks submitted.")
                return redirect(
                    "final_year_projects:external_final_presentation",
                    token=token,
                )
            fp_services.save_final_panel_submission_draft(
                submission, request.POST, external_member=external_member
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Draft saved.")
            return redirect(
                "final_year_projects:external_final_presentation",
                token=token,
            )
    ctx = _submission_page_context(
        submission=submission,
        read_only=not can_edit or not marks_enabled,
        mark_rows=mark_rows,
        external=True,
    )
    ctx["marks_enabled"] = marks_enabled
    ctx["date_gate_message"] = fp_services.MARKS_DATE_GATE_MESSAGE
    ctx["can_submit"] = can_edit and marks_enabled
    ctx["page_title"] = "Final presentation / poster marks"
    ctx["group_number"] = ""
    return render(request, "final_year_projects/external_final_submission.html", ctx)


@login_required
def fyp_final_presentation_detail(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_view_final_presentation_assessment(request.user, workspace):
        return HttpResponseForbidden("You cannot view this final presentation assessment.")
    summary = fp_services.get_workspace_final_presentation_summary(workspace)
    assessment = summary.get("assessment")
    assignment = summary.get("assignment")
    mark_rows = []
    if assessment and assessment.status == FYPProjectFinalPresentationAssessmentStatus.FINALIZED:
        mark_rows = list(
            assessment.student_marks.select_related("proposal_student").order_by(
                "student_name_snapshot", "pk"
            )
        )
    can_manage = perm.user_may_assign_final_presentation_panel(request.user, workspace)
    can_view_assignment = assignment and perm.user_may_view_final_presentation_assignment(
        request.user, assignment
    )
    exports_enabled = doc_exports.require_fyp_docx_exports_enabled()
    can_export_final_presentation_poster_marks = (
        exports_enabled
        and perm.user_may_export_final_presentation_poster_marks_docx(request.user, workspace)
        and summary.get("status_code") == "FINALIZED"
    )
    return render(
        request,
        "final_year_projects/final_presentation_detail.html",
        {
            **_workspace_page_context(workspace=workspace, page_title="Final presentation / poster"),
            "assessment": assessment,
            "summary": summary,
            "mark_rows": mark_rows,
            "assignment": assignment,
            "can_manage": can_manage,
            "can_view_assignment": can_view_assignment,
            "can_export_final_presentation_poster_marks": can_export_final_presentation_poster_marks,
            "final_presentation_poster_marks_export_url": reverse(
                "final_year_projects:final_presentation_poster_marks_docx_export",
                args=[workspace.pk],
            ),
            "show_final_presentation_poster_marks_pending_note": (
                exports_enabled
                and perm.user_may_export_final_presentation_poster_marks_docx(
                    request.user, workspace
                )
                and summary.get("status_code") != "FINALIZED"
            ),
            "assign_url": reverse(
                "final_year_projects:final_assignment_create",
                args=[workspace.pk],
            ),
            "assignment_detail_url": (
                reverse("final_year_projects:final_assignment_detail", args=[assignment.pk])
                if assignment
                else ""
            ),
            "setup_url": reverse(
                "final_year_projects:final_presentation_setup",
                args=[workspace.unit_cycle_id, workspace.template_id],
            ),
            "final_presentation_excluded_note": (
                fp_services.FINAL_PRESENTATION_EXCLUDED_NOTE
                if summary["excluded_from_plan"]
                else ""
            ),
        },
    )
