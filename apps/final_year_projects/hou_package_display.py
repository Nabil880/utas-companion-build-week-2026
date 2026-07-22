"""Cycle-first Head of Unit package display context."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.urls import reverse

from . import hou_package_services as hou_pkg
from . import permissions as perm
from .models import FYP_ARCHIVED_PROPOSAL_SLOT_BASE, FYPTemplate, FYPProposal
from .proposal_status import APPROVED_FOR_HOU_STATUSES
from .hou_return_routing_services import (
    hou_return_route_display,
    proposal_hou_return_blocks_inclusion,
    proposal_hou_return_pending_pc_routing,
)
from .task_display import _staff_display_name


def hou_package_editable(template: FYPTemplate) -> bool:
    if template.hou_package_state in (
        FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
        FYPTemplate.HOU_PACKAGE_APPROVED,
    ):
        return False
    if template.hou_approved_at:
        return False
    return True


def proposal_eligible_for_hou_package_inclusion(proposal: FYPProposal) -> bool:
    if proposal.status not in APPROVED_FOR_HOU_STATUSES:
        return False
    if proposal.slot >= FYP_ARCHIVED_PROPOSAL_SLOT_BASE:
        return False
    return True


def _eligible_proposals_qs(template: FYPTemplate):
    return FYPProposal.objects.filter(
        assignment__template=template,
        status__in=APPROVED_FOR_HOU_STATUSES,
        slot__lt=FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    )


def hou_package_state_label(template: FYPTemplate, *, selected_count: int) -> str:
    state = template.hou_package_state or ""
    if state == FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU:
        return "Submitted to HoU"
    if state == FYPTemplate.HOU_PACKAGE_RETURNED:
        return "Returned by HoU"
    if state == FYPTemplate.HOU_PACKAGE_APPROVED or template.hou_approved_at:
        return "Approved by HoU"
    if selected_count > 0:
        plural = "proposals" if selected_count != 1 else "proposal"
        return f"HoU package draft: {selected_count} {plural} included"
    return "Not submitted"


def proposal_hou_package_status_label(template: FYPTemplate, proposal: FYPProposal) -> str:
    if hou_pkg.proposal_hou_returned(proposal):
        return "Returned by HoU"
    if hou_pkg.proposal_hou_approved(proposal):
        return "Approved by HoU"
    if not proposal.selected_for_hou:
        return "Not included"
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU:
        return "Submitted to HoU"
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_RETURNED:
        return "Returned by HoU"
    return "Included in draft package"


def _decision_counts_line(counts: dict[str, int]) -> str:
    return (
        f"{counts['approved_count']} approved · "
        f"{counts['returned_count']} returned · "
        f"{counts['pending_count']} pending"
    )


def _package_review_note(template: FYPTemplate, counts: dict[str, int]) -> str:
    if counts.get("returned_count", 0) < 1:
        return ""
    returned = counts["returned_count"]
    plural = "proposals" if returned != 1 else "proposal"
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_RETURNED:
        return f"Review returned {plural} before resubmitting to HoU."
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_APPROVED:
        return f"{returned} returned {plural} were not approved by HoU."
    return ""


def _submit_disabled_reason(user: AbstractBaseUser, template: FYPTemplate, *, selected_count: int) -> str:
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU:
        return "Package already submitted to Head of Unit."
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_APPROVED or template.hou_approved_at:
        return "Package already approved by Head of Unit."
    if selected_count < 1:
        return "Select at least one coordinator-approved proposal for the Head of Unit package."
    if not perm.user_may_submit_hou_package_phase4(user, template):
        return "Only Program Coordinator or Unit Project Coordinator can submit the Head of Unit package."
    return ""


def _user_may_manage_hou_package(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    return bool(
        user.is_superuser
        or perm.user_is_upc_for_template(user, template)
        or perm.user_is_program_coordinator_for_template(user, template)
    )


def build_hou_package_context(user: AbstractBaseUser, template: FYPTemplate) -> dict:
    selected_qs = FYPProposal.objects.filter(
        assignment__template=template,
        selected_for_hou=True,
    )
    selected_count = selected_qs.count()
    eligible_count = _eligible_proposals_qs(template).count()
    selected_ids = list(selected_qs.values_list("pk", flat=True))
    editable = hou_package_editable(template)
    can_view = perm.user_may_view_hou_package_status(user, template)
    counts = hou_pkg.hou_proposal_decision_counts(template)
    show_decision_counts = template.hou_package_state in (
        FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
        FYPTemplate.HOU_PACKAGE_APPROVED,
        FYPTemplate.HOU_PACKAGE_RETURNED,
    ) or (counts["approved_count"] + counts["returned_count"]) > 0
    can_submit = bool(
        getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False)
        and perm.user_may_submit_hou_package_phase4(user, template)
        and selected_count > 0
        and editable
    )
    can_toggle = bool(
        getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False)
        and editable
        and _user_may_manage_hou_package(user, template)
    )
    submit_disabled_reason = ""
    if editable and selected_count > 0 and not can_submit:
        submit_disabled_reason = _submit_disabled_reason(user, template, selected_count=selected_count)
    elif editable and selected_count < 1:
        submit_disabled_reason = _submit_disabled_reason(user, template, selected_count=selected_count)

    cycle = template.unit_cycle
    proposals_url = ""
    submit_url = reverse("final_year_projects:submit_hou_package", args=[template.pk])
    if cycle:
        proposals_url = reverse(
            "final_year_projects:specialization_proposals",
            args=[cycle.pk, template.pk],
        )

    return {
        "package_state": template.hou_package_state or "",
        "state_label": hou_package_state_label(template, selected_count=selected_count),
        "selected_count": selected_count,
        "eligible_count": eligible_count,
        "decision_counts": counts,
        "decision_counts_line": _decision_counts_line(counts) if show_decision_counts else "",
        "package_review_note": _package_review_note(template, counts),
        "can_toggle": can_toggle,
        "can_submit": can_submit,
        "can_view": can_view,
        "submit_disabled_reason": submit_disabled_reason,
        "returned_remarks": (template.hou_return_remarks or "").strip(),
        "selected_proposal_ids": selected_ids,
        "editable": editable,
        "proposals_url": proposals_url,
        "submit_url": submit_url,
        "toggle_hou_url_name": "final_year_projects:proposal_toggle_hou",
    }


def build_proposal_hou_card_fields(
    user: AbstractBaseUser,
    *,
    template: FYPTemplate,
    proposal: FYPProposal,
    package_ctx: dict,
    cycle,
) -> dict:
    eligible = proposal_eligible_for_hou_package_inclusion(proposal)
    can_toggle_proposal = perm.user_may_toggle_select_for_hou_phase4(user, proposal)
    editable = package_ctx.get("editable", False)
    returned = hou_pkg.proposal_hou_returned(proposal)
    approved = hou_pkg.proposal_hou_approved(proposal)
    decision = hou_pkg.latest_hou_decision_for_proposal(proposal) if returned else None
    can_manage = _user_may_manage_hou_package(user, template)
    inclusion_blocked = proposal_hou_return_blocks_inclusion(proposal)
    show_include = bool(
        can_toggle_proposal
        and eligible
        and not proposal.selected_for_hou
        and editable
        and not inclusion_blocked
    )
    show_remove = bool(
        can_toggle_proposal and proposal.selected_for_hou and editable and not inclusion_blocked
    )
    next_url = package_ctx.get("proposals_url") or ""
    detail_url = ""
    if cycle:
        detail_url = reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[cycle.pk, template.pk, proposal.pk],
        )
    remarks = (decision.remarks or "").strip() if decision else ""
    return {
        "hou_status_label": proposal_hou_package_status_label(template, proposal),
        "hou_returned": returned,
        "hou_approved": approved,
        "hou_return_remarks_snippet": remarks,
        "show_review_returned_proposal": returned and can_manage and bool(detail_url),
        "review_returned_proposal_url": detail_url,
        "show_correction_required_note": returned and can_manage,
        "correction_required_note": "Correction required before resubmission",
        "show_include_hou": show_include,
        "show_remove_hou": show_remove,
        "toggle_hou_url": reverse("final_year_projects:proposal_toggle_hou", args=[proposal.pk]),
        "hou_next_url": next_url,
    }


def build_proposal_hou_detail_fields(
    user: AbstractBaseUser,
    *,
    template: FYPTemplate,
    proposal: FYPProposal,
    package_ctx: dict,
) -> dict:
    card = build_proposal_hou_card_fields(
        user,
        template=template,
        proposal=proposal,
        package_ctx=package_ctx,
        cycle=template.unit_cycle,
    )
    returned = card.get("hou_returned", False)
    decision = hou_pkg.latest_hou_decision_for_proposal(proposal) if returned else None
    can_manage = _user_may_manage_hou_package(user, template)
    pending_routing = proposal_hou_return_pending_pc_routing(proposal)
    can_route = pending_routing and perm.user_may_route_hou_returned_proposal(user, proposal)
    # Route label may still exist on the proposal after later HoU re-approval;
    # only surface it as current state while the latest decision is Returned.
    routed_label = hou_return_route_display(proposal) if returned else ""
    return {
        **card,
        "can_view_package": package_ctx.get("can_view", False),
        "package_state_label": package_ctx.get("state_label", ""),
        "proposals_url": package_ctx.get("proposals_url", ""),
        "hou_returned_by": _staff_display_name(decision.decided_by) if decision else "",
        "hou_returned_at": decision.decided_at if decision else None,
        "hou_return_remarks": (decision.remarks or "").strip() if decision else "",
        "show_correction_required_message": pending_routing and can_manage,
        "correction_required_message": (
            "This proposal must be corrected before it can be resubmitted to HoU."
        ),
        "show_hou_return_routing_card": can_route,
        "hou_return_routed_label": routed_label,
        "show_hou_return_routed_status": returned and bool(routed_label),
    }


def build_hou_package_dashboard_card(
    user: AbstractBaseUser,
    *,
    cycle,
    template: FYPTemplate,
    package_ctx: dict,
) -> dict | None:
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        return None
    if not package_ctx.get("can_view"):
        return None
    proposals_url = reverse(
        "final_year_projects:specialization_proposals",
        args=[cycle.pk, template.pk],
    )
    return {
        "state_label": package_ctx["state_label"],
        "selected_count": package_ctx["selected_count"],
        "eligible_count": package_ctx["eligible_count"],
        "decision_counts_line": package_ctx.get("decision_counts_line", ""),
        "package_review_note": package_ctx.get("package_review_note", ""),
        "proposals_url": proposals_url,
        "can_submit": package_ctx.get("can_submit", False),
        "submit_url": package_ctx.get("submit_url", ""),
        "submit_disabled_reason": package_ctx.get("submit_disabled_reason", ""),
        "returned_remarks": package_ctx.get("returned_remarks", ""),
    }
