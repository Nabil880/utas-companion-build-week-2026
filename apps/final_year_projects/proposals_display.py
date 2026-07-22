"""
Level-grouped proposal cards for specialization proposals page (C3).
"""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.urls import reverse

from . import permissions as perm
from . import services
from . import proposal_metrics as prop_metrics
from .models import (
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    FYPProposal,
    FYPUnitCycle,
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    ProjectCoordinatorLevel,
)
from . import proposal_review_display as review_display
from . import hou_package_display as hou_display
from .student_workspace_display import build_student_workspace_entry_context
from .specialization_dashboard import specialization_dashboard_title

AWAITING_SUPERVISOR_LABEL = "Awaiting supervisor"


def _panel_counts_for_template(template: FYPTemplate) -> dict[str, int]:
    counts = {lv: 0 for lv in ProjectCoordinatorLevel.values}
    for m in template.panel_memberships.all():
        counts[m.level] = counts.get(m.level, 0) + 1
    return counts


def proposal_is_submitted(proposal: FYPProposal) -> bool:
    if proposal.status != FYPProposal.STATUS_DRAFT:
        return True
    return bool((proposal.title or "").strip())


def proposal_status_display(proposal: FYPProposal) -> str:
    if proposal.status == FYPProposal.STATUS_DRAFT and not (proposal.title or "").strip():
        return AWAITING_SUPERVISOR_LABEL
    return proposal.get_status_display()


def proposal_status_badge_key(proposal: FYPProposal) -> str:
    if proposal.status == FYPProposal.STATUS_DRAFT and not (proposal.title or "").strip():
        return "awaiting"
    return (proposal.status or "draft").lower()


def user_sees_all_template_proposals(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if user.is_superuser:
        return True
    if perm.user_is_program_coordinator_for_template(user, template):
        return True
    if perm.user_is_upc_for_template(user, template):
        return True
    if perm.user_is_hou_for_template(user, template):
        return True
    if perm.user_is_hod_for_template(user, template):
        return True
    return False


def _visible_level_values(user: AbstractBaseUser, template: FYPTemplate) -> list[str]:
    if user_sees_all_template_proposals(user, template):
        return list(ProjectCoordinatorLevel.values)
    levels: set[str] = set()
    if perm.user_is_assigned_project_coordinator(user, template):
        levels.update(
            FYPTemplateProjectCoordinator.objects.filter(template=template, user=user).values_list(
                "level", flat=True
            )
        )
    if perm.user_is_assigned_supervisor(user, template):
        levels.update(
            FYPSupervisorAssignment.objects.filter(template=template, supervisor=user).values_list(
                "level", flat=True
            )
        )
    ordered = []
    for value, _label in ProjectCoordinatorLevel.choices:
        if value in levels:
            ordered.append(value)
    return ordered


def _scoped_assignments(user: AbstractBaseUser, template: FYPTemplate) -> list[FYPSupervisorAssignment]:
    qs = (
        FYPSupervisorAssignment.objects.filter(template=template)
        .select_related("supervisor", "supervisor__staff_profile")
        .prefetch_related("proposals", "proposals__students", "proposals__panel_reviews", "proposals__ai_reviews", "proposals__coordinator_reviews")
        .order_by("level", "supervisor_id")
    )
    if user_sees_all_template_proposals(user, template):
        return list(qs)
    if perm.user_is_assigned_supervisor(user, template) and not perm.user_is_assigned_project_coordinator(
        user, template
    ):
        return list(qs.filter(supervisor=user))
    if perm.user_is_assigned_project_coordinator(user, template):
        levels = FYPTemplateProjectCoordinator.objects.filter(template=template, user=user).values_list(
            "level", flat=True
        )
        if perm.user_is_assigned_supervisor(user, template):
            return list(qs.filter(level__in=levels) | qs.filter(supervisor=user))
        return list(qs.filter(level__in=levels))
    return []


def _coordinator_display_name(user) -> str:
    if not user:
        return ""
    profile = getattr(user, "staff_profile", None)
    if profile and profile.name:
        return profile.name
    return user.get_full_name() or user.username


def _workspace_card_note(
    user: AbstractBaseUser,
    *,
    template: FYPTemplate,
    proposal: FYPProposal,
    cycle: FYPUnitCycle,
) -> dict | None:
    from .student_workspace_display import build_student_workspace_entry_context

    _ = cycle
    entry = build_student_workspace_entry_context(user, proposal=proposal, template=template)
    return entry.get("open_workspace")


def build_proposal_card_action(
    user: AbstractBaseUser,
    *,
    proposal: FYPProposal,
    cycle: FYPUnitCycle,
    template: FYPTemplate,
    read_only: bool,
) -> dict:
    assignment = proposal.assignment
    submitted = proposal_is_submitted(proposal)
    detail_url = reverse(
        "final_year_projects:specialization_proposal_detail",
        args=[cycle.pk, template.pk, proposal.pk],
    )

    if read_only:
        return {"label": "View", "url": detail_url, "primary": True}

    if perm.user_may_submit_proposal(user, proposal) and proposal.status == FYPProposal.STATUS_DRAFT:
        if getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False):
            has_content = services.proposal_has_typed_content(proposal)
            return {
                "label": "Continue draft" if has_content else "Fill proposal",
                "url": reverse("final_year_projects:supervisor_proposals", args=[assignment.pk]),
                "primary": True,
            }
        if getattr(settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False):
            return {
                "label": "Fill proposal",
                "url": reverse("final_year_projects:proposal_edit", args=[proposal.pk]),
                "primary": True,
            }

    if perm.user_may_revise_proposal_phase3(user, proposal):
        return {
            "label": "Revise",
            "url": reverse("final_year_projects:proposal_revision", args=[proposal.pk]),
            "primary": True,
        }

    if review_display.prefer_ai_coordinator_on_cycle_pages():
        if submitted:
            return {"label": "Open", "url": detail_url, "primary": True}
        return {"label": "View request", "url": detail_url, "primary": True}

    if submitted:
        return {"label": "Open", "url": detail_url, "primary": True}

    return {"label": "View request", "url": detail_url, "primary": True}


def build_proposals_page_context(
    *,
    user: AbstractBaseUser,
    cycle: FYPUnitCycle,
    template: FYPTemplate,
) -> dict:
    read_only = perm.user_is_hou_for_template(user, template) or perm.user_is_hod_for_template(
        user, template
    )
    if user.is_superuser:
        read_only = False

    coordinators = {
        c.level: c.user
        for c in template.project_coordinators.select_related("user", "user__staff_profile").all()
    }
    assignments = _scoped_assignments(user, template)
    for assignment in assignments:
        services.ensure_proposal_slots_for_assignment(assignment)

    if assignments:
        pref_ids = [a.pk for a in assignments]
        pref_map = {
            a.pk: a
            for a in FYPSupervisorAssignment.objects.filter(pk__in=pref_ids)
            .select_related("supervisor", "supervisor__staff_profile")
            .prefetch_related(
                "proposals",
                "proposals__students",
                "proposals__project_workspace",
            )
        }
        assignments = [pref_map[a.pk] for a in assignments if a.pk in pref_map]

    panel_counts = _panel_counts_for_template(template)
    hou_package = hou_display.build_hou_package_context(user, template)

    show_all_levels = user_sees_all_template_proposals(user, template)
    if show_all_levels:
        levels_to_render = list(ProjectCoordinatorLevel.choices)
    else:
        visible = _visible_level_values(user, template)
        levels_to_render = [
            (value, label)
            for value, label in ProjectCoordinatorLevel.choices
            if value in visible
        ]

    summary = {}
    level_sections: list[dict] = []

    for value, label in levels_to_render:

        level_assignments = [a for a in assignments if a.level == value]
        cards: list[dict] = []

        for assignment in level_assignments:
            if not perm.user_may_view_proposal_summary_for_assignment(user, assignment):
                if not (
                    perm.user_is_hou_for_template(user, template)
                    or perm.user_is_hod_for_template(user, template)
                    or user.is_superuser
                ):
                    continue
            props_by_slot = {
                p.slot: p
                for p in assignment.proposals.all()
                if p.slot < FYP_ARCHIVED_PROPOSAL_SLOT_BASE
            }
            for slot in range(1, assignment.required_proposal_count + 1):
                proposal = props_by_slot.get(slot)
                if proposal is None:
                    continue

                review_fields = review_display.build_proposal_card_review_fields(
                    user,
                    proposal=proposal,
                    read_only=read_only,
                    template=template,
                    panel_counts=panel_counts,
                )
                status_display = review_fields.get("status_display") or proposal_status_display(proposal)
                status_badge = review_fields.get("status_badge") or proposal_status_badge_key(proposal)
                cards.append(
                    {
                        "proposal": proposal,
                        "assignment": assignment,
                        "supervisor": assignment.supervisor,
                        "supervisor_name": _coordinator_display_name(assignment.supervisor)
                        or assignment.supervisor.username,
                        "level_label": label,
                        "submitted": proposal_is_submitted(proposal),
                        "title": (proposal.title or "").strip()
                        or "Untitled — awaiting supervisor submission",
                        "status_display": status_display,
                        "status_badge": status_badge,
                        "ai_review_label": review_fields["ai_review_label"],
                        "coordinator_label": review_fields.get("coordinator_label", ""),
                        "show_review_columns": review_fields.get("show_review_columns", False),
                        "request_ai_url": review_fields.get("request_ai_url", ""),
                        "can_request_ai": review_fields.get("can_request_ai", False),
                        "panel_review_label": review_fields.get("panel_review_label", ""),
                        "show_send_to_panel": review_fields.get("show_send_to_panel", False),
                        "send_to_panel_url": review_fields.get("send_to_panel_url", ""),
                        "show_panel_not_assigned": review_fields.get("show_panel_not_assigned", False),
                        "template_not_open_message": review_fields.get("template_not_open_message", ""),
                        "review_workflow_disabled_message": review_fields.get(
                            "review_workflow_disabled_message", ""
                        ),
                        "action": build_proposal_card_action(
                            user,
                            proposal=proposal,
                            cycle=cycle,
                            template=template,
                            read_only=read_only,
                        ),
                        "can_delete": perm.user_may_delete_empty_proposal_request(user, proposal),
                        "student_workspace": build_student_workspace_entry_context(
                            user, proposal=proposal, template=template
                        ),
                        "workspace": _workspace_card_note(
                            user,
                            template=template,
                            proposal=proposal,
                            cycle=cycle,
                        ),
                        **hou_display.build_proposal_hou_card_fields(
                            user,
                            template=template,
                            proposal=proposal,
                            package_ctx=hou_package,
                            cycle=cycle,
                        ),
                    }
                )

        coordinator = coordinators.get(value)
        level_sections.append(
            {
                "value": value,
                "label": label,
                "coordinator_name": _coordinator_display_name(coordinator) if coordinator else "",
                "proposal_count": len(cards),
                "cards": cards,
                "has_assignments": bool(level_assignments),
                "empty_message": (
                    "No proposal requests assigned for this level yet."
                    if not level_assignments
                    else ""
                ),
            }
        )

    visible_proposals = [card["proposal"] for section in level_sections for card in section["cards"]]
    summary_counts = prop_metrics.build_active_proposal_status_counts(visible_proposals)
    summary = {
        "total_requests": summary_counts["active_proposal_requests"],
        "awaiting_submission": summary_counts["awaiting_supervisor_submission"],
        "in_proposal_review": summary_counts["in_proposal_review"],
        "submitted_for_review": summary_counts["submitted_for_review"],
        "approved_by_lpc": summary_counts["approved_by_lpc"],
        "approved": summary_counts["approved_by_lpc"],
        "submitted": summary_counts["in_proposal_review"],
        "hou_approved": summary_counts["approved_by_hou"],
        "returned_by_hou": summary_counts["returned_by_hou"],
        "awaiting_coordinator_decision": summary_counts["awaiting_lpc_decision"],
        "awaiting_lpc_decision": summary_counts["awaiting_lpc_decision"],
        "revision_requested": summary_counts["revision_requested"],
        "ai_review_ready": summary_counts["ai_review_ready"],
    }

    page_title = f"{specialization_dashboard_title(template)} — Proposals"
    if template.unit_cycle_id:
        assign_requests_url = reverse(
            "final_year_projects:specialization_supervisor_manage",
            args=[template.unit_cycle_id, template.pk],
        )
    else:
        assign_requests_url = reverse("final_year_projects:supervisor_manage", args=[template.pk])
    return {
        "page_title": page_title,
        "summary": summary,
        "level_sections": level_sections,
        "can_assign_requests": perm.user_may_assign_supervisors(user, template) and not read_only,
        "assign_requests_url": assign_requests_url,
        "read_only": read_only,
        "ai_coordinator_path": review_display.ai_coordinator_review_path_enabled(),
        "hou_package": hou_package,
    }
