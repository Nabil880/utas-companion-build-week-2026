from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.http import HttpResponseForbidden
from django.db.models import Prefetch

from apps.workflows.models import Task, WorkflowInstance
from apps.final_year_projects.tasks import (
    TASK_ASSESSMENT_PLAN as FYP_TASK_ASSESSMENT_PLAN_REVIEW,
    TASK_COORDINATOR_DECISION as FYP_TASK_COORDINATOR_DECISION,
    TASK_PANEL as FYP_TASK_PANEL_REVIEW,
    TASK_SUPERVISOR as FYP_TASK_SUPERVISOR_PROPOSALS,
    TASK_SUPERVISOR_REVISION as FYP_TASK_SUPERVISOR_REVISION,
    TASK_HOU as FYP_TASK_HOU_APPROVAL,
    TASK_HOU_PROPOSAL_RETURNED as FYP_TASK_HOU_PROPOSAL_RETURNED,
    TASK_STUDENT_CORRECTION_LPC_REVIEW as FYP_TASK_STUDENT_CORRECTION_LPC_REVIEW,
    TASK_STUDENT_CORRECTION_APPLY as FYP_TASK_STUDENT_CORRECTION_APPLY,
)
from apps.exam_moderation.models import (
    ExamModerationRequest,
)
from apps.final_results.models import FinalResultsOffering
from apps.final_results.services import (
    user_may_final_approve_final_results_offering,
    user_may_pc_act_on_final_results_offering,
)
from apps.accounts.deputy_pc import user_is_deputy_pc
from apps.accounts.role_resolution import user_effective_role_in
from .audit_display import build_audit_log_display
from .audit_scope import get_audit_logs_for_user, user_can_view_audit_dashboard
from apps.accounts.role_policy import (
    can_manage_department_resources,
    user_may_manage_committees,
)
from apps.accounts.saved_signature import should_show_saved_signature_prompt
from apps.certificates.policy import (
    hod_pending_dashboard_items,
    hou_submitted_dashboard_items,
    requester_returned_dashboard_items,
    superuser_certificate_dashboard_items,
)


def _final_results_approval_dashboard_items(user):
    """
    Offerings awaiting this user's approval step (no workflow Task row).

    Mirrors exam moderation's pattern of surfacing actionable work on the dashboard.
    """
    rows = []
    sp = getattr(user, "staff_profile", None)
    if sp:
        ac_qs = FinalResultsOffering.objects.filter(
            approval_status=FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER,
            ac_verifier_id=sp.id,
        ).select_related("course", "created_by", "workflow")
        for off in ac_qs:
            ts = off.submitted_to_ac_at or off.updated_at
            rows.append(
                (
                    ts,
                    {
                        "type": "final_results_approval",
                        "stage": "ac",
                        "offering": off,
                    },
                )
            )
    if user_effective_role_in(user, "PROGRAM_COORDINATOR") or user_is_deputy_pc(user):
        pc_qs = FinalResultsOffering.objects.filter(
            approval_status=FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC,
        ).select_related("course", "created_by", "workflow", "pc_assigned_to")
        for off in pc_qs:
            if not user_may_pc_act_on_final_results_offering(user, off):
                continue
            ts = off.submitted_to_pc_at or off.updated_at
            rows.append(
                (
                    ts,
                    {
                        "type": "final_results_approval",
                        "stage": "pc",
                        "offering": off,
                    },
                )
            )
    hou_qs = FinalResultsOffering.objects.filter(
        approval_status=FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU,
    ).select_related(
        "course",
        "created_by",
        "workflow",
        "final_approver_assigned_to",
    )
    for off in hou_qs:
        if user_may_final_approve_final_results_offering(user, off):
            ts = off.submitted_to_hou_at or off.updated_at
            rows.append(
                (
                    ts,
                    {
                        "type": "final_results_approval",
                        "stage": "hou",
                        "offering": off,
                    },
                )
            )
    return rows


def _workflow_task_dashboard_item(task):
    item = {"type": "workflow", "task": task}
    if task.task_type == FYP_TASK_COORDINATOR_DECISION:
        from apps.final_year_projects.task_display import (
            coordinator_decision_task_context_line,
            coordinator_decision_task_display_title,
            coordinator_decision_task_object_label,
            coordinator_decision_task_requester_line,
        )

        item["fyp_display_title"] = coordinator_decision_task_display_title(task)
        item["fyp_object_label"] = coordinator_decision_task_object_label(task)
        item["fyp_context_line"] = coordinator_decision_task_context_line(task)
        item["fyp_requester_line"] = coordinator_decision_task_requester_line(task)
    elif task.task_type == FYP_TASK_SUPERVISOR_PROPOSALS:
        from apps.final_year_projects.task_display import (
            maybe_refresh_supervisor_proposal_task_record,
            supervisor_proposal_task_context_line,
            supervisor_proposal_task_display_title,
            supervisor_proposal_task_object_label,
            supervisor_proposal_task_requester_line,
        )

        maybe_refresh_supervisor_proposal_task_record(task)
        item["fyp_display_title"] = supervisor_proposal_task_display_title(task)
        item["fyp_object_label"] = supervisor_proposal_task_object_label(task)
        item["fyp_context_line"] = supervisor_proposal_task_context_line(task)
        item["fyp_requester_line"] = supervisor_proposal_task_requester_line(task)
    elif task.task_type == FYP_TASK_HOU_APPROVAL:
        from apps.final_year_projects.task_display import (
            hou_approval_task_context_line,
            hou_approval_task_count_line,
            hou_approval_task_display_title,
            maybe_refresh_hou_approval_task_record,
        )

        maybe_refresh_hou_approval_task_record(task)
        item["fyp_display_title"] = hou_approval_task_display_title(task)
        item["fyp_context_line"] = hou_approval_task_context_line(task)
        item["fyp_hou_count_line"] = hou_approval_task_count_line(task)
    elif task.task_type == FYP_TASK_HOU_PROPOSAL_RETURNED:
        from apps.final_year_projects.task_display import (
            hou_returned_proposal_task_context_line,
            hou_returned_proposal_task_display_title,
            hou_returned_proposal_task_object_label,
            hou_returned_proposal_task_requester_line,
        )

        item["fyp_display_title"] = hou_returned_proposal_task_display_title(task)
        item["fyp_object_label"] = hou_returned_proposal_task_object_label(task)
        item["fyp_context_line"] = hou_returned_proposal_task_context_line(task)
        item["fyp_requester_line"] = hou_returned_proposal_task_requester_line(task)
    elif task.task_type == FYP_TASK_SUPERVISOR_REVISION:
        from apps.final_year_projects.task_display import (
            maybe_refresh_supervisor_revision_task_record,
            supervisor_revision_task_context_line,
            supervisor_revision_task_display_title,
            supervisor_revision_task_object_label,
            supervisor_revision_task_requester_line,
        )

        maybe_refresh_supervisor_revision_task_record(task)
        item["fyp_display_title"] = supervisor_revision_task_display_title(task)
        item["fyp_object_label"] = supervisor_revision_task_object_label(task)
        item["fyp_context_line"] = supervisor_revision_task_context_line(task)
        item["fyp_requester_line"] = supervisor_revision_task_requester_line(task)
    elif task.task_type in (
        FYP_TASK_STUDENT_CORRECTION_LPC_REVIEW,
        FYP_TASK_STUDENT_CORRECTION_APPLY,
    ):
        from apps.final_year_projects.task_display import (
            maybe_refresh_student_correction_task_record,
            student_correction_task_context_line,
            student_correction_task_details_line,
            student_correction_task_display_title,
            student_correction_task_object_label,
            student_correction_task_requester_line,
        )

        maybe_refresh_student_correction_task_record(task)
        item["fyp_display_title"] = student_correction_task_display_title(task)
        item["fyp_object_label"] = student_correction_task_object_label(task)
        item["fyp_context_line"] = student_correction_task_context_line(task)
        item["fyp_details_line"] = student_correction_task_details_line(task)
        item["fyp_requester_line"] = student_correction_task_requester_line(task)
    return item


def _merge_dashboard_my_tasks(user):
    """
    Workflow tasks assigned to the user, plus exam-moderation items that need action
    (e.g. owner must approve a view request, or revise after the moderator returned the request).
    Shown together on the dashboard.
    """
    wf_tasks = list(
        Task.objects.filter(assigned_to=user)
        .exclude(status="DONE")
        .exclude(status="REJECTED")
        .exclude(task_type=FYP_TASK_ASSESSMENT_PLAN_REVIEW)
        .select_related("workflow", "workflow__created_by")
        .order_by("-created_at")[:50]
    )
    if not getattr(settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False):
        sup = getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False)
        panel = sup and getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
        coordinator = (
            getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False)
            and getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False)
        )

        def _keep_fyp_task(t):
            if t.workflow.workflow_type != "FYP_TEMPLATE":
                return True
            if sup and t.task_type == FYP_TASK_SUPERVISOR_PROPOSALS:
                return True
            if sup and t.task_type == FYP_TASK_SUPERVISOR_REVISION:
                return True
            if panel and t.task_type == FYP_TASK_PANEL_REVIEW:
                return True
            if coordinator and t.task_type == FYP_TASK_COORDINATOR_DECISION:
                return True
            hou = (
                getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False)
                and getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)
            )
            if hou and t.task_type == FYP_TASK_HOU_APPROVAL:
                return True
            if hou and t.task_type == FYP_TASK_HOU_PROPOSAL_RETURNED:
                return True
            if hou and t.task_type in (
                FYP_TASK_STUDENT_CORRECTION_LPC_REVIEW,
                FYP_TASK_STUDENT_CORRECTION_APPLY,
            ):
                return True
            return False

        wf_tasks = [t for t in wf_tasks if _keep_fyp_task(t)]
    returned_for_revision = list(
        ExamModerationRequest.objects.filter(
            owner_id=user.id,
            status="RETURNED_FOR_REVISION",
        )
        .select_related("moderator")
        .order_by("-returned_at", "-updated_at")[:50]
    )
    merged = []
    for t in wf_tasks:
        merged.append((t.created_at, _workflow_task_dashboard_item(t)))
    for em_req in returned_for_revision:
        sort_ts = em_req.returned_at or em_req.updated_at
        merged.append((sort_ts, {"type": "exam_moderation_returned", "exam_req": em_req}))
    for ts, payload in _final_results_approval_dashboard_items(user):
        merged.append((ts, payload))
    from apps.course_workspace.timetable_dashboard import (
        staff_timetable_review_dashboard_items,
    )

    for ts, payload in staff_timetable_review_dashboard_items(user):
        merged.append((ts, payload))
    from apps.course_workspace.followup_dashboard import (
        followup_staff_due_dashboard_items,
        followup_week1_setup_dashboard_items,
    )

    for ts, payload in followup_week1_setup_dashboard_items(user):
        merged.append((ts, payload))
    for ts, payload in followup_staff_due_dashboard_items(user):
        merged.append((ts, payload))
    from apps.course_workspace.elearning_dashboard import (
        elearning_verification_due_dashboard_items,
    )

    for ts, payload in elearning_verification_due_dashboard_items(user):
        merged.append((ts, payload))
    for ts, payload in hou_submitted_dashboard_items(user):
        merged.append((ts, payload))
    for ts, payload in hod_pending_dashboard_items(user):
        merged.append((ts, payload))
    for ts, payload in requester_returned_dashboard_items(user):
        merged.append((ts, payload))
    for ts, payload in superuser_certificate_dashboard_items(user):
        merged.append((ts, payload))
    merged.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in merged[:20]]


def _active_issued_workflows(user):
    workflows = (
        WorkflowInstance.objects.filter(created_by=user)
        .exclude(workflow_type="FYP_TEMPLATE")
        .prefetch_related(
            "cdp_documents",
            Prefetch("tasks", queryset=Task.objects.order_by("-created_at")),
        )
    )
    workflows = workflows.order_by("-created_at")[:25]
    active = []
    for wf in workflows:
        open_tasks = [task for task in wf.tasks.all() if task.status not in ("DONE", "REJECTED")]
        if open_tasks:
            wf.dashboard_open_task_count = len(open_tasks)
            active.append(wf)
            continue
        if wf.display_status in ("COMPLETED", "CANCELLED"):
            continue
        if wf.tasks.exists():
            continue
        active.append(wf)
    return active[:10]


@login_required
def home(request):
    my_task_items = _merge_dashboard_my_tasks(request.user)
    issued = _active_issued_workflows(request.user)
    return render(
        request,
        "dashboard/home.html",
        {
            "my_task_items": my_task_items,
            "issued": issued,
            "can_manage_committees": user_may_manage_committees(request.user),
            "can_manage_department_resources": can_manage_department_resources(
                request.user
            ),
            "show_saved_signature_prompt": should_show_saved_signature_prompt(request),
        },
    )


@login_required
def audit_dashboard(request):
    """Audit log list scoped by user role (PC = specialization, HoU/HoD = unit)."""
    if not user_can_view_audit_dashboard(request.user):
        return HttpResponseForbidden("You don't have permission to view the audit log.")
    logs = get_audit_logs_for_user(request.user, limit=200)
    actor_filter = (request.GET.get("actor") or "").strip()
    if actor_filter:
        needle = actor_filter.lower()
        logs = [
            log
            for log in logs
            if needle in (log.actor.get_full_name() or "").lower()
            or needle in (log.actor.username or "").lower()
            or needle in (log.actor.email or "").lower()
        ]
    audit_log_rows = [
        {"log": log, "display": build_audit_log_display(log)} for log in logs
    ]
    return render(
        request,
        "dashboard/audit_dashboard.html",
        {
            "audit_log_rows": audit_log_rows,
            "actor_filter": actor_filter,
        },
    )


def csrf_failure(request, reason=""):
    """Staff-friendly page when a POST fails CSRF validation (stale tab, login elsewhere, etc.)."""
    return render(
        request,
        "csrf_failure.html",
        {"reason": reason},
        status=403,
    )
