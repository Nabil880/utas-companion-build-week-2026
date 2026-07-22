from __future__ import annotations

from datetime import datetime, time

from django.utils import timezone

from apps.workflows.models import Task, WorkflowInstance

from apps.accounts.models import StaffProfile

from .models import (
    FYPTemplate,
    FYPTemplatePanelMember,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    FYPProposal,
)
from .org import units_equivalent


TASK_SUPERVISOR = "FYP_SUPERVISOR_PROPOSALS"
TASK_PANEL = "FYP_PANEL_REVIEW_PROPOSAL"
TASK_SUPERVISOR_REVISION = "FYP_SUPERVISOR_PROPOSAL_REVISION"
TASK_COORDINATOR_DECISION = "FYP_COORDINATOR_PROPOSAL_DECISION"
# Phase 4: one active task per eligible HoU user for the same template workflow (see ensure_hou_approval_tasks_for_template).
TASK_HOU = "FYP_HOU_APPROVAL"
# H2C: PC/UPC task when HoU returns an individual proposal in the package.
TASK_HOU_PROPOSAL_RETURNED = "FYP_HOU_PROPOSAL_RETURNED"


def _supervisor_task_matches_assignment(task: Task, assignment: FYPSupervisorAssignment) -> bool:
    payload = task.payload or {}
    aid = payload.get("fyp_supervisor_assignment_id")
    if aid:
        return aid == assignment.pk
    template_id = payload.get("fyp_template_id") or assignment.template_id
    if template_id != assignment.template_id:
        return False
    if task.assigned_to_id != assignment.supervisor_id:
        return False
    other = FYPSupervisorAssignment.objects.filter(
        template_id=template_id,
        supervisor_id=assignment.supervisor_id,
    ).exclude(pk=assignment.pk)
    return not other.exists()


def _open_supervisor_tasks_for_assignment(
    *,
    workflow: WorkflowInstance,
    assignment: FYPSupervisorAssignment,
):
    qs = Task.objects.filter(
        workflow=workflow,
        task_type=TASK_SUPERVISOR,
        assigned_to_id=assignment.supervisor_id,
        status__in=("TODO", "DOING"),
    )
    return [t for t in qs if _supervisor_task_matches_assignment(t, assignment)]


def _complete_duplicate_supervisor_tasks(*, keep: Task, duplicates: list[Task]) -> None:
    if not duplicates:
        return
    now = timezone.now()
    dup_ids = [t.pk for t in duplicates if t.pk != keep.pk]
    if dup_ids:
        Task.objects.filter(pk__in=dup_ids).update(status="DONE", completed_at=now)


def ensure_workflow_for_template(template: FYPTemplate, creator) -> WorkflowInstance:
    if template.workflow_id:
        return template.workflow
    wf = WorkflowInstance.objects.create(
        workflow_type="FYP_TEMPLATE",
        status="IN_PROGRESS",
        context={
            "fyp_template_id": template.pk,
            "semester": template.semester,
            "academic_year": template.academic_year,
            "specialization": template.specialization,
            "unit": template.unit,
            "branch": template.branch,
        },
        created_by=creator,
    )
    template.workflow = wf
    template.save(update_fields=["workflow"])
    return wf


def proposal_needs_supervisor_action_for_assignment(assignment: FYPSupervisorAssignment) -> bool:
    """True while required proposal slots are still draft or legacy panel-returned states need action."""
    props_by_slot = {
        p.slot: p for p in FYPProposal.objects.filter(assignment=assignment)
    }
    for slot in range(1, assignment.required_proposal_count + 1):
        proposal = props_by_slot.get(slot)
        if proposal is None or proposal.status == FYPProposal.STATUS_DRAFT:
            return True
    return FYPProposal.objects.filter(
        assignment=assignment,
        status__in=(
            FYPProposal.STATUS_REJECTED,
            FYPProposal.STATUS_APPROVED_MODIFIED,
        ),
    ).exists()


def proposal_needs_supervisor_action(template: FYPTemplate, supervisor_id: int) -> bool:
    for a in FYPSupervisorAssignment.objects.filter(template=template, supervisor_id=supervisor_id):
        if proposal_needs_supervisor_action_for_assignment(a):
            return True
    return False


def ensure_supervisor_task(template: FYPTemplate, supervisor, assignment: FYPSupervisorAssignment, *, actor=None):
    from .task_display import build_supervisor_proposal_task_payload, supervisor_proposal_task_title

    wf = ensure_workflow_for_template(template, template.created_by)
    if not proposal_needs_supervisor_action_for_assignment(assignment):
        return
    if _open_supervisor_tasks_for_assignment(workflow=wf, assignment=assignment):
        return
    due_at = None
    if template.proposal_deadline:
        due_at = timezone.make_aware(
            datetime.combine(template.proposal_deadline, time(23, 59)),
            timezone.get_current_timezone(),
        )
    draft = (
        FYPProposal.objects.filter(
            assignment=assignment,
            status=FYPProposal.STATUS_DRAFT,
            slot__lte=assignment.required_proposal_count,
        )
        .order_by("slot")
        .first()
    )
    payload = build_supervisor_proposal_task_payload(
        assignment=assignment,
        replacement_proposal=draft,
        requested_by=actor,
        is_replacement=False,
    )
    Task.objects.create(
        workflow=wf,
        task_type=TASK_SUPERVISOR,
        title=supervisor_proposal_task_title(is_replacement=False),
        status="TODO",
        assigned_to=supervisor,
        payload=payload,
        due_at=due_at,
    )


def ensure_supervisor_replacement_proposal_task(
    *,
    template: FYPTemplate,
    assignment: FYPSupervisorAssignment,
    replacement: FYPProposal,
    rejected_proposal: FYPProposal,
    actor=None,
):
    from .task_display import build_supervisor_proposal_task_payload, supervisor_proposal_task_title

    wf = ensure_workflow_for_template(template, template.created_by)
    sup = assignment.supervisor
    payload = build_supervisor_proposal_task_payload(
        assignment=assignment,
        replacement_proposal=replacement,
        rejected_proposal=rejected_proposal,
        requested_by=actor,
        is_replacement=True,
    )
    title = supervisor_proposal_task_title(is_replacement=True)
    open_tasks = _open_supervisor_tasks_for_assignment(workflow=wf, assignment=assignment)
    existing = open_tasks[0] if open_tasks else None
    if existing is not None:
        existing.title = title
        existing.payload = payload
        existing.save(update_fields=["title", "payload"])
        _complete_duplicate_supervisor_tasks(keep=existing, duplicates=open_tasks[1:])
        return existing
    return Task.objects.create(
        workflow=wf,
        task_type=TASK_SUPERVISOR,
        title=title,
        status="TODO",
        assigned_to=sup,
        payload=payload,
    )


def ensure_supervisor_revision_task(
    template: FYPTemplate,
    proposal: FYPProposal,
    *,
    coordinator_review=None,
):
    """One task per proposal in REVISION_REQUESTED (Phase 3)."""
    from .task_display import (
        build_supervisor_revision_task_payload,
        supervisor_revision_task_display_title,
    )

    wf = ensure_workflow_for_template(template, template.created_by)
    sup = proposal.assignment.supervisor
    if proposal.status != FYPProposal.STATUS_REVISION_REQUESTED:
        return
    payload = build_supervisor_revision_task_payload(
        proposal=proposal,
        coordinator_review=coordinator_review,
    )
    title = supervisor_revision_task_display_title(None)
    existing = Task.objects.filter(
        workflow=wf,
        task_type=TASK_SUPERVISOR_REVISION,
        assigned_to=sup,
        status__in=("TODO", "DOING"),
        payload__fyp_proposal_id=proposal.pk,
    ).first()
    if existing:
        if existing.title != title or (existing.payload or {}) != payload:
            existing.title = title
            existing.payload = payload
            existing.save(update_fields=["title", "payload"])
        return existing
    return Task.objects.create(
        workflow=wf,
        task_type=TASK_SUPERVISOR_REVISION,
        title=title,
        status="TODO",
        assigned_to=sup,
        payload=payload,
    )


def ensure_coordinator_decision_tasks_for_proposal(proposal: FYPProposal) -> None:
    """One TODO task per level coordinator when proposal awaits coordinator decision (C5C)."""
    from .task_display import build_coordinator_decision_task_payload

    if proposal.status != FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION:
        return
    template = proposal.assignment.template
    wf = ensure_workflow_for_template(template, template.created_by)
    level = proposal.assignment.level
    coordinator_ids = list(
        FYPTemplateProjectCoordinator.objects.filter(template=template, level=level).values_list(
            "user_id", flat=True
        )
    )
    payload = build_coordinator_decision_task_payload(proposal)
    for uid in coordinator_ids:
        if Task.objects.filter(
            workflow=wf,
            task_type=TASK_COORDINATOR_DECISION,
            assigned_to_id=uid,
            status__in=("TODO", "DOING"),
            payload__fyp_proposal_id=proposal.pk,
        ).exists():
            continue
        Task.objects.create(
            workflow=wf,
            task_type=TASK_COORDINATOR_DECISION,
            title="Review FYP proposal decision",
            status="TODO",
            assigned_to_id=uid,
            payload=payload,
        )


def complete_coordinator_decision_tasks_for_proposal(*, template: FYPTemplate, proposal_id: int) -> None:
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_COORDINATOR_DECISION,
        status__in=("TODO", "DOING"),
        payload__fyp_proposal_id=proposal_id,
    ).update(status="DONE", completed_at=now)


def cancel_coordinator_decision_tasks_for_proposal(*, template: FYPTemplate, proposal_id: int) -> None:
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_COORDINATOR_DECISION,
        status__in=("TODO", "DOING"),
        payload__fyp_proposal_id=proposal_id,
    ).update(status="REJECTED", completed_at=now)


def ensure_panel_tasks_for_proposal(proposal: FYPProposal, actor):
    template = proposal.assignment.template
    wf = ensure_workflow_for_template(template, template.created_by)
    rr = proposal.panel_review_round or 1
    level = proposal.assignment.level
    panel_users = list(
        FYPTemplatePanelMember.objects.filter(template=template, level=level).values_list(
            "user_id", flat=True
        )
    )
    for uid in panel_users:
        if Task.objects.filter(
            workflow=wf,
            task_type=TASK_PANEL,
            assigned_to_id=uid,
            status__in=("TODO", "DOING"),
            payload__fyp_proposal_id=proposal.pk,
            payload__fyp_panel_review_round=rr,
        ).exists():
            continue
        Task.objects.create(
            workflow=wf,
            task_type=TASK_PANEL,
            title=f"Panel review: proposal #{proposal.pk} (round {rr})",
            status="TODO",
            assigned_to_id=uid,
            payload={
                "fyp_template_id": template.pk,
                "fyp_proposal_id": proposal.pk,
                "fyp_panel_review_round": rr,
            },
        )


def complete_task_for_user(*, workflow: WorkflowInstance, task_type: str, user_id: int, proposal_id: int | None = None):
    qs = Task.objects.filter(
        workflow=workflow,
        task_type=task_type,
        assigned_to_id=user_id,
        status__in=("TODO", "DOING"),
    )
    if proposal_id is not None:
        qs = qs.filter(payload__fyp_proposal_id=proposal_id)
    qs.update(status="DONE", completed_at=timezone.now())


def complete_supervisor_tasks_when_assignment_done(*, template: FYPTemplate, supervisor_id: int):
    """Mark supervisor tasks DONE for assignments that no longer need supervisor action."""
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    for a in FYPSupervisorAssignment.objects.filter(template=template, supervisor_id=supervisor_id):
        if proposal_needs_supervisor_action_for_assignment(a):
            continue
        open_tasks = _open_supervisor_tasks_for_assignment(workflow=wf, assignment=a)
        if not open_tasks:
            Task.objects.filter(
                workflow=wf,
                task_type=TASK_SUPERVISOR,
                assigned_to_id=supervisor_id,
                status__in=("TODO", "DOING"),
                payload__fyp_supervisor_assignment_id=a.pk,
            ).update(status="DONE", completed_at=now)
            continue
        keep = open_tasks[0]
        Task.objects.filter(pk=keep.pk).update(status="DONE", completed_at=now)
        _complete_duplicate_supervisor_tasks(keep=keep, duplicates=open_tasks[1:])


def complete_supervisor_revision_tasks_for_proposal(*, template: FYPTemplate, proposal_id: int):
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_SUPERVISOR_REVISION,
        status__in=("TODO", "DOING"),
        payload__fyp_proposal_id=proposal_id,
    ).update(status="DONE", completed_at=now)


def cancel_supervisor_tasks_for_assignment(*, template: FYPTemplate, assignment_id: int):
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_SUPERVISOR,
        status__in=("TODO", "DOING"),
        payload__fyp_supervisor_assignment_id=assignment_id,
    ).update(status="REJECTED", completed_at=now)


def cancel_open_panel_tasks_for_proposal(*, template: FYPTemplate, proposal_id: int, review_round: int | None = None):
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    qs = Task.objects.filter(
        workflow=wf,
        task_type=TASK_PANEL,
        status__in=("TODO", "DOING"),
        payload__fyp_proposal_id=proposal_id,
    )
    if review_round is not None:
        qs = qs.filter(payload__fyp_panel_review_round=review_round)
    qs.update(status="REJECTED", completed_at=now)


def complete_panel_tasks_for_proposal_round(
    *, workflow: WorkflowInstance, proposal_id: int, panel_user_ids: list[int], review_round: int
):
    now = timezone.now()
    for uid in panel_user_ids:
        Task.objects.filter(
            workflow=workflow,
            task_type=TASK_PANEL,
            assigned_to_id=uid,
            status__in=("TODO", "DOING"),
            payload__fyp_proposal_id=proposal_id,
            payload__fyp_panel_review_round=review_round,
        ).update(status="DONE", completed_at=now)


def _hou_user_ids_for_template(template: FYPTemplate) -> list[int]:
    """Staff with HOU role whose unit+branch matches the template (same rules as HoU template visibility)."""
    from apps.accounts.models import Role

    role = Role.objects.filter(key="HOU").first()
    if not role:
        return []
    tb = (template.branch or "").strip()
    out: list[int] = []
    for sp in StaffProfile.objects.filter(role=role):
        pb = (sp.branch or "").strip()
        if not pb or tb != pb:
            continue
        if not units_equivalent(template.unit, sp.unit):
            continue
        out.append(sp.user_id)
    return out


def ensure_hou_approval_tasks_for_template(template: FYPTemplate, *, actor) -> None:
    """
    When a PC/UPC submits the HoU package, create one TODO task per eligible HoU user
    (same unit+branch). Duplicate active tasks for the same template are skipped per assignee.
    """
    from .task_display import build_hou_approval_task_payload

    wf = ensure_workflow_for_template(template, template.created_by)
    payload_base = build_hou_approval_task_payload(template)
    for uid in _hou_user_ids_for_template(template):
        if Task.objects.filter(
            workflow=wf,
            task_type=TASK_HOU,
            assigned_to_id=uid,
            status__in=("TODO", "DOING"),
            payload__fyp_template_id=template.pk,
        ).exists():
            continue
        Task.objects.create(
            workflow=wf,
            task_type=TASK_HOU,
            title="Review FYP proposal package",
            status="TODO",
            assigned_to_id=uid,
            payload=payload_base,
        )


def complete_hou_approval_tasks_for_template(template: FYPTemplate) -> None:
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_HOU,
        status__in=("TODO", "DOING"),
        payload__fyp_template_id=template.pk,
    ).update(status="DONE", completed_at=now)


def _pc_upc_user_ids_for_template(template: FYPTemplate) -> list[int]:
    """Program Coordinator and Unit Project Coordinator scoped to this template."""
    from apps.accounts.models import Role

    from . import permissions as perm

    role_ids = list(
        Role.objects.filter(
            key__in=("PROGRAM_COORDINATOR", "UNIT_PROJECT_COORDINATOR"),
        ).values_list("pk", flat=True)
    )
    if not role_ids:
        return []
    out: list[int] = []
    seen: set[int] = set()
    for sp in StaffProfile.objects.filter(role_id__in=role_ids).select_related("user"):
        user = sp.user
        if user.pk in seen:
            continue
        if perm.user_is_program_coordinator_for_template(user, template):
            out.append(user.pk)
            seen.add(user.pk)
        elif perm.user_is_upc_for_template(user, template):
            out.append(user.pk)
            seen.add(user.pk)
    return out


def ensure_hou_returned_proposal_tasks_for_proposal(
    *,
    template: FYPTemplate,
    proposal: FYPProposal,
    decision,
    actor,
) -> None:
    """
    When HoU returns a proposal, create one TODO task per scoped PC/UPC user.
    H2D will complete these after correction routing begins.
    """
    from .task_display import build_hou_returned_proposal_task_payload

    wf = ensure_workflow_for_template(template, template.created_by)
    payload = build_hou_returned_proposal_task_payload(
        template=template,
        proposal=proposal,
        decision=decision,
        returned_by=actor,
    )
    pkg_round = decision.package_round
    for uid in _pc_upc_user_ids_for_template(template):
        if Task.objects.filter(
            workflow=wf,
            task_type=TASK_HOU_PROPOSAL_RETURNED,
            assigned_to_id=uid,
            status__in=("TODO", "DOING"),
            payload__fyp_proposal_id=proposal.pk,
            payload__package_round=pkg_round,
        ).exists():
            continue
        Task.objects.create(
            workflow=wf,
            task_type=TASK_HOU_PROPOSAL_RETURNED,
            title="Review returned FYP proposal",
            status="TODO",
            assigned_to_id=uid,
            payload=payload,
        )


def complete_hou_returned_proposal_tasks_for_proposal(
    *,
    template: FYPTemplate,
    proposal: FYPProposal,
    package_round: int,
) -> None:
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_HOU_PROPOSAL_RETURNED,
        status__in=("TODO", "DOING"),
        payload__fyp_proposal_id=proposal.pk,
        payload__package_round=package_round,
    ).update(status="DONE", completed_at=now)


def ensure_coordinator_decision_tasks_for_hou_return(
    proposal: FYPProposal,
    *,
    hou_return_decision,
    routing_note: str,
    routed_by,
    routed_at,
) -> None:
    """LPC re-review after PC routes a HoU-returned proposal."""
    from .task_display import build_coordinator_hou_return_task_payload

    if proposal.status != FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION:
        return
    template = proposal.assignment.template
    wf = ensure_workflow_for_template(template, template.created_by)
    level = proposal.assignment.level
    coordinator_ids = list(
        FYPTemplateProjectCoordinator.objects.filter(template=template, level=level).values_list(
            "user_id", flat=True
        )
    )
    payload = build_coordinator_hou_return_task_payload(
        proposal=proposal,
        hou_return_decision=hou_return_decision,
        routing_note=routing_note,
        routed_by=routed_by,
        routed_at=routed_at,
    )
    title = "Review HoU-returned FYP proposal"
    for uid in coordinator_ids:
        if Task.objects.filter(
            workflow=wf,
            task_type=TASK_COORDINATOR_DECISION,
            assigned_to_id=uid,
            status__in=("TODO", "DOING"),
            payload__fyp_proposal_id=proposal.pk,
            payload__hou_return_rereview=True,
        ).exists():
            continue
        Task.objects.create(
            workflow=wf,
            task_type=TASK_COORDINATOR_DECISION,
            title=title,
            status="TODO",
            assigned_to_id=uid,
            payload=payload,
        )


TASK_ASSESSMENT_PLAN = "FYP_ASSESSMENT_PLAN_REVIEW"
TASK_INTERIM_MARKS = "FYP_INTERIM_PRESENTATION_MARKS_ENTRY"


def _interim_task_title(*, workspace, panel_name: str, scheduled_date, start_time) -> str:
    return (
        f"Enter interim presentation marks · {workspace.title} · "
        f"{panel_name} · {scheduled_date.strftime('%Y-%m-%d')} {start_time.strftime('%H:%M')}"
    )


def _interim_task_payload(*, assignment, submission) -> dict:
    workspace = assignment.workspace
    template = workspace.template
    return {
        "fyp_template_id": template.pk,
        "fyp_workspace_id": workspace.pk,
        "fyp_interim_assignment_id": assignment.pk,
        "fyp_interim_submission_id": submission.pk,
        "fyp_interim_panel_member_id": submission.panel_member_id,
        "level": workspace.level,
        "scheduled_date": assignment.scheduled_date.isoformat(),
        "start_time": assignment.start_time.strftime("%H:%M:%S"),
        "end_time": assignment.end_time.strftime("%H:%M:%S") if assignment.end_time else "",
        "panel_name": assignment.panel.name,
    }


def ensure_interim_marking_tasks_for_assignment(assignment, *, actor=None) -> None:
    from .models import FYPInterimPresentationAssignmentStatus

    if assignment.status == FYPInterimPresentationAssignmentStatus.FINALIZED:
        return
    workspace = assignment.workspace
    template = workspace.template
    wf = ensure_workflow_for_template(template, template.created_by)
    for submission in assignment.submissions.select_related("panel_member__user").all():
        assignee = submission.panel_member.user
        payload = _interim_task_payload(assignment=assignment, submission=submission)
        existing = Task.objects.filter(
            workflow=wf,
            task_type=TASK_INTERIM_MARKS,
            assigned_to=assignee,
            status__in=("TODO", "DOING"),
            payload__fyp_interim_submission_id=submission.pk,
        ).first()
        title = _interim_task_title(
            workspace=workspace,
            panel_name=assignment.panel.name,
            scheduled_date=assignment.scheduled_date,
            start_time=assignment.start_time,
        )
        if existing:
            existing.title = title
            existing.payload = payload
            existing.save(update_fields=["title", "payload"])
            continue
        Task.objects.create(
            workflow=wf,
            task_type=TASK_INTERIM_MARKS,
            title=title,
            status="TODO",
            assigned_to=assignee,
            payload=payload,
        )


def refresh_interim_marking_task_schedule(assignment) -> None:
    workspace = assignment.workspace
    template = workspace.template
    wf = template.workflow
    if not wf:
        return
    for submission in assignment.submissions.all():
        payload = _interim_task_payload(assignment=assignment, submission=submission)
        title = _interim_task_title(
            workspace=workspace,
            panel_name=assignment.panel.name,
            scheduled_date=assignment.scheduled_date,
            start_time=assignment.start_time,
        )
        Task.objects.filter(
            workflow=wf,
            task_type=TASK_INTERIM_MARKS,
            status__in=("TODO", "DOING"),
            payload__fyp_interim_submission_id=submission.pk,
        ).update(title=title, payload=payload)


def complete_interim_marking_task_for_submission(submission) -> None:
    assignment = submission.assignment
    template = assignment.workspace.template
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_INTERIM_MARKS,
        assigned_to=submission.panel_member.user,
        status__in=("TODO", "DOING"),
        payload__fyp_interim_submission_id=submission.pk,
    ).update(status="DONE", completed_at=now)


TASK_FINAL_MARKS = "FYP_FINAL_PRESENTATION_MARKS_ENTRY"


def _final_task_title(*, workspace, panel_name: str, scheduled_date, start_time) -> str:
    return (
        f"Enter final presentation/poster marks · {workspace.title} · "
        f"{panel_name} · {scheduled_date.strftime('%Y-%m-%d')} {start_time.strftime('%H:%M')}"
    )


def _final_task_payload(*, assignment, submission) -> dict:
    workspace = assignment.workspace
    template = workspace.template
    return {
        "fyp_template_id": template.pk,
        "fyp_workspace_id": workspace.pk,
        "fyp_final_assignment_id": assignment.pk,
        "fyp_final_submission_id": submission.pk,
        "fyp_final_panel_member_id": submission.panel_member_id,
        "level": workspace.level,
        "scheduled_date": assignment.scheduled_date.isoformat(),
        "start_time": assignment.start_time.strftime("%H:%M:%S"),
        "end_time": assignment.end_time.strftime("%H:%M:%S") if assignment.end_time else "",
        "panel_name": assignment.panel.name,
    }


def ensure_final_presentation_marking_tasks_for_assignment(assignment, *, actor=None) -> None:
    from .models import FYPFinalPresentationAssignmentStatus

    if assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        return
    workspace = assignment.workspace
    template = workspace.template
    wf = ensure_workflow_for_template(template, template.created_by)
    for submission in assignment.submissions.filter(panel_member__isnull=False).select_related("panel_member__user"):
        assignee = submission.panel_member.user
        payload = _final_task_payload(assignment=assignment, submission=submission)
        existing = Task.objects.filter(
            workflow=wf,
            task_type=TASK_FINAL_MARKS,
            assigned_to=assignee,
            status__in=("TODO", "DOING"),
            payload__fyp_final_submission_id=submission.pk,
        ).first()
        title = _final_task_title(
            workspace=workspace,
            panel_name=assignment.panel.name,
            scheduled_date=assignment.scheduled_date,
            start_time=assignment.start_time,
        )
        if existing:
            existing.title = title
            existing.payload = payload
            existing.save(update_fields=["title", "payload"])
            continue
        Task.objects.create(
            workflow=wf,
            task_type=TASK_FINAL_MARKS,
            title=title,
            status="TODO",
            assigned_to=assignee,
            payload=payload,
        )


def refresh_final_presentation_marking_task_schedule(assignment) -> None:
    workspace = assignment.workspace
    template = workspace.template
    wf = template.workflow
    if not wf:
        return
    for submission in assignment.submissions.filter(panel_member__isnull=False):
        payload = _final_task_payload(assignment=assignment, submission=submission)
        title = _final_task_title(
            workspace=workspace,
            panel_name=assignment.panel.name,
            scheduled_date=assignment.scheduled_date,
            start_time=assignment.start_time,
        )
        Task.objects.filter(
            workflow=wf,
            task_type=TASK_FINAL_MARKS,
            status__in=("TODO", "DOING"),
            payload__fyp_final_submission_id=submission.pk,
        ).update(title=title, payload=payload)


def complete_final_presentation_marking_task_for_submission(submission) -> None:
    if not submission.panel_member_id:
        return
    assignment = submission.assignment
    template = assignment.workspace.template
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_FINAL_MARKS,
        assigned_to=submission.panel_member.user,
        status__in=("TODO", "DOING"),
        payload__fyp_final_submission_id=submission.pk,
    ).update(status="DONE", completed_at=now)


def ensure_assessment_plan_review_tasks_for_template(template: FYPTemplate, *, actor) -> None:
    """Deprecated — assessment plans are confirmed by UPC without HoU review (UPC-CONFIRM-H1)."""
    return


def complete_assessment_plan_review_tasks_for_template(template: FYPTemplate) -> None:
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_ASSESSMENT_PLAN,
        status__in=("TODO", "DOING"),
        payload__fyp_template_id=template.pk,
    ).update(status="DONE", completed_at=now)


TASK_REPORT_REVIEW_R1 = "FYP_REPORT_REVIEW_REVIEWER_1"
TASK_REPORT_REVIEW_R2 = "FYP_REPORT_REVIEW_REVIEWER_2"


def _report_review_task_payload(*, report_review) -> dict:
    workspace = report_review.workspace
    template = workspace.template
    return {
        "fyp_template_id": template.pk,
        "fyp_workspace_id": workspace.pk,
        "fyp_report_review_id": report_review.pk,
        "level": workspace.level,
    }


def ensure_report_reviewer_1_task(report_review, *, actor=None) -> None:
    from .models import FYPProjectReportReviewStatus
    from .report_review_services import resolve_reviewer_1_user

    if report_review.status not in (
        FYPProjectReportReviewStatus.AI_REVIEW_COMPLETED,
        FYPProjectReportReviewStatus.REVIEWER_1_IN_PROGRESS,
    ):
        return
    workspace = report_review.workspace
    assignee = report_review.reviewer_1 or resolve_reviewer_1_user(workspace)
    if assignee is None:
        return
    template = workspace.template
    wf = ensure_workflow_for_template(template, template.created_by)
    payload = _report_review_task_payload(report_review=report_review)
    title = "Review AI-assisted final report review"
    existing = Task.objects.filter(
        workflow=wf,
        task_type=TASK_REPORT_REVIEW_R1,
        assigned_to=assignee,
        status__in=("TODO", "DOING"),
        payload__fyp_report_review_id=report_review.pk,
    ).first()
    if existing:
        existing.title = title
        existing.payload = payload
        existing.save(update_fields=["title", "payload"])
        return
    Task.objects.create(
        workflow=wf,
        task_type=TASK_REPORT_REVIEW_R1,
        title=title,
        status="TODO",
        assigned_to=assignee,
        payload=payload,
    )


def complete_report_reviewer_1_task(report_review) -> None:
    template = report_review.workspace.template
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_REPORT_REVIEW_R1,
        status__in=("TODO", "DOING"),
        payload__fyp_report_review_id=report_review.pk,
    ).update(status="DONE", completed_at=now)


def ensure_report_reviewer_2_task(report_review, *, actor=None) -> None:
    from .models import FYPProjectReportReviewStatus
    from .report_review_services import resolve_reviewer_2_user

    if report_review.status not in (
        FYPProjectReportReviewStatus.REVIEWER_1_SUBMITTED,
        FYPProjectReportReviewStatus.REVIEWER_2_IN_PROGRESS,
    ):
        return
    workspace = report_review.workspace
    assignee = report_review.reviewer_2 or resolve_reviewer_2_user(workspace.template)
    if assignee is None:
        return
    template = workspace.template
    wf = ensure_workflow_for_template(template, template.created_by)
    payload = _report_review_task_payload(report_review=report_review)
    title = "Finalize final report review marks"
    existing = Task.objects.filter(
        workflow=wf,
        task_type=TASK_REPORT_REVIEW_R2,
        assigned_to=assignee,
        status__in=("TODO", "DOING"),
        payload__fyp_report_review_id=report_review.pk,
    ).first()
    if existing:
        existing.title = title
        existing.payload = payload
        existing.save(update_fields=["title", "payload"])
        return
    Task.objects.create(
        workflow=wf,
        task_type=TASK_REPORT_REVIEW_R2,
        title=title,
        status="TODO",
        assigned_to=assignee,
        payload=payload,
    )


def complete_report_reviewer_2_task(report_review) -> None:
    template = report_review.workspace.template
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_REPORT_REVIEW_R2,
        status__in=("TODO", "DOING"),
        payload__fyp_report_review_id=report_review.pk,
    ).update(status="DONE", completed_at=now)


TASK_STUDENT_CORRECTION_LPC_REVIEW = "FYP_STUDENT_CORRECTION_LPC_REVIEW"
TASK_STUDENT_CORRECTION_APPLY = "FYP_STUDENT_CORRECTION_APPLY"


def ensure_student_correction_lpc_review_tasks(request_obj, *, actor=None) -> None:
    from .models import FYPCorrectionRequestStatus, FYPTemplateProjectCoordinator
    from .task_display import build_student_correction_lpc_review_task_payload

    if request_obj.status != FYPCorrectionRequestStatus.REQUESTED:
        return
    template = request_obj.template
    wf = ensure_workflow_for_template(template, template.created_by)
    level = request_obj.level
    coordinator_ids = list(
        FYPTemplateProjectCoordinator.objects.filter(template=template, level=level).values_list(
            "user_id", flat=True
        )
    )
    payload = build_student_correction_lpc_review_task_payload(
        request_obj, requested_by=request_obj.requested_by
    )
    for uid in coordinator_ids:
        if Task.objects.filter(
            workflow=wf,
            task_type=TASK_STUDENT_CORRECTION_LPC_REVIEW,
            assigned_to_id=uid,
            status__in=("TODO", "DOING"),
            payload__fyp_correction_request_id=request_obj.pk,
        ).exists():
            continue
        Task.objects.create(
            workflow=wf,
            task_type=TASK_STUDENT_CORRECTION_LPC_REVIEW,
            title="Review FYP student correction request",
            status="TODO",
            assigned_to_id=uid,
            payload=payload,
        )


def complete_student_correction_lpc_review_tasks(request_obj) -> None:
    template = request_obj.template
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_STUDENT_CORRECTION_LPC_REVIEW,
        status__in=("TODO", "DOING"),
        payload__fyp_correction_request_id=request_obj.pk,
    ).update(status="DONE", completed_at=now)


def ensure_student_correction_apply_tasks(request_obj, *, reviewed_by=None) -> None:
    from .models import FYPCorrectionRequestType
    from .task_display import build_student_correction_apply_task_payload

    # H3D: new student corrections are accepted and applied by LPC directly.
    if request_obj.request_type == FYPCorrectionRequestType.STUDENT_CORRECTION:
        return

    template = request_obj.template
    wf = ensure_workflow_for_template(template, template.created_by)
    payload = build_student_correction_apply_task_payload(request_obj, reviewed_by=reviewed_by)
    for uid in _pc_upc_user_ids_for_template(template):
        if Task.objects.filter(
            workflow=wf,
            task_type=TASK_STUDENT_CORRECTION_APPLY,
            assigned_to_id=uid,
            status__in=("TODO", "DOING"),
            payload__fyp_correction_request_id=request_obj.pk,
        ).exists():
            continue
        Task.objects.create(
            workflow=wf,
            task_type=TASK_STUDENT_CORRECTION_APPLY,
            title="Apply FYP student correction request",
            status="TODO",
            assigned_to_id=uid,
            payload=payload,
        )


def complete_student_correction_apply_tasks(request_obj) -> None:
    template = request_obj.template
    wf = template.workflow
    if not wf:
        return
    now = timezone.now()
    Task.objects.filter(
        workflow=wf,
        task_type=TASK_STUDENT_CORRECTION_APPLY,
        status__in=("TODO", "DOING"),
        payload__fyp_correction_request_id=request_obj.pk,
    ).update(status="DONE", completed_at=now)
