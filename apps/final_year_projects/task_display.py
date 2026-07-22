"""Staff-facing labels for FYP workflow tasks (My Tasks / pending tasks)."""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser

from apps.workflows.models import Task

from .ai_review_services import get_latest_ai_review
from .models import (
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    FYPTemplate,
    FYPProposal,
    FYPSupervisorAssignment,
)
from .tasks import (
    TASK_COORDINATOR_DECISION,
    TASK_HOU,
    TASK_HOU_PROPOSAL_RETURNED,
    TASK_SUPERVISOR,
    TASK_SUPERVISOR_REVISION,
)


@dataclass
class _SupervisorTaskDisplayState:
    is_replacement: bool = False
    slot_number: int | None = None
    specialization: str = ""
    level_display: str = ""
    cycle_display_name: str = ""
    description: str = ""
    requested_by_name: str = ""
    assignment_id: int | None = None


def _staff_display_name(user: AbstractBaseUser | None) -> str:
    if user is None:
        return ""
    profile = getattr(user, "staff_profile", None)
    if profile and (profile.name or "").strip():
        return profile.name.strip()
    return (user.get_full_name() or "").strip() or user.username


def build_coordinator_hou_return_task_payload(
    *,
    proposal: FYPProposal,
    hou_return_decision,
    routing_note: str,
    routed_by,
    routed_at,
) -> dict:
    assignment = proposal.assignment
    template = assignment.template
    cycle = template.unit_cycle
    level_display = assignment.get_level_display()
    specialization = template.specialization or ""
    cycle_display_name = cycle.display_name if cycle else ""
    title = (proposal.title or "").strip() or "Untitled proposal"
    parts = [p for p in (specialization, cycle_display_name) if p]
    description = " · ".join(parts)
    decided_at = getattr(hou_return_decision, "decided_at", None)
    return {
        "fyp_template_id": template.pk,
        "fyp_proposal_id": proposal.pk,
        "fyp_cycle_id": template.unit_cycle_id,
        "level": assignment.level,
        "proposal_title": title,
        "specialization": specialization,
        "level_display": level_display,
        "cycle_display_name": cycle_display_name,
        "description": description,
        "hou_return_rereview": True,
        "hou_return_remarks": (getattr(hou_return_decision, "remarks", None) or "").strip(),
        "hou_return_decision_id": hou_return_decision.pk,
        "package_round": getattr(hou_return_decision, "package_round", None),
        "pc_routing_note": (routing_note or "").strip(),
        "routed_by_id": routed_by.pk if routed_by else None,
        "routed_by_name": _staff_display_name(routed_by),
        "routed_at": routed_at.isoformat() if routed_at else "",
    }


def build_coordinator_decision_task_payload(proposal: FYPProposal) -> dict:
    assignment = proposal.assignment
    template = assignment.template
    cycle = template.unit_cycle
    level_display = assignment.get_level_display()
    specialization = template.specialization or ""
    cycle_display_name = cycle.display_name if cycle else ""
    title = (proposal.title or "").strip() or "Untitled proposal"
    parts = [p for p in (specialization, level_display, cycle_display_name) if p]
    description = " · ".join(parts)

    latest_ai = get_latest_ai_review(proposal)
    requester = latest_ai.requested_by if latest_ai else None
    requester_name = _staff_display_name(requester)

    return {
        "fyp_template_id": template.pk,
        "fyp_proposal_id": proposal.pk,
        "fyp_cycle_id": template.unit_cycle_id,
        "level": assignment.level,
        "proposal_title": title,
        "specialization": specialization,
        "level_display": level_display,
        "cycle_display_name": cycle_display_name,
        "ai_requested_by_id": requester.pk if requester else None,
        "ai_requested_by_name": requester_name,
        "description": description,
    }


def coordinator_decision_task_display_title(task: Task) -> str:
    payload = task.payload or {}
    if payload.get("hou_return_rereview"):
        return "Review HoU-returned FYP proposal"
    return task.title or "Review FYP proposal"


def coordinator_decision_task_object_label(task: Task) -> str:
    payload = task.payload or {}
    title = (payload.get("proposal_title") or "").strip()
    if title:
        return title
    proposal_id = payload.get("fyp_proposal_id")
    if proposal_id:
        proposal = (
            FYPProposal.objects.filter(pk=proposal_id)
            .only("title")
            .first()
        )
        if proposal and (proposal.title or "").strip():
            return proposal.title.strip()
    return ""


def coordinator_decision_task_context_line(task: Task) -> str:
    payload = task.payload or {}
    if (payload.get("description") or "").strip():
        return payload["description"].strip()
    parts = [
        (payload.get("specialization") or "").strip(),
        (payload.get("level_display") or "").strip(),
        (payload.get("cycle_display_name") or "").strip(),
    ]
    return " · ".join(p for p in parts if p)


def coordinator_decision_task_requester_line(task: Task) -> str:
    payload = task.payload or {}
    if payload.get("hou_return_rereview"):
        return "HoU remarks available"
    name = (payload.get("ai_requested_by_name") or "").strip()
    if name:
        return f"AI review requested by: {name}"
    proposal_id = payload.get("fyp_proposal_id")
    if proposal_id:
        proposal = FYPProposal.objects.filter(pk=proposal_id).first()
        if proposal:
            latest = get_latest_ai_review(proposal)
            if latest and latest.requested_by:
                return f"AI review requested by: {_staff_display_name(latest.requested_by)}"
    wf = task.workflow
    if wf and wf.created_by:
        return f"AI review requested by: {_staff_display_name(wf.created_by)}"
    return ""


def is_coordinator_decision_task(task: Task) -> bool:
    return task.task_type == TASK_COORDINATOR_DECISION


def build_supervisor_proposal_task_payload(
    *,
    assignment: FYPSupervisorAssignment,
    replacement_proposal: FYPProposal | None = None,
    rejected_proposal: FYPProposal | None = None,
    requested_by: AbstractBaseUser | None = None,
    is_replacement: bool = False,
) -> dict:
    template = assignment.template
    cycle = template.unit_cycle
    level_display = assignment.get_level_display()
    specialization = template.specialization or ""
    cycle_display_name = (cycle.display_name if cycle else "") or ""
    slot_number = replacement_proposal.slot if replacement_proposal else None
    parts = [p for p in (specialization, level_display, cycle_display_name) if p]
    if slot_number is not None:
        parts.insert(2, f"Slot {slot_number}")
    description = " · ".join(parts)
    requester_name = _staff_display_name(requested_by) if requested_by else ""
    payload = {
        "fyp_template_id": template.pk,
        "fyp_supervisor_assignment_id": assignment.pk,
        "fyp_cycle_id": template.unit_cycle_id,
        "level": assignment.level,
        "level_display": level_display,
        "specialization": specialization,
        "cycle_display_name": cycle_display_name,
        "slot_number": slot_number,
        "description": description,
        "supervisor_display_name": _staff_display_name(assignment.supervisor),
        "is_replacement": bool(is_replacement),
    }
    if replacement_proposal is not None:
        payload["fyp_proposal_id"] = replacement_proposal.pk
        payload["replacement_proposal_id"] = replacement_proposal.pk
    if rejected_proposal is not None:
        payload["rejected_proposal_id"] = rejected_proposal.pk
    if requested_by is not None:
        payload["requested_by_id"] = requested_by.pk
        payload["requested_by_name"] = requester_name
    return payload


def supervisor_proposal_task_title(*, is_replacement: bool = False) -> str:
    if is_replacement:
        return "Submit replacement FYP proposal"
    return "Submit FYP proposals"


def _assignment_for_supervisor_task(task: Task) -> FYPSupervisorAssignment | None:
    payload = task.payload or {}
    aid = payload.get("fyp_supervisor_assignment_id")
    if aid:
        return (
            FYPSupervisorAssignment.objects.select_related("template", "template__unit_cycle")
            .filter(pk=aid)
            .first()
        )
    template_id = payload.get("fyp_template_id")
    assignee_id = task.assigned_to_id
    if template_id and assignee_id:
        qs = FYPSupervisorAssignment.objects.filter(
            template_id=template_id, supervisor_id=assignee_id
        ).select_related("template", "template__unit_cycle")
        if qs.count() == 1:
            return qs.first()
    wf = task.workflow
    if wf and wf.workflow_type == "FYP_TEMPLATE" and assignee_id:
        ctx_tid = (wf.context or {}).get("fyp_template_id")
        if ctx_tid:
            qs = FYPSupervisorAssignment.objects.filter(
                template_id=ctx_tid, supervisor_id=assignee_id
            ).select_related("template", "template__unit_cycle")
            if qs.count() == 1:
                return qs.first()
    return None


def _rejection_requester_for_assignment(assignment: FYPSupervisorAssignment) -> str:
    rejected = (
        FYPProposal.objects.filter(
            assignment=assignment,
            slot__gte=FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
            status=FYPProposal.STATUS_COORDINATOR_REJECTED,
        )
        .order_by("-updated_at", "-pk")
        .first()
    )
    if rejected is None:
        return ""
    review = rejected.coordinator_reviews.select_related("decided_by__staff_profile").order_by(
        "-decided_at", "-pk"
    ).first()
    if review and review.decided_by:
        return _staff_display_name(review.decided_by)
    return ""


def resolve_supervisor_proposal_task_display(task: Task) -> _SupervisorTaskDisplayState:
    from .services import assignment_needs_replacement_submission, supervisor_actionable_proposals_for_assignment

    payload = task.payload or {}
    assignment = _assignment_for_supervisor_task(task)
    state = _SupervisorTaskDisplayState(
        is_replacement=bool(payload.get("is_replacement")),
        slot_number=payload.get("slot_number"),
        specialization=(payload.get("specialization") or "").strip(),
        level_display=(payload.get("level_display") or "").strip(),
        cycle_display_name=(payload.get("cycle_display_name") or "").strip(),
        description=(payload.get("description") or "").strip(),
        requested_by_name=(payload.get("requested_by_name") or "").strip(),
        assignment_id=assignment.pk if assignment else payload.get("fyp_supervisor_assignment_id"),
    )
    if assignment is None:
        return state

    template = assignment.template
    cycle = template.unit_cycle
    if not state.specialization:
        state.specialization = template.specialization or ""
    if not state.level_display:
        state.level_display = assignment.get_level_display()
    if not state.cycle_display_name:
        state.cycle_display_name = (cycle.display_name if cycle else "") or ""

    needs_replacement = assignment_needs_replacement_submission(assignment)
    actionable = supervisor_actionable_proposals_for_assignment(assignment) or []
    if needs_replacement:
        state.is_replacement = True
        if state.slot_number is None and actionable:
            state.slot_number = actionable[0].slot
        if not state.requested_by_name:
            state.requested_by_name = _rejection_requester_for_assignment(assignment)

    if not state.slot_number and actionable and state.is_replacement:
        state.slot_number = actionable[0].slot

    parts = [p for p in (state.specialization, state.level_display, state.cycle_display_name) if p]
    if state.is_replacement and state.slot_number is not None:
        parts.insert(2, f"Slot {state.slot_number}")
    state.description = " · ".join(parts)
    return state


def supervisor_proposal_task_display_title(task: Task) -> str:
    state = resolve_supervisor_proposal_task_display(task)
    return supervisor_proposal_task_title(is_replacement=state.is_replacement)


def is_supervisor_proposal_task(task: Task) -> bool:
    return task.task_type == TASK_SUPERVISOR


def supervisor_proposal_task_object_label(task: Task) -> str:
    state = resolve_supervisor_proposal_task_display(task)
    if state.is_replacement:
        if state.slot_number:
            return f"Replacement proposal · slot {state.slot_number}"
        return "Replacement proposal"
    specialization = state.specialization
    if specialization:
        return specialization
    return ""


def supervisor_proposal_task_context_line(task: Task) -> str:
    state = resolve_supervisor_proposal_task_display(task)
    if state.description:
        return state.description
    parts = [
        state.specialization,
        state.level_display,
        state.cycle_display_name,
    ]
    if state.is_replacement and state.slot_number is not None:
        parts.insert(2, f"Slot {state.slot_number}")
    return " · ".join(p for p in parts if p)


def supervisor_proposal_task_requester_line(task: Task) -> str:
    state = resolve_supervisor_proposal_task_display(task)
    if state.is_replacement:
        if state.requested_by_name:
            return f"Requested by: {state.requested_by_name}"
        return "Requested after Level Project Coordinator rejection"
    return ""


def maybe_refresh_supervisor_proposal_task_record(task: Task) -> None:
    """Persist enriched title/payload for open legacy supervisor tasks (no manual DB cleanup)."""
    if task.task_type != TASK_SUPERVISOR or task.status not in ("TODO", "DOING"):
        return
    state = resolve_supervisor_proposal_task_display(task)
    assignment = _assignment_for_supervisor_task(task)
    if assignment is None:
        return
    from .services import supervisor_actionable_proposals_for_assignment

    drafts = supervisor_actionable_proposals_for_assignment(assignment) or []
    replacement = drafts[0] if drafts else None
    rejected = None
    if state.is_replacement:
        rejected = (
            FYPProposal.objects.filter(
                assignment=assignment,
                slot__gte=FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
                status=FYPProposal.STATUS_COORDINATOR_REJECTED,
            )
            .order_by("-updated_at", "-pk")
            .first()
        )
    payload = build_supervisor_proposal_task_payload(
        assignment=assignment,
        replacement_proposal=replacement if state.is_replacement else None,
        rejected_proposal=rejected,
        requested_by=None,
        is_replacement=state.is_replacement,
    )
    if state.requested_by_name:
        payload["requested_by_name"] = state.requested_by_name
    title = supervisor_proposal_task_display_title(task)
    current_payload = task.payload or {}
    if task.title == title and current_payload == payload:
        return
    task.title = title
    task.payload = payload
    task.save(update_fields=["title", "payload"])


def build_hou_approval_task_payload(template: FYPTemplate) -> dict:
    from .models import FYPProposal

    cycle = template.unit_cycle
    cycle_display_name = cycle.display_name if cycle else f"{template.semester} {template.academic_year}".strip()
    selected_count = FYPProposal.objects.filter(
        assignment__template=template,
        selected_for_hou=True,
    ).count()
    levels = list(
        FYPProposal.objects.filter(assignment__template=template, selected_for_hou=True)
        .values_list("assignment__level", flat=True)
        .distinct()
    )
    specialization = template.specialization or ""
    description = " · ".join(p for p in (specialization, cycle_display_name) if p)
    return {
        "fyp_template_id": template.pk,
        "fyp_cycle_id": template.unit_cycle_id,
        "specialization": specialization,
        "cycle_display_name": cycle_display_name,
        "selected_count": selected_count,
        "levels": levels,
        "description": description,
    }


def is_hou_approval_task(task: Task) -> bool:
    return task.task_type == TASK_HOU


def hou_approval_task_display_title(task: Task) -> str:
    return "Review FYP proposal package"


def hou_approval_task_context_line(task: Task) -> str:
    payload = task.payload or {}
    if (payload.get("description") or "").strip():
        return payload["description"].strip()
    parts = [
        (payload.get("specialization") or "").strip(),
        (payload.get("cycle_display_name") or "").strip(),
    ]
    return " · ".join(p for p in parts if p)


def hou_approval_task_count_line(task: Task) -> str:
    payload = task.payload or {}
    count = payload.get("selected_count")
    if count is None:
        template_id = payload.get("fyp_template_id")
        if template_id:
            from .models import FYPProposal

            count = FYPProposal.objects.filter(
                assignment__template_id=template_id,
                selected_for_hou=True,
            ).count()
    if not count:
        return ""
    plural = "proposals" if count != 1 else "proposal"
    return f"{count} {plural} included"


def maybe_refresh_hou_approval_task_record(task: Task) -> None:
    payload = task.payload or {}
    template_id = payload.get("fyp_template_id")
    if not template_id:
        return
    template = FYPTemplate.objects.filter(pk=template_id).select_related("unit_cycle").first()
    if not template:
        return
    new_payload = build_hou_approval_task_payload(template)
    title = hou_approval_task_display_title(task)
    if task.title == title and (task.payload or {}) == new_payload:
        return
    task.title = title
    task.payload = new_payload
    task.save(update_fields=["title", "payload"])


def build_hou_returned_proposal_task_payload(
    *,
    template: FYPTemplate,
    proposal: FYPProposal,
    decision,
    returned_by: AbstractBaseUser | None,
) -> dict:
    assignment = proposal.assignment
    cycle = template.unit_cycle
    cycle_display_name = cycle.display_name if cycle else f"{template.semester} {template.academic_year}".strip()
    title = (proposal.title or "").strip() or "Untitled proposal"
    specialization = template.specialization or ""
    description = " · ".join(p for p in (specialization, cycle_display_name) if p)
    decided_at = getattr(decision, "decided_at", None)
    return {
        "fyp_template_id": template.pk,
        "fyp_cycle_id": template.unit_cycle_id,
        "fyp_proposal_id": proposal.pk,
        "proposal_title": title,
        "specialization": specialization,
        "level": assignment.level,
        "supervisor_name": _staff_display_name(assignment.supervisor),
        "package_round": decision.package_round,
        "hou_return_remarks": (decision.remarks or "").strip(),
        "returned_by_id": returned_by.pk if returned_by else None,
        "returned_by_name": _staff_display_name(returned_by),
        "returned_at": decided_at.isoformat() if decided_at else "",
        "cycle_display_name": cycle_display_name,
        "description": description,
    }


def is_hou_returned_proposal_task(task: Task) -> bool:
    return task.task_type == TASK_HOU_PROPOSAL_RETURNED


def hou_returned_proposal_task_display_title(task: Task) -> str:
    return "Review returned FYP proposal"


def hou_returned_proposal_task_object_label(task: Task) -> str:
    payload = task.payload or {}
    title = (payload.get("proposal_title") or "").strip()
    if title:
        return title
    proposal_id = payload.get("fyp_proposal_id")
    if proposal_id:
        proposal = FYPProposal.objects.filter(pk=proposal_id).only("title").first()
        if proposal and (proposal.title or "").strip():
            return proposal.title.strip()
    return ""


def hou_returned_proposal_task_context_line(task: Task) -> str:
    payload = task.payload or {}
    if (payload.get("description") or "").strip():
        return payload["description"].strip()
    parts = [
        (payload.get("specialization") or "").strip(),
        (payload.get("cycle_display_name") or "").strip(),
    ]
    return " · ".join(p for p in parts if p)


def hou_returned_proposal_task_requester_line(task: Task) -> str:
    return "Returned by HoU · remarks available"


def _revision_request_coordinator_review(proposal: FYPProposal):
    from .models import CoordinatorProposalDecision

    return (
        proposal.coordinator_reviews.filter(
            decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION
        )
        .select_related("decided_by__staff_profile", "ai_review")
        .order_by("-decided_at", "-pk")
        .first()
    )


def build_supervisor_revision_task_payload(
    *,
    proposal: FYPProposal,
    coordinator_review=None,
) -> dict:
    """Enriched payload for supervisor LPC/panel revision tasks (H1)."""
    assignment = proposal.assignment
    template = assignment.template
    cycle = template.unit_cycle
    level_display = assignment.get_level_display()
    specialization = template.specialization or ""
    cycle_display_name = (
        (cycle.display_name if cycle else "")
        or f"{template.semester} {template.academic_year}".strip()
    )
    title = (proposal.title or "").strip() or "Untitled proposal"
    supervisor_name = _staff_display_name(assignment.supervisor)
    parts = [
        specialization,
        level_display,
        f"Slot {proposal.slot}",
        cycle_display_name,
    ]
    description = " · ".join(p for p in parts if p)
    payload = {
        "fyp_template_id": template.pk,
        "fyp_proposal_id": proposal.pk,
        "fyp_supervisor_assignment_id": assignment.pk,
        "fyp_cycle_id": template.unit_cycle_id,
        "level": assignment.level,
        "level_display": level_display,
        "proposal_title": title,
        "specialization": specialization,
        "cycle_display_name": cycle_display_name,
        "slot_number": proposal.slot,
        "supervisor_name": supervisor_name,
        "description": description,
        "is_lpc_revision": False,
    }
    review = coordinator_review or _revision_request_coordinator_review(proposal)
    if review is not None:
        lpc = review.decided_by
        payload.update(
            {
                "is_lpc_revision": True,
                "lpc_id": lpc.pk if lpc else None,
                "lpc_name": _staff_display_name(lpc),
                "coordinator_review_id": review.pk,
                "decision_remarks": (review.remarks or "").strip(),
                "suggested_updated_title": (review.approved_title or "").strip(),
                "decided_at": review.decided_at.isoformat() if review.decided_at else "",
                "decision_label": "Approve with modifications",
            }
        )
        if review.ai_review_id:
            payload["ai_review_id"] = review.ai_review_id
    return payload


def supervisor_revision_task_display_title(_task: Task) -> str:
    return "Revise FYP proposal"


def is_supervisor_revision_task(task: Task) -> bool:
    return task.task_type == TASK_SUPERVISOR_REVISION


def supervisor_revision_task_object_label(task: Task) -> str:
    payload = task.payload or {}
    title = (payload.get("proposal_title") or "").strip()
    if title:
        return title
    proposal_id = payload.get("fyp_proposal_id")
    if proposal_id:
        proposal = FYPProposal.objects.filter(pk=proposal_id).only("title").first()
        if proposal and (proposal.title or "").strip():
            return proposal.title.strip()
    return ""


def supervisor_revision_task_context_line(task: Task) -> str:
    payload = task.payload or {}
    if (payload.get("description") or "").strip():
        return payload["description"].strip()
    parts = [
        (payload.get("specialization") or "").strip(),
        (payload.get("level_display") or "").strip(),
        (
            f"Slot {payload['slot_number']}"
            if payload.get("slot_number") is not None
            else ""
        ),
        (payload.get("cycle_display_name") or "").strip(),
    ]
    return " · ".join(p for p in parts if p)


def supervisor_revision_task_requester_line(task: Task) -> str:
    payload = task.payload or {}
    name = (payload.get("lpc_name") or "").strip()
    if name:
        return f"Requested by: {name}"
    proposal_id = payload.get("fyp_proposal_id")
    if proposal_id:
        proposal = (
            FYPProposal.objects.filter(pk=proposal_id)
            .prefetch_related("coordinator_reviews__decided_by__staff_profile")
            .first()
        )
        if proposal:
            review = _revision_request_coordinator_review(proposal)
            if review and review.decided_by:
                return f"Requested by: {_staff_display_name(review.decided_by)}"
    return "Requested by: Level Project Coordinator"


def maybe_refresh_supervisor_revision_task_record(task: Task) -> None:
    """Persist enriched title/payload for open legacy supervisor revision tasks."""
    if task.task_type != TASK_SUPERVISOR_REVISION or task.status not in ("TODO", "DOING"):
        return
    payload = task.payload or {}
    proposal_id = payload.get("fyp_proposal_id")
    if not proposal_id:
        return
    proposal = (
        FYPProposal.objects.filter(pk=proposal_id)
        .select_related("assignment__template", "assignment__template__unit_cycle", "assignment__supervisor")
        .prefetch_related("coordinator_reviews__decided_by__staff_profile", "coordinator_reviews__ai_review")
        .first()
    )
    if proposal is None:
        return
    review = None
    review_id = payload.get("coordinator_review_id")
    if review_id:
        from .models import FYPProposalCoordinatorReview

        review = FYPProposalCoordinatorReview.objects.filter(pk=review_id).first()
    new_payload = build_supervisor_revision_task_payload(
        proposal=proposal,
        coordinator_review=review,
    )
    title = supervisor_revision_task_display_title(task)
    if task.title == title and (task.payload or {}) == new_payload:
        return
    task.title = title
    task.payload = new_payload
    task.save(update_fields=["title", "payload"])


def build_supervisor_revision_feedback_context(proposal: FYPProposal) -> dict | None:
    """LPC feedback card context for the supervisor revision page."""
    from .models import FYPProposalAIReviewStatus

    review = _revision_request_coordinator_review(proposal)
    if review is None:
        return None
    suggested = (review.approved_title or "").strip()
    ai_guidance_note = ""
    if review.ai_review_id and review.ai_review.status == FYPProposalAIReviewStatus.COMPLETED:
        ai_guidance_note = "AI guidance was available at decision time."
    return {
        "requested_by_name": _staff_display_name(review.decided_by),
        "requested_at": review.decided_at,
        "decision_label": "Approve with modifications",
        "remarks": (review.remarks or "").strip(),
        "suggested_updated_title": suggested,
        "suggested_updated_title_display": suggested or "No revised title was suggested.",
        "ai_guidance_note": ai_guidance_note,
    }


def build_supervisor_revision_page_context(proposal: FYPProposal) -> dict:
    from django.urls import reverse

    assignment = proposal.assignment
    template = assignment.template
    parts = [
        template.specialization or "",
        template.unit or "",
        template.get_branch_display(),
        assignment.get_level_display(),
        f"Slot {proposal.slot}",
    ]
    context_line = " · ".join(p for p in parts if p)
    if template.unit_cycle_id:
        proposals_back_url = reverse(
            "final_year_projects:specialization_proposals",
            args=[template.unit_cycle_id, template.pk],
        )
        proposals_back_label = "Back to proposals"
        cycle_linked = True
    else:
        proposals_back_url = reverse("final_year_projects:detail", args=[template.pk])
        proposals_back_label = "Back to template workspace"
        cycle_linked = False
    feedback = build_supervisor_revision_feedback_context(proposal)
    suggested_title_hint = feedback["suggested_updated_title"] if feedback else ""
    return {
        "context_line": context_line,
        "proposals_back_url": proposals_back_url,
        "proposals_back_label": proposals_back_label,
        "cycle_linked": cycle_linked,
        "lpc_feedback": feedback,
        "suggested_title_hint": suggested_title_hint,
    }


def build_student_correction_lpc_review_task_payload(request_obj, *, requested_by=None) -> dict:
    from . import correction_services as corr
    from .models import ProjectCoordinatorLevel

    proposal = request_obj.proposal
    template = request_obj.template
    cycle = template.unit_cycle
    assignment = proposal.assignment if proposal else None
    if assignment:
        level_display = assignment.get_level_display()
        slot_number = proposal.slot
    else:
        level_display = dict(ProjectCoordinatorLevel.choices).get(
            request_obj.level, request_obj.level or ""
        )
        slot_number = None
    specialization = template.specialization or ""
    cycle_display_name = cycle.display_name if cycle else ""
    title = ""
    if proposal:
        title = (proposal.title or "").strip() or "Untitled proposal"
    item_count = corr.correction_item_count(request_obj)
    requester = requested_by or request_obj.requested_by
    operations = corr.correction_operations_summary(request_obj)
    parts = [p for p in (specialization, level_display, cycle_display_name) if p]
    return {
        "fyp_template_id": template.pk,
        "fyp_proposal_id": proposal.pk if proposal else None,
        "fyp_cycle_id": template.unit_cycle_id,
        "fyp_correction_request_id": request_obj.pk,
        "correction_request_id": request_obj.pk,
        "proposal_id": proposal.pk if proposal else None,
        "proposal_title": title,
        "template_id": template.pk,
        "cycle_id": template.unit_cycle_id,
        "cycle_display_name": cycle_display_name,
        "specialization": specialization,
        "level": request_obj.level,
        "level_display": level_display,
        "slot_number": slot_number,
        "description": " · ".join(parts),
        "item_count": item_count,
        "operations_summary": operations,
        "details": f"Student group correction · {item_count} requested change"
        + ("s" if item_count != 1 else ""),
        "requested_by_id": requester.pk if requester else None,
        "requester_id": requester.pk if requester else None,
        "requester_name": _staff_display_name(requester),
        "requested_by_name": _staff_display_name(requester),
    }


def build_student_correction_apply_task_payload(request_obj, *, reviewed_by=None) -> dict:
    from . import correction_services as corr

    proposal = request_obj.proposal
    template = request_obj.template
    cycle = template.unit_cycle
    assignment = proposal.assignment if proposal else None
    level_display = assignment.get_level_display() if assignment else (request_obj.level or "")
    slot_number = proposal.slot if proposal else None
    specialization = template.specialization or ""
    cycle_display_name = cycle.display_name if cycle else ""
    title = ""
    if proposal:
        title = (proposal.title or "").strip() or "Untitled proposal"
    item_count = corr.correction_item_count(request_obj)
    reviewer = reviewed_by or request_obj.level_reviewed_by
    operations = corr.correction_operations_summary(request_obj)
    parts = [p for p in (specialization, level_display, cycle_display_name) if p]
    return {
        "fyp_template_id": template.pk,
        "fyp_proposal_id": proposal.pk if proposal else None,
        "fyp_cycle_id": template.unit_cycle_id,
        "fyp_correction_request_id": request_obj.pk,
        "correction_request_id": request_obj.pk,
        "proposal_id": proposal.pk if proposal else None,
        "proposal_title": title,
        "template_id": template.pk,
        "cycle_id": template.unit_cycle_id,
        "cycle_display_name": cycle_display_name,
        "specialization": specialization,
        "level": request_obj.level,
        "level_display": level_display,
        "slot_number": slot_number,
        "description": " · ".join(parts),
        "item_count": item_count,
        "operations_summary": operations,
        "details": f"LPC reviewed · {item_count} requested change"
        + ("s" if item_count != 1 else ""),
        "requested_by_id": reviewer.pk if reviewer else None,
        "requester_id": reviewer.pk if reviewer else None,
        "requester_name": _staff_display_name(reviewer),
        "requested_by_name": _staff_display_name(reviewer),
    }


def is_student_correction_task(task) -> bool:
    return (task.task_type or "") in (
        "FYP_STUDENT_CORRECTION_LPC_REVIEW",
        "FYP_STUDENT_CORRECTION_APPLY",
    )


def maybe_refresh_student_correction_task_record(task) -> None:
    if not is_student_correction_task(task) or task.status not in ("TODO", "DOING"):
        return
    payload = task.payload or {}
    req_id = payload.get("fyp_correction_request_id") or payload.get("correction_request_id")
    if not req_id:
        return
    from .models import FYPCorrectionRequest

    request_obj = (
        FYPCorrectionRequest.objects.filter(pk=req_id)
        .select_related(
            "template",
            "template__unit_cycle",
            "proposal",
            "proposal__assignment",
            "requested_by__staff_profile",
            "level_reviewed_by__staff_profile",
        )
        .prefetch_related("items")
        .first()
    )
    if request_obj is None:
        return
    if (task.task_type or "") == "FYP_STUDENT_CORRECTION_APPLY":
        new_payload = build_student_correction_apply_task_payload(request_obj)
        title = "Apply FYP student correction request"
    else:
        new_payload = build_student_correction_lpc_review_task_payload(request_obj)
        title = "Review FYP student correction request"
    if task.title == title and (task.payload or {}) == new_payload:
        return
    task.title = title
    task.payload = new_payload
    task.save(update_fields=["title", "payload"])


def student_correction_task_display_title(task) -> str:
    if (task.task_type or "") == "FYP_STUDENT_CORRECTION_APPLY":
        return "Apply FYP student correction request"
    return "Review FYP student correction request"


def student_correction_task_object_label(task) -> str:
    payload = task.payload or {}
    return (payload.get("proposal_title") or "").strip() or "FYP student correction"


def student_correction_task_context_line(task) -> str:
    payload = task.payload or {}
    desc = (payload.get("description") or "").strip()
    if desc:
        return desc
    parts = [
        (payload.get("specialization") or "").strip(),
        (payload.get("level_display") or "").strip(),
        (payload.get("cycle_display_name") or "").strip(),
    ]
    return " · ".join(p for p in parts if p)


def student_correction_task_details_line(task) -> str:
    payload = task.payload or {}
    return (payload.get("details") or "").strip()


def student_correction_task_requester_line(task) -> str:
    payload = task.payload or {}
    name = (
        (payload.get("requester_name") or "").strip()
        or (payload.get("requested_by_name") or "").strip()
    )
    if not name:
        return ""
    if (task.task_type or "") == "FYP_STUDENT_CORRECTION_APPLY":
        return f"Reviewed by: {name}"
    return f"Requested by: {name}"
