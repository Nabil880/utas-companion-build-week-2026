"""
Shared FYP project workspace eligibility rules (C4/C6A).
"""

from __future__ import annotations

from django.db.models import Count

from . import hou_package_services as hou_pkg
from .proposal_status import APPROVED_PROPOSAL_STATUSES
from .models import FYPTemplate, FYPProposal


def _hou_approved_proposal_ids(template: FYPTemplate) -> list[int]:
    return list(
        hou_pkg.approved_hou_proposals_for_template(template).values_list("pk", flat=True)
    )


def proposal_is_workspace_ready(*, proposal: FYPProposal, template: FYPTemplate) -> bool:
    if not hou_pkg.proposal_hou_approved(proposal):
        return False
    if not proposal.selected_for_hou:
        return False
    if proposal.status not in APPROVED_PROPOSAL_STATUSES:
        return False
    return proposal.students.exists()


def proposal_is_pending_workspace(*, proposal: FYPProposal, template: FYPTemplate) -> bool:
    """HoU-approved and selected, accepted status, but no students yet."""
    if not hou_pkg.proposal_hou_approved(proposal):
        return False
    if not proposal.selected_for_hou:
        return False
    if proposal.status not in APPROVED_PROPOSAL_STATUSES:
        return False
    return not proposal.students.exists()


def workspace_ready_proposals_qs(template: FYPTemplate):
    approved_ids = _hou_approved_proposal_ids(template)
    if not approved_ids:
        return FYPProposal.objects.none()
    return (
        FYPProposal.objects.filter(
            assignment__template=template,
            pk__in=approved_ids,
            selected_for_hou=True,
            status__in=APPROVED_PROPOSAL_STATUSES,
        )
        .annotate(_student_count=Count("students"))
        .filter(_student_count__gt=0)
        .select_related("assignment__supervisor", "assignment__supervisor__staff_profile")
        .prefetch_related("students")
        .order_by("assignment__level", "assignment__supervisor_id", "slot")
    )


def pending_workspace_proposal_count(template: FYPTemplate) -> int:
    approved_ids = _hou_approved_proposal_ids(template)
    if not approved_ids:
        return 0
    return (
        FYPProposal.objects.filter(
            assignment__template=template,
            pk__in=approved_ids,
            selected_for_hou=True,
            status__in=APPROVED_PROPOSAL_STATUSES,
        )
        .annotate(_student_count=Count("students"))
        .filter(_student_count=0)
        .count()
    )
