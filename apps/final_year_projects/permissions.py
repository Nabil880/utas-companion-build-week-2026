from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.models import StaffProfile
from apps.accounts.role_resolution import get_effective_role_key, user_effective_role_in

from .models import (
    FYPAssessmentTaskPlanStatus,
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    FYP_MIN_REQUIRED_PROPOSAL_COUNT,
    FYPCorrectionRequest,
    FYPCorrectionRequestStatus,
    FYPPanelReview,
    FYPInterimPresentationAssignment,
    FYPInterimPresentationAssignmentStatus,
    FYPInterimPresentationPanel,
    FYPInterimPresentationPanelMember,
    FYPInterimPresentationPanelMemberRole,
    FYPInterimPresentationPanelSubmission,
    FYPInterimPresentationSubmissionStatus,
    FYPFinalPresentationAssignment,
    FYPFinalPresentationAssignmentStatus,
    FYPFinalPresentationPanel,
    FYPFinalPresentationPanelMember,
    FYPFinalPresentationPanelMemberRole,
    FYPFinalPresentationPanelSubmission,
    FYPFinalPresentationSubmissionStatus,
    FYPProjectFinalPresentationAssessment,
    FYPProjectInterimPresentationAssessment,
    FYPProjectLogbookEntry,
    FYPProjectLogbookEntryStatus,
    FYPProjectLogbookAssessment,
    FYPProjectLogbookAssessmentStatus,
    FYPProjectFinalAssessmentRecord,
    FYPProjectFinalAssessmentRecordStatus,
    FYPProjectReportReview,
    FYPProjectReportReviewStatus,
    FYPProjectSupervisorAssessment,
    FYPProjectSupervisorAssessmentStatus,
    FYPProjectWorkspace,
    FYPReportReviewCriteriaSet,
    FYPProjectWorkspaceStatus,
    FYPTemplate,
    FYPTemplatePanelMember,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    FYPProposal,
    FYPProposalAIReviewStatus,
    FYPUnitCycle,
    ProjectCoordinatorLevel,
)
from .org import specializations_equivalent, units_equivalent
from .proposal_status import (
    AI_REVIEWABLE_PROPOSAL_STATUSES,
    APPROVED_FOR_HOU_STATUSES,
    COORDINATOR_DECISION_ELIGIBLE_STATUSES,
)


def _profile(user: AbstractBaseUser) -> StaffProfile | None:
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return getattr(user, "staff_profile", None)


def profile_branch_value(profile: StaffProfile | None) -> str:
    if not profile:
        return ""
    return (profile.branch or "").strip()


def branch_values_match(record_branch: str, profile_branch: str) -> bool:
    rb = (record_branch or "").strip()
    pb = (profile_branch or "").strip()
    if not rb or not pb:
        return False
    return rb == pb


def template_branch_matches_profile(template: FYPTemplate, profile: StaffProfile) -> bool:
    return branch_values_match(template.branch, profile_branch_value(profile))


def cycle_branch_matches_profile(cycle: FYPUnitCycle, profile: StaffProfile) -> bool:
    return branch_values_match(cycle.branch, profile_branch_value(profile))


def staff_user_matches_template_branch(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    profile = _profile(user)
    if not profile:
        return False
    return template_branch_matches_profile(template, profile)


def require_staff_user_matches_template_branch(
    user: AbstractBaseUser, template: FYPTemplate
) -> None:
    if not staff_user_matches_template_branch(user, template):
        raise ValueError(
            "Selected staff must belong to the same branch as this FYP specialization."
        )


def template_unit_matches_profile(template: FYPTemplate, profile: StaffProfile) -> bool:
    return units_equivalent(template.unit, profile.unit)


def template_specialization_matches_pc(template: FYPTemplate, profile: StaffProfile) -> bool:
    spec = (profile.specialization or "").strip()
    if spec:
        return specializations_equivalent(template.specialization, spec)
    # Blank specialization: same unit+branch as template (matches PC fallback in audit_scope spirit).
    return template_unit_matches_profile(template, profile)


def user_is_program_coordinator_for_template(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not user_effective_role_in(user, "PROGRAM_COORDINATOR"):
        return False
    profile = _profile(user)
    if not profile:
        return False
    if not template_branch_matches_profile(template, profile):
        return False
    if not template_specialization_matches_pc(template, profile):
        return False
    return True


def user_is_hou_for_template(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not user_effective_role_in(user, "HOU"):
        return False
    profile = _profile(user)
    if not profile:
        return False
    if not template_branch_matches_profile(template, profile):
        return False
    return template_unit_matches_profile(template, profile)


def user_is_hod_for_template(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    """Read-only monitoring: same campus branch as the template."""
    if not user_effective_role_in(user, "HOD"):
        return False
    profile = _profile(user)
    if not profile:
        return False
    return template_branch_matches_profile(template, profile)


def user_is_upc_for_template(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if get_effective_role_key(user) != "UNIT_PROJECT_COORDINATOR":
        return False
    profile = _profile(user)
    if not profile:
        return False
    if not template_branch_matches_profile(template, profile):
        return False
    return template_unit_matches_profile(template, profile)


def user_is_assigned_project_coordinator(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    return FYPTemplateProjectCoordinator.objects.filter(template=template, user=user).exists()


def user_is_panel_member(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    return FYPTemplatePanelMember.objects.filter(template=template, user=user).exists()


def user_is_panel_member_for_level(
    user: AbstractBaseUser, template: FYPTemplate, level: str
) -> bool:
    return FYPTemplatePanelMember.objects.filter(
        template=template, user=user, level=level
    ).exists()


def user_is_assigned_supervisor(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    return FYPSupervisorAssignment.objects.filter(template=template, supervisor=user).exists()


def user_may_view_template(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_hou_for_template(user, template):
        return True
    if user_is_hod_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_assigned_project_coordinator(user, template):
        return True
    if user_is_panel_member(user, template):
        return True
    if user_is_assigned_supervisor(user, template):
        return True
    return template.created_by_id == user.id


def _template_editing_locked(template: FYPTemplate) -> bool:
    return template.status == FYPTemplate.STATUS_LOCKED


def template_hou_package_approved(template: FYPTemplate) -> bool:
    return template.hou_package_state == FYPTemplate.HOU_PACKAGE_APPROVED or bool(template.hou_approved_at)


def _fyp_hou_selection_locked(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    """Non-PC/UPC users cannot change HoU package selection while with HoU or after approval."""
    if user.is_superuser:
        return False
    if user_is_upc_for_template(user, template):
        return False
    if user_is_program_coordinator_for_template(user, template):
        return False
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU:
        return True
    if template_hou_package_approved(template):
        return True
    return False


def user_may_edit_template_metadata(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    """PC / UPC may edit after HoU approval; level coordinators / creator only before approval."""
    if not user.is_authenticated:
        return False
    if user_is_hou_for_template(user, template) or user_is_hod_for_template(user, template):
        return False
    if template.status == FYPTemplate.STATUS_LOCKED:
        return False
    if template_hou_package_approved(template):
        if user.is_superuser:
            return template.status == FYPTemplate.STATUS_OPEN
        if user_is_upc_for_template(user, template):
            return template.status == FYPTemplate.STATUS_OPEN
        if user_is_program_coordinator_for_template(user, template):
            return template.status == FYPTemplate.STATUS_OPEN
        return False
    if user.is_superuser:
        return True
    if user_is_upc_for_template(user, template):
        return True
    if template.status == FYPTemplate.STATUS_DRAFT:
        return user_is_program_coordinator_for_template(user, template)
    if template.status != FYPTemplate.STATUS_OPEN:
        return False
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_assigned_project_coordinator(user, template):
        return True
    if template.created_by_id == user.id and user_is_program_coordinator_for_template(user, template):
        return True
    if template.created_by_id == user.id:
        return True
    return False


def user_may_create_template(user: AbstractBaseUser) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user_effective_role_in(user, "PROGRAM_COORDINATOR") and _profile(user) is not None


def user_may_create_unit_cycle(user: AbstractBaseUser) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return get_effective_role_key(user) == "UNIT_PROJECT_COORDINATOR" and _profile(user) is not None


def _cycle_scope_stub(cycle: FYPUnitCycle):
    return type("CycleScope", (), {"unit": cycle.unit, "branch": cycle.branch})()


def user_may_view_unit_cycle(user: AbstractBaseUser, cycle: FYPUnitCycle) -> bool:
    """Whether the user may open the unit cycle landing page."""
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    children = list(cycle.specialization_records.all())
    if children:
        return any(user_may_view_template(user, child) for child in children)
    profile = _profile(user)
    if not profile:
        return False
    if not cycle_branch_matches_profile(cycle, profile):
        return False
    stub = _cycle_scope_stub(cycle)
    if get_effective_role_key(user) == "UNIT_PROJECT_COORDINATOR" and template_unit_matches_profile(
        stub, profile
    ):
        return True
    if user_effective_role_in(user, "HOU") and template_unit_matches_profile(stub, profile):
        return True
    if user_effective_role_in(user, "HOD"):
        return True
    return False


def cycle_unit_matches_profile(cycle: FYPUnitCycle, profile: StaffProfile) -> bool:
    return units_equivalent(cycle.unit, profile.unit)


def user_is_upc_for_unit_cycle(user: AbstractBaseUser, cycle: FYPUnitCycle) -> bool:
    if get_effective_role_key(user) != "UNIT_PROJECT_COORDINATOR":
        return False
    profile = _profile(user)
    if not profile:
        return False
    return cycle_branch_matches_profile(cycle, profile) and cycle_unit_matches_profile(cycle, profile)


def user_is_hou_for_unit_cycle(user: AbstractBaseUser, cycle: FYPUnitCycle) -> bool:
    if not user_effective_role_in(user, "HOU"):
        return False
    profile = _profile(user)
    if not profile:
        return False
    if not cycle_branch_matches_profile(cycle, profile):
        return False
    return cycle_unit_matches_profile(cycle, profile)


def user_may_edit_unit_cycle_deadlines(user: AbstractBaseUser, cycle: FYPUnitCycle) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if user_is_upc_for_unit_cycle(user, cycle):
        return True
    if user_is_hou_for_unit_cycle(user, cycle):
        return True
    return False


def user_may_delete_unit_cycle(user: AbstractBaseUser, cycle: FYPUnitCycle) -> bool:
    """Safe empty delete — superuser only (C2.4)."""
    if not user.is_authenticated:
        return False
    if cycle.status == FYPUnitCycle.STATUS_ARCHIVED:
        return False
    return bool(user.is_superuser)


def user_may_archive_unit_cycle(user: AbstractBaseUser, cycle: FYPUnitCycle) -> bool:
    if not user_may_create_unit_cycle(user):
        return False
    if cycle.status == FYPUnitCycle.STATUS_ARCHIVED:
        return False
    return user_may_view_unit_cycle(user, cycle)


def superuser_cycle_purge_enabled() -> bool:
    return bool(getattr(settings, "FYP_ENABLE_SUPERUSER_CYCLE_PURGE", False))


def user_may_purge_unit_cycle(user: AbstractBaseUser, cycle: FYPUnitCycle) -> bool:
    if not user.is_authenticated or not user.is_superuser:
        return False
    if not superuser_cycle_purge_enabled():
        return False
    return True


def user_may_assign_supervisors(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not user.is_authenticated:
        return False
    return any(
        user_may_assign_supervisor_at_level(user, template, level)
        for level in ProjectCoordinatorLevel.values
    )


def _template_allows_supervisor_proposals(template: FYPTemplate) -> bool:
    return template.status in (FYPTemplate.STATUS_DRAFT, FYPTemplate.STATUS_OPEN)


def user_may_bypass_fyp_proposal_deadline(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user_is_upc_for_template(user, template)


def user_may_view_proposal(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    template = proposal.assignment.template
    if not user_may_view_template(user, template):
        return False
    if user_is_hou_for_template(user, template) or user_is_hod_for_template(user, template):
        return True
    return user_may_view_proposal_summary_for_assignment(user, proposal.assignment)


def user_may_delete_empty_proposal_request(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not user.is_authenticated:
        return False
    template = proposal.assignment.template
    if not user_may_assign_supervisors(user, template) and not user.is_superuser:
        return False
    from . import services

    assignment = proposal.assignment
    if proposal.slot != assignment.required_proposal_count:
        return False
    if assignment.required_proposal_count <= FYP_MIN_REQUIRED_PROPOSAL_COUNT:
        return False
    return services.proposal_can_be_hard_deleted(proposal)


def user_may_view_proposal_summary_for_assignment(
    user: AbstractBaseUser, assignment: FYPSupervisorAssignment
) -> bool:
    """PC/UPC/level coordinator/creator/supervisor may see short status + titles on the template detail."""
    template = assignment.template
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser or assignment.supervisor_id == user.id:
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if template.created_by_id == user.id:
        return True
    return FYPTemplateProjectCoordinator.objects.filter(
        template=template, user=user, level=assignment.level
    ).exists()


def user_may_access_supervisor_proposal_form(user: AbstractBaseUser, assignment: FYPSupervisorAssignment) -> bool:
    if not user.is_authenticated:
        return False
    if assignment.supervisor_id != user.id:
        return False
    template = assignment.template
    if not user_may_view_template(user, template):
        return False
    from .tasks import proposal_needs_supervisor_action_for_assignment

    if not proposal_needs_supervisor_action_for_assignment(assignment):
        return False
    if template.status == FYPTemplate.STATUS_LOCKED:
        return True
    if _template_allows_supervisor_proposals(template):
        return True
    from .proposal_review_display import ai_coordinator_review_path_enabled

    return ai_coordinator_review_path_enabled()


def user_may_access_supervisor_proposal_pair_form(user: AbstractBaseUser, assignment: FYPSupervisorAssignment) -> bool:
    return user_may_access_supervisor_proposal_form(user, assignment)


def user_may_update_supervisor_required_proposal_count(
    user: AbstractBaseUser, assignment: FYPSupervisorAssignment
) -> bool:
    if not user.is_authenticated:
        return False
    return user_may_assign_supervisor_at_level(user, assignment.template, assignment.level)


def user_may_submit_proposal(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    a = proposal.assignment
    if a.supervisor_id != user.id:
        return False
    template = a.template
    if _template_editing_locked(template):
        return False
    if template.status != FYPTemplate.STATUS_OPEN:
        return False
    return proposal.status in (
        FYPProposal.STATUS_DRAFT,
        FYPProposal.STATUS_REJECTED,
        FYPProposal.STATUS_APPROVED_MODIFIED,
    )


def user_may_review_proposal_as_panel(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    template = proposal.assignment.template
    if not user_is_panel_member_for_level(user, template, proposal.assignment.level):
        return False
    if _template_editing_locked(template):
        return False
    if template.status != FYPTemplate.STATUS_OPEN:
        return False
    if proposal.status not in (
        FYPProposal.STATUS_SUBMITTED,
        FYPProposal.STATUS_PENDING_PANEL,
    ):
        return False
    if FYPPanelReview.objects.filter(proposal=proposal, panelist=user, review_round=1).exists():
        return False
    return True


def user_may_flag_proposal_for_hou(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    template = proposal.assignment.template
    if template.status != FYPTemplate.STATUS_OPEN:
        return False
    if not user_may_edit_template_metadata(user, template) and not user.is_superuser:
        return False
    if proposal.status not in (
        FYPProposal.STATUS_APPROVED,
        FYPProposal.STATUS_APPROVED_MODIFIED,
    ):
        return False
    return True


def user_may_assign_supervisor_at_level(
    user: AbstractBaseUser, template: FYPTemplate, level: str
) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    return FYPTemplateProjectCoordinator.objects.filter(
        template=template, user=user, level=level
    ).exists()


def user_may_decide_hou_on_proposal(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not user_is_hou_for_template(user, proposal.assignment.template):
        return False
    if not proposal.flagged_for_hou:
        return False
    if proposal.status != FYPProposal.STATUS_HOU_QUEUED:
        return False
    return True


def user_may_export_docx(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not getattr(settings, "FYP_ENABLE_DOCX_EXPORT", False) and not getattr(
        settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False
    ):
        return False
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if template.created_by_id == user.id:
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_assigned_project_coordinator(user, template) and user_may_view_template(user, template):
        return True
    if user_is_hou_for_template(user, template):
        return template.hou_package_state in (
            FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
            FYPTemplate.HOU_PACKAGE_APPROVED,
        )
    return False


def user_may_lock_template(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if user.is_superuser:
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    return False


def user_may_open_template(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if template.status != FYPTemplate.STATUS_DRAFT:
        return False
    return user_is_program_coordinator_for_template(user, template) or user.is_superuser


def user_may_send_proposal_to_panel_phase3(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False):
        return False
    if not getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False):
        return False
    template = proposal.assignment.template
    if template.status != FYPTemplate.STATUS_OPEN:
        return False
    if proposal.status not in (
        FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        FYPProposal.STATUS_REVISION_SUBMITTED,
    ):
        return False
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if template.created_by_id == user.id:
        return True
    return FYPTemplateProjectCoordinator.objects.filter(
        template=template, user=user, level=proposal.assignment.level
    ).exists()


def user_may_review_proposal_as_panel_phase3(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False):
        return False
    if not getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False):
        return False
    template = proposal.assignment.template
    if not user_is_panel_member_for_level(user, template, proposal.assignment.level):
        return False
    if template.status != FYPTemplate.STATUS_OPEN:
        return False
    if proposal.status != FYPProposal.STATUS_PANEL_REVIEW_PENDING:
        return False
    rr = proposal.panel_review_round
    if FYPPanelReview.objects.filter(proposal=proposal, panelist=user, review_round=rr).exists():
        return False
    return True


def user_may_revise_proposal_phase3(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False):
        return False
    panel = getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
    ai_coord = getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False) and getattr(
        settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False
    )
    if not panel and not ai_coord:
        return False
    if proposal.assignment.supervisor_id != user.id:
        return False
    template = proposal.assignment.template
    if not user_may_view_template(user, template):
        return False
    if template.status == FYPTemplate.STATUS_LOCKED:
        return False
    return proposal.status == FYPProposal.STATUS_REVISION_REQUESTED


def _fyp_proposal_review_path_enabled() -> bool:
    if not getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False):
        return False
    return (
        getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
        or getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False)
        or getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False)
    )


def user_is_level_coordinator_for_proposal(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    template = proposal.assignment.template
    return FYPTemplateProjectCoordinator.objects.filter(
        template=template,
        user=user,
        level=proposal.assignment.level,
    ).exists()


def _proposal_pre_hou_package(proposal: FYPProposal) -> bool:
    template = proposal.assignment.template
    return template.hou_package_state not in (
        FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
        FYPTemplate.HOU_PACKAGE_APPROVED,
    ) and not bool(template.hou_approved_at)


def user_may_request_ai_proposal_review(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    from .ai_review_services import resolve_proposal_ai_review_request_policy

    return resolve_proposal_ai_review_request_policy(user, proposal).allowed


def user_may_view_ai_proposal_review(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False):
        return False
    if not user.is_authenticated:
        return False
    template = proposal.assignment.template
    latest = proposal.ai_reviews.order_by("-created_at").first()
    if latest is None or latest.status != FYPProposalAIReviewStatus.COMPLETED:
        return False
    if user_is_hou_for_template(user, template):
        if _proposal_pre_hou_package(proposal):
            return False
        if (
            proposal.selected_for_hou
            and template.hou_package_state
            in (
                FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
                FYPTemplate.HOU_PACKAGE_RETURNED,
                FYPTemplate.HOU_PACKAGE_APPROVED,
            )
            and user_may_view_template(user, template)
        ):
            return True
    if proposal.assignment.supervisor_id == user.id:
        return user_may_view_template(user, template)
    if user.is_superuser:
        return True
    if user_is_hod_for_template(user, template):
        return True
    if user_may_monitor_proposal_review(user, proposal):
        return True
    if user_is_level_coordinator_for_proposal(user, proposal):
        return True
    return False


def user_may_decide_proposal_as_coordinator(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False):
        return False
    if not user.is_authenticated:
        return False
    template = proposal.assignment.template
    if not user_may_view_template(user, template):
        return False
    if template.status == FYPTemplate.STATUS_LOCKED:
        return False
    if proposal.status not in COORDINATOR_DECISION_ELIGIBLE_STATUSES:
        return False
    if proposal.assignment.supervisor_id == user.id:
        return False
    if user.is_superuser:
        return True
    return user_is_level_coordinator_for_proposal(user, proposal)


def user_may_correct_coordinator_proposal_decision(
    user: AbstractBaseUser, proposal: FYPProposal
) -> bool:
    """Audited escalation path for PC/UPC; assigned Level PC may correct own-level decisions."""
    if not getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False):
        return False
    from .proposal_review_display import ai_coordinator_review_path_enabled

    if not ai_coordinator_review_path_enabled():
        return False
    if not user.is_authenticated:
        return False
    template = proposal.assignment.template
    if not user_may_view_template(user, template):
        return False
    if proposal.assignment.supervisor_id == user.id:
        return False
    if user.is_superuser:
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    return user_is_level_coordinator_for_proposal(user, proposal)


def user_may_monitor_proposal_review(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not _fyp_proposal_review_path_enabled():
        return False
    if not user.is_authenticated:
        return False
    template = proposal.assignment.template
    if not user_may_view_template(user, template):
        return False
    if user_is_hou_for_template(user, template) and _proposal_pre_hou_package(proposal):
        return False
    if user.is_superuser:
        return True
    if user_is_hod_for_template(user, template):
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_level_coordinator_for_proposal(user, proposal):
        return True
    return False


def _proposal_has_project_workspace(proposal: FYPProposal) -> bool:
    return FYPProjectWorkspace.objects.filter(proposal_id=proposal.pk).exists()


def proposal_post_approval_student_correction_required(proposal: FYPProposal) -> bool:
    from . import hou_package_services as hou_pkg

    if not hou_pkg.proposal_hou_approved(proposal):
        return False
    if not proposal.selected_for_hou:
        return False
    if proposal.status not in APPROVED_FOR_HOU_STATUSES:
        return False
    return _proposal_has_project_workspace(proposal)


def _proposal_eligible_for_student_assignment(proposal: FYPProposal) -> bool:
    from . import hou_package_services as hou_pkg
    from .models import FYP_ARCHIVED_PROPOSAL_SLOT_BASE as _archived_slot_base

    if proposal.slot >= _archived_slot_base:
        return False
    if not proposal.selected_for_hou:
        return False
    if proposal.status not in APPROVED_FOR_HOU_STATUSES:
        return False
    return hou_pkg.proposal_hou_approved(proposal)


def _user_is_level_project_coordinator_for_proposal(
    user: AbstractBaseUser, proposal: FYPProposal
) -> bool:
    template = proposal.assignment.template
    return FYPTemplateProjectCoordinator.objects.filter(
        template=template,
        user=user,
        level=proposal.assignment.level,
    ).exists()


def user_may_view_student_assignments_phase4(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False):
        return False
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        return False
    if not user.is_authenticated:
        return False
    template = proposal.assignment.template
    if not user_may_view_template(user, template):
        return False
    if user_is_hou_for_template(user, template) or user_is_hod_for_template(user, template):
        return False
    if not _proposal_eligible_for_student_assignment(proposal):
        return False
    if user.is_superuser:
        return True
    if proposal.assignment.supervisor_id == user.id:
        return True
    if _user_is_level_project_coordinator_for_proposal(user, proposal):
        return True
    return False


def user_may_manage_students_on_proposal_phase4(
    user: AbstractBaseUser, proposal: FYPProposal
) -> bool:
    """
    Direct student add/remove after HoU approval while no workspace exists:
    proposal supervisor, assigned Level Project Coordinator, superuser.
    PC/UPC are not the default student-assignment actors.
    """
    if not getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False):
        return False
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        return False
    if not user.is_authenticated:
        return False
    if not _proposal_eligible_for_student_assignment(proposal):
        return False
    if _proposal_has_project_workspace(proposal):
        return False
    template = proposal.assignment.template
    if not user_may_view_template(user, template):
        return False
    if user_is_hou_for_template(user, template) or user_is_hod_for_template(user, template):
        return False
    if user.is_superuser:
        return True
    if _user_is_level_project_coordinator_for_proposal(user, proposal):
        return True
    if proposal.assignment.supervisor_id == user.id:
        return True
    return False


def user_may_finalize_student_group_workspace(
    user: AbstractBaseUser, proposal: FYPProposal
) -> bool:
    """Explicit student-group finalize → workspace create (H2)."""
    if not getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False):
        return False
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        return False
    if not user.is_authenticated:
        return False
    if not _proposal_eligible_for_student_assignment(proposal):
        return False
    if _proposal_has_project_workspace(proposal):
        return False
    if not proposal.students.exists():
        return False
    template = proposal.assignment.template
    if not user_may_view_template(user, template):
        return False
    if user_is_hou_for_template(user, template) or user_is_hod_for_template(user, template):
        return False
    if user.is_superuser:
        return True
    if _user_is_level_project_coordinator_for_proposal(user, proposal):
        return True
    if proposal.assignment.supervisor_id == user.id:
        return True
    return False


def user_may_open_proposal_workspace_primary(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    """Primary Open workspace actors after student assignment (H1)."""
    if not user.is_authenticated:
        return False
    template = proposal.assignment.template
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    if proposal.assignment.supervisor_id == user.id:
        return True
    if _user_is_level_project_coordinator_for_proposal(user, proposal):
        return True
    return False


def user_may_create_student_correction_request(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    if not proposal_post_approval_student_correction_required(proposal):
        return False
    if not user.is_authenticated:
        return False
    template = proposal.assignment.template
    if not user_may_view_template(user, template):
        return False
    if user_is_hou_for_template(user, template) or user_is_hod_for_template(user, template):
        return False
    if user.is_superuser:
        return True
    if proposal.assignment.supervisor_id == user.id:
        return True
    if _user_is_level_project_coordinator_for_proposal(user, proposal):
        return True
    return False


def user_may_review_fyp_correction_at_level(
    user: AbstractBaseUser, request_obj: FYPCorrectionRequest
) -> bool:
    if request_obj.status != FYPCorrectionRequestStatus.REQUESTED:
        return False
    if not user_may_view_template(user, request_obj.template):
        return False
    return FYPTemplateProjectCoordinator.objects.filter(
        template=request_obj.template,
        user=user,
        level=request_obj.level,
    ).exists()


def user_may_apply_fyp_correction(user: AbstractBaseUser, request_obj: FYPCorrectionRequest) -> bool:
    if user.is_superuser:
        return True
    template = request_obj.template
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    return False


def user_may_view_fyp_correction_pc_upc_queue(user: AbstractBaseUser) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if user_effective_role_in(user, "PROGRAM_COORDINATOR"):
        return True
    return get_effective_role_key(user) == "UNIT_PROJECT_COORDINATOR"


def user_may_view_fyp_correction_level_queue(user: AbstractBaseUser) -> bool:
    if not user.is_authenticated:
        return False
    return FYPTemplateProjectCoordinator.objects.filter(user=user).exists()


def _template_allows_hou_package_submit_when_locked(template: FYPTemplate) -> bool:
    """Cycle-first and AI/LPC paths compile HoU packages while the template is locked."""
    if template.unit_cycle_id:
        return True
    from .proposal_review_display import ai_coordinator_review_path_enabled

    return ai_coordinator_review_path_enabled()


def user_may_view_hou_package_status(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    """Read-only HoU package status for scoped coordinators, HoU, and monitors."""
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        return False
    if not user.is_authenticated:
        return False
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    if user_is_hou_for_template(user, template):
        return True
    if user_is_hod_for_template(user, template):
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_assigned_project_coordinator(user, template):
        return True
    return False


def user_may_route_hou_returned_proposal(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    """Program Coordinator or Unit Project Coordinator routes a HoU-returned proposal."""
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        return False
    if not user.is_authenticated:
        return False
    template = FYPTemplate.objects.filter(pk=proposal.assignment.template_id).first()
    if template is None:
        return False
    if not user_may_view_template(user, template):
        return False
    if user_is_assigned_project_coordinator(user, template):
        return False
    if proposal.assignment.supervisor_id == user.id:
        return False
    if user_is_hou_for_template(user, template):
        return False
    if user.is_superuser:
        return True
    if user_is_upc_for_template(user, template):
        return True
    return user_is_program_coordinator_for_template(user, template)


def user_may_toggle_select_for_hou_phase4(
    user: AbstractBaseUser,
    proposal: FYPProposal,
    *,
    selecting: bool | None = None,
) -> bool:
    """Program Coordinator and Unit Project Coordinator compile the HoU package."""
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        return False
    if not getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False):
        return False
    if not _fyp_proposal_review_path_enabled():
        return False
    if not user.is_authenticated:
        return False
    template = FYPTemplate.objects.filter(pk=proposal.assignment.template_id).first()
    if template is None:
        return False
    if not user_may_view_template(user, template):
        return False
    if proposal.status not in APPROVED_FOR_HOU_STATUSES:
        return False
    if proposal.assignment.supervisor_id == user.id:
        return False
    from .hou_package_display import hou_package_editable, proposal_eligible_for_hou_package_inclusion
    from .hou_return_routing_services import proposal_hou_return_blocks_inclusion

    if not hou_package_editable(template):
        return False
    if not proposal_eligible_for_hou_package_inclusion(proposal):
        return False
    if selecting is not False and proposal_hou_return_blocks_inclusion(proposal):
        return False
    if user.is_superuser:
        return True
    if user_is_upc_for_template(user, template):
        return True
    return user_is_program_coordinator_for_template(user, template)


def user_may_submit_hou_package_phase4(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    """
    Final HoU submission is by Program Coordinator or Unit Project Coordinator only.
    Level Project Coordinators approve individual proposals but do not submit the package.
    """
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        return False
    if not user.is_authenticated:
        return False
    if not user_may_view_template(user, template):
        return False
    if template.status != FYPTemplate.STATUS_OPEN:
        if not _template_allows_hou_package_submit_when_locked(template):
            return False
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU:
        return False
    if template.hou_package_state == FYPTemplate.HOU_PACKAGE_APPROVED:
        return False
    if template.hou_approved_at:
        return False
    if user.is_superuser:
        return True
    if user_is_upc_for_template(user, template):
        return True
    return user_is_program_coordinator_for_template(user, template)


def user_may_review_hou_package_phase4(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        return False
    if not user.is_authenticated:
        return False
    if template.hou_package_state != FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU:
        return False
    return user_is_hou_for_template(user, template)


def user_may_browse_previous_completed_fyp_projects(user: AbstractBaseUser) -> bool:
    """UPC/PC and leadership roles; supervisors and students denied."""
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if user_effective_role_in(user, "VC"):
        return True
    if user_effective_role_in(user, "AVC"):
        return True
    if user_effective_role_in(user, "HOD"):
        return True
    if user_effective_role_in(user, "HOU"):
        return True
    if user_effective_role_in(user, "PROGRAM_COORDINATOR"):
        return True
    if get_effective_role_key(user) == "UNIT_PROJECT_COORDINATOR":
        return True
    if FYPTemplateProjectCoordinator.objects.filter(user=user).exists():
        return True
    return False


def user_may_browse_previous_completed_fyp_projects_read_only(user: AbstractBaseUser) -> bool:
    if not user.is_authenticated or user.is_superuser:
        return False
    return user_effective_role_in(user, "VC") or user_effective_role_in(
        user, "AVC"
    ) or user_effective_role_in(user, "HOD") or user_effective_role_in(user, "HOU")


def previous_completed_project_entry_visible(
    user: AbstractBaseUser,
    *,
    unit: str,
    branch: str,
    specialization: str,
    level: str,
) -> bool:
    if user.is_superuser or user_effective_role_in(user, "VC"):
        return True
    profile = _profile(user)
    if not profile:
        return False
    if not branch_values_match(branch, profile_branch_value(profile)):
        return False
    if user_effective_role_in(user, "HOD") or user_effective_role_in(user, "AVC"):
        return True
    if user_effective_role_in(user, "HOU") or get_effective_role_key(user) == "UNIT_PROJECT_COORDINATOR":
        return units_equivalent(unit, profile.unit)
    if user_effective_role_in(user, "PROGRAM_COORDINATOR"):
        if not units_equivalent(unit, profile.unit):
            return False
        spec = (profile.specialization or "").strip()
        if spec:
            return specializations_equivalent(specialization, spec)
        return True
    if FYPTemplateProjectCoordinator.objects.filter(user=user, level=level).exists():
        for row in FYPTemplateProjectCoordinator.objects.filter(
            user=user, level=level, template__branch=branch
        ).select_related("template"):
            tpl = row.template
            if units_equivalent(tpl.unit, unit) and specializations_equivalent(
                tpl.specialization, specialization
            ):
                return True
        return False
    return False


def user_may_view_project_workspace(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    template = workspace.template
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    if user_is_hou_for_template(user, template) or user_is_hod_for_template(user, template):
        return True
    if user_effective_role_in(user, "AVC") or user_effective_role_in(user, "VC"):
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_assigned_project_coordinator(user, template):
        if FYPTemplateProjectCoordinator.objects.filter(
            template=template, user=user, level=workspace.level
        ).exists():
            return True
    if workspace.supervisor_id == user.id:
        return True
    return False


def user_may_manage_project_workspace(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if not user_may_view_project_workspace(user, workspace):
        return False
    if user.is_superuser:
        return True
    if user_is_program_coordinator_for_template(user, workspace.template):
        return True
    if user_is_upc_for_template(user, workspace.template):
        return True
    return False


def user_may_view_assessment_plan(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    if user_is_hou_for_template(user, template) or user_is_hod_for_template(user, template):
        return True
    if user_effective_role_in(user, "AVC") or user_effective_role_in(user, "VC"):
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_assigned_project_coordinator(user, template):
        return True
    if user_is_assigned_supervisor(user, template):
        return True
    return False


def user_may_edit_assessment_plan(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    return user_is_upc_for_template(user, template)


def user_may_edit_assessment_plan_content(
    user: AbstractBaseUser, template: FYPTemplate, plan=None
) -> bool:
    from .assessment_plan_services import assessment_plan_is_upc_editable

    if not user_may_edit_assessment_plan(user, template):
        return False
    if plan is None:
        return True
    return assessment_plan_is_upc_editable(plan)


def user_may_submit_assessment_plan(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    return user_may_edit_assessment_plan(user, template)


def user_may_confirm_assessment_plan(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    return user_may_edit_assessment_plan(user, template)


def user_may_review_assessment_plan_as_hou(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        return False
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    return user_is_hou_for_template(user, template)


def user_may_create_logbook_entry(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if not user_may_view_project_workspace(user, workspace):
        return False
    if user.is_superuser:
        return True
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    return workspace.supervisor_id == user.id


def user_may_view_logbook_entry(user: AbstractBaseUser, entry: FYPProjectLogbookEntry) -> bool:
    return user_may_view_project_workspace(user, entry.workspace)


def user_may_edit_logbook_entry(user: AbstractBaseUser, entry: FYPProjectLogbookEntry) -> bool:
    if entry.status != FYPProjectLogbookEntryStatus.DRAFT:
        return False
    if not user_may_view_logbook_entry(user, entry):
        return False
    if user.is_superuser:
        return True
    return entry.workspace.supervisor_id == user.id


def user_may_finalize_logbook_entry(user: AbstractBaseUser, entry: FYPProjectLogbookEntry) -> bool:
    return user_may_edit_logbook_entry(user, entry)


def user_may_delete_logbook_entry(user: AbstractBaseUser, entry: FYPProjectLogbookEntry) -> bool:
    if entry.status != FYPProjectLogbookEntryStatus.DRAFT:
        return False
    return user_may_edit_logbook_entry(user, entry)


def user_may_export_project_group_logbook_entry_docx(
    user: AbstractBaseUser, entry: FYPProjectLogbookEntry
) -> bool:
    if not user.is_authenticated:
        return False
    if user_effective_role_in(user, "STUDENT"):
        return False
    if user.is_superuser:
        return True
    workspace = entry.workspace
    if not user_may_view_logbook_entry(user, entry):
        return False
    template = workspace.template
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_hou_for_template(user, template):
        return True
    if user_is_hod_for_template(user, template):
        return True
    if user_effective_role_in(user, "AVC") or user_effective_role_in(user, "VC"):
        return True
    if user_is_assigned_project_coordinator(user, template):
        if FYPTemplateProjectCoordinator.objects.filter(
            template=template,
            user=user,
            level=workspace.level,
        ).exists():
            return True
    if workspace.supervisor_id == user.id:
        return True
    return False


def user_may_edit_logbook_entry_attendance(
    user: AbstractBaseUser, entry: FYPProjectLogbookEntry
) -> bool:
    if entry.status != FYPProjectLogbookEntryStatus.DRAFT:
        return False
    return user_may_edit_logbook_entry(user, entry)


def user_may_export_working_copy_fyp_docx(
    user: AbstractBaseUser, workspace: FYPProjectWorkspace
) -> bool:
    if not user.is_authenticated:
        return False
    if user_effective_role_in(user, "STUDENT"):
        return False
    if user.is_superuser:
        return True
    if not user_may_view_project_workspace(user, workspace):
        return False
    template = workspace.template
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_hou_for_template(user, template):
        return True
    if user_is_assigned_project_coordinator(user, template):
        if FYPTemplateProjectCoordinator.objects.filter(
            template=template,
            user=user,
            level=workspace.level,
        ).exists():
            return True
    return False


def user_may_export_bulk_workspace_fyp_docx(
    user: AbstractBaseUser, workspace: FYPProjectWorkspace
) -> bool:
    return user_may_export_working_copy_fyp_docx(user, workspace)


def _supervisor_assessment_workspace(user, assessment_or_workspace):
    if isinstance(assessment_or_workspace, FYPProjectSupervisorAssessment):
        return assessment_or_workspace.workspace
    return assessment_or_workspace


def user_may_view_supervisor_assessment(user: AbstractBaseUser, assessment_or_workspace) -> bool:
    workspace = _supervisor_assessment_workspace(user, assessment_or_workspace)
    return user_may_view_project_workspace(user, workspace)


def user_may_export_supervisor_mark_list_docx(
    user: AbstractBaseUser, workspace: FYPProjectWorkspace
) -> bool:
    if not user.is_authenticated:
        return False
    if user_effective_role_in(user, "STUDENT"):
        return False
    if not user_may_view_project_workspace(user, workspace):
        return False
    if user.is_superuser:
        return True
    template = workspace.template
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_hou_for_template(user, template):
        return True
    if user_is_hod_for_template(user, template):
        return True
    if user_effective_role_in(user, "AVC") or user_effective_role_in(user, "VC"):
        return True
    if user_is_assigned_project_coordinator(user, template):
        if FYPTemplateProjectCoordinator.objects.filter(
            template=template,
            user=user,
            level=workspace.level,
        ).exists():
            return True
    if workspace.supervisor_id == user.id:
        return True
    return False


def _finalized_interim_assignment_for_workspace(workspace: FYPProjectWorkspace):
    assessment = getattr(workspace, "interim_presentation_assessment", None)
    if assessment is not None and assessment.source_assignment_id:
        return assessment.source_assignment
    return (
        workspace.interim_presentation_assignments.filter(
            status=FYPInterimPresentationAssignmentStatus.FINALIZED
        )
        .order_by("-finalized_at", "-pk")
        .first()
    )


def user_may_export_interim_presentation_marks_docx(
    user: AbstractBaseUser, workspace: FYPProjectWorkspace
) -> bool:
    if not user.is_authenticated:
        return False
    if user_effective_role_in(user, "STUDENT"):
        return False
    if user.is_superuser:
        return True
    assignment = _finalized_interim_assignment_for_workspace(workspace)
    if assignment is not None and user_may_view_interim_assignment(user, assignment):
        if assignment.panel.members.filter(user=user).exists():
            return True
    if not user_may_view_project_workspace(user, workspace):
        return False
    template = workspace.template
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_hou_for_template(user, template):
        return True
    if user_is_hod_for_template(user, template):
        return True
    if user_effective_role_in(user, "AVC") or user_effective_role_in(user, "VC"):
        return True
    if user_is_assigned_project_coordinator(user, template):
        if FYPTemplateProjectCoordinator.objects.filter(
            template=template,
            user=user,
            level=workspace.level,
        ).exists():
            return True
    if workspace.supervisor_id == user.id:
        return True
    return False


def _finalized_final_presentation_assignment_for_workspace(workspace: FYPProjectWorkspace):
    assessment = getattr(workspace, "final_presentation_assessment", None)
    if assessment is not None and assessment.source_assignment_id:
        return assessment.source_assignment
    return (
        workspace.final_presentation_assignments.filter(
            status=FYPFinalPresentationAssignmentStatus.FINALIZED
        )
        .order_by("-finalized_at", "-pk")
        .first()
    )


def user_may_export_final_presentation_poster_marks_docx(
    user: AbstractBaseUser, workspace: FYPProjectWorkspace
) -> bool:
    if not user.is_authenticated:
        return False
    if user_effective_role_in(user, "STUDENT"):
        return False
    if user.is_superuser:
        return True
    assignment = _finalized_final_presentation_assignment_for_workspace(workspace)
    if assignment is not None and user_may_view_final_presentation_assignment(user, assignment):
        if assignment.panel.members.filter(user=user).exists():
            return True
    if not user_may_view_project_workspace(user, workspace):
        return False
    template = workspace.template
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_hou_for_template(user, template):
        return True
    if user_is_hod_for_template(user, template):
        return True
    if user_effective_role_in(user, "AVC") or user_effective_role_in(user, "VC"):
        return True
    if user_is_assigned_project_coordinator(user, template):
        if FYPTemplateProjectCoordinator.objects.filter(
            template=template,
            user=user,
            level=workspace.level,
        ).exists():
            return True
    if workspace.supervisor_id == user.id:
        return True
    return False


def user_may_export_report_review_committee_marks_docx(
    user: AbstractBaseUser, workspace: FYPProjectWorkspace
) -> bool:
    if not user.is_authenticated:
        return False
    if user_effective_role_in(user, "STUDENT"):
        return False
    if user.is_superuser:
        return True
    report_review = getattr(workspace, "report_review", None)
    template = workspace.template
    if report_review is not None:
        if report_review.reviewer_1_id == user.id and user_may_view_report_review(
            user, workspace
        ):
            return True
        if report_review.reviewer_2_id == user.id and user_may_view_report_review(
            user, workspace
        ):
            return True
    if not user_may_view_project_workspace(user, workspace):
        return False
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_hou_for_template(user, template):
        return True
    if user_is_hod_for_template(user, template):
        return True
    if user_effective_role_in(user, "AVC") or user_effective_role_in(user, "VC"):
        return True
    if user_is_assigned_project_coordinator(user, template):
        if FYPTemplateProjectCoordinator.objects.filter(
            template=template,
            user=user,
            level=workspace.level,
        ).exists():
            return True
    if workspace.supervisor_id == user.id:
        return True
    return False


def _supervisor_assessment_entry_allowed(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if user.is_superuser:
        return True
    from .supervisor_assessment_services import supervisor_assessment_excluded_from_approved_plan

    return not supervisor_assessment_excluded_from_approved_plan(workspace)


def user_may_edit_supervisor_assessment(
    user: AbstractBaseUser, assessment: FYPProjectSupervisorAssessment
) -> bool:
    if assessment.status != FYPProjectSupervisorAssessmentStatus.DRAFT:
        return False
    if not user_may_view_supervisor_assessment(user, assessment):
        return False
    workspace = assessment.workspace
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    if not _supervisor_assessment_entry_allowed(user, workspace):
        return False
    if user.is_superuser:
        return True
    return workspace.supervisor_id == user.id


def user_may_finalize_supervisor_assessment(
    user: AbstractBaseUser, assessment: FYPProjectSupervisorAssessment
) -> bool:
    return user_may_edit_supervisor_assessment(user, assessment)


def _interim_presentation_workspace(user, assessment_or_workspace):
    if isinstance(assessment_or_workspace, FYPProjectInterimPresentationAssessment):
        return assessment_or_workspace.workspace
    return assessment_or_workspace


def user_is_level_coordinator_for_template_level(
    user: AbstractBaseUser, template: FYPTemplate, level: str
) -> bool:
    return FYPTemplateProjectCoordinator.objects.filter(
        template=template,
        user=user,
        level=level,
    ).exists()


def user_may_view_interim_presentation_assessment(
    user: AbstractBaseUser, assessment_or_workspace
) -> bool:
    workspace = _interim_presentation_workspace(user, assessment_or_workspace)
    return user_may_view_project_workspace(user, workspace)


def _interim_setup_allowed(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if user.is_superuser:
        return True
    from .interim_presentation_services import interim_presentation_excluded_from_approved_plan

    return not interim_presentation_excluded_from_approved_plan(workspace)


def user_may_manage_interim_panels(
    user: AbstractBaseUser, template: FYPTemplate, level: str
) -> bool:
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    return user_is_level_coordinator_for_template_level(user, template, level)


def user_may_create_interim_panel(
    user: AbstractBaseUser, template: FYPTemplate, level: str
) -> bool:
    return user_may_manage_interim_panels(user, template, level)


def user_may_view_interim_assignment(
    user: AbstractBaseUser, assignment: FYPInterimPresentationAssignment
) -> bool:
    workspace = assignment.workspace
    if user_may_view_project_workspace(user, workspace):
        return True
    if assignment.panel.members.filter(user=user).exists():
        return True
    return False


def user_may_assign_interim_panel(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    if not user_may_view_project_workspace(user, workspace):
        return False
    if not _interim_setup_allowed(user, workspace):
        return False
    return user_may_manage_interim_panels(user, workspace.template, workspace.level)


def user_may_issue_interim_marking_tasks(
    user: AbstractBaseUser, assignment: FYPInterimPresentationAssignment
) -> bool:
    if assignment.status == FYPInterimPresentationAssignmentStatus.FINALIZED:
        return False
    workspace = assignment.workspace
    if not _interim_setup_allowed(user, workspace):
        return False
    return user_may_manage_interim_panels(user, workspace.template, workspace.level)


def user_may_update_interim_assignment_schedule(
    user: AbstractBaseUser, assignment: FYPInterimPresentationAssignment
) -> bool:
    if assignment.status == FYPInterimPresentationAssignmentStatus.FINALIZED:
        return False
    workspace = assignment.workspace
    if not _interim_setup_allowed(user, workspace):
        return False
    return user_may_manage_interim_panels(user, workspace.template, workspace.level)


def _user_is_panel_member_for_submission(
    user: AbstractBaseUser, submission: FYPInterimPresentationPanelSubmission
) -> bool:
    return submission.panel_member.user_id == user.id


def user_may_enter_interim_marks(
    user: AbstractBaseUser, assignment: FYPInterimPresentationAssignment
) -> bool:
    if assignment.status == FYPInterimPresentationAssignmentStatus.FINALIZED:
        return False
    if not user_may_view_interim_assignment(user, assignment):
        return False
    if not _interim_setup_allowed(user, assignment.workspace):
        return False
    if user.is_superuser:
        return True
    return assignment.panel.members.filter(user=user).exists()


def user_may_edit_interim_submission(
    user: AbstractBaseUser, submission: FYPInterimPresentationPanelSubmission
) -> bool:
    if submission.status == FYPInterimPresentationSubmissionStatus.SUBMITTED:
        return False
    assignment = submission.assignment
    if assignment.status == FYPInterimPresentationAssignmentStatus.FINALIZED:
        return False
    if not user_may_view_interim_assignment(user, assignment):
        return False
    if not _interim_setup_allowed(user, assignment.workspace):
        return False
    if user.is_superuser:
        return True
    return _user_is_panel_member_for_submission(user, submission)


def user_may_submit_interim_submission(
    user: AbstractBaseUser, submission: FYPInterimPresentationPanelSubmission
) -> bool:
    return user_may_edit_interim_submission(user, submission)


def _user_is_panel_head_for_assignment(
    user: AbstractBaseUser, assignment: FYPInterimPresentationAssignment
) -> bool:
    return assignment.panel.members.filter(
        user=user,
        role=FYPInterimPresentationPanelMemberRole.HEAD,
    ).exists()


def user_may_finalize_interim_assignment(
    user: AbstractBaseUser, assignment: FYPInterimPresentationAssignment
) -> bool:
    if assignment.status != FYPInterimPresentationAssignmentStatus.READY_TO_FINALIZE:
        return False
    if not user_may_view_interim_assignment(user, assignment):
        return False
    workspace = assignment.workspace
    if user.is_superuser:
        return True
    if user_may_manage_interim_panels(user, workspace.template, workspace.level):
        return True
    return _user_is_panel_head_for_assignment(user, assignment)


def user_may_view_interim_submission(
    user: AbstractBaseUser, submission: FYPInterimPresentationPanelSubmission
) -> bool:
    return user_may_view_interim_assignment(user, submission.assignment)


def _final_presentation_workspace(user, assessment_or_workspace):
    if isinstance(assessment_or_workspace, FYPProjectFinalPresentationAssessment):
        return assessment_or_workspace.workspace
    return assessment_or_workspace


def user_may_view_final_presentation_assessment(
    user: AbstractBaseUser, assessment_or_workspace
) -> bool:
    workspace = _final_presentation_workspace(user, assessment_or_workspace)
    return user_may_view_project_workspace(user, workspace)


def _final_setup_allowed(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if user.is_superuser:
        return True
    from .final_presentation_services import final_presentation_excluded_from_approved_plan

    return not final_presentation_excluded_from_approved_plan(workspace)


def user_may_manage_final_presentation_panels(
    user: AbstractBaseUser, template: FYPTemplate, level: str
) -> bool:
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    if user_is_upc_for_template(user, template):
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    return user_is_level_coordinator_for_template_level(user, template, level)


def user_may_create_final_presentation_panel(
    user: AbstractBaseUser, template: FYPTemplate, level: str
) -> bool:
    return user_may_manage_final_presentation_panels(user, template, level)


def user_may_view_final_presentation_assignment(
    user: AbstractBaseUser, assignment: FYPFinalPresentationAssignment
) -> bool:
    workspace = assignment.workspace
    if user_may_view_project_workspace(user, workspace):
        return True
    if assignment.panel.members.filter(user=user).exists():
        return True
    return False


def user_may_assign_final_presentation_panel(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    if not user_may_view_project_workspace(user, workspace):
        return False
    if not _final_setup_allowed(user, workspace):
        return False
    return user_may_manage_final_presentation_panels(user, workspace.template, workspace.level)


def user_may_add_external_final_panel_member(
    user: AbstractBaseUser, assignment: FYPFinalPresentationAssignment
) -> bool:
    if assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        return False
    workspace = assignment.workspace
    if not _final_setup_allowed(user, workspace):
        return False
    return user_may_manage_final_presentation_panels(user, workspace.template, workspace.level)


def user_may_issue_final_presentation_marking_tasks(
    user: AbstractBaseUser, assignment: FYPFinalPresentationAssignment
) -> bool:
    if assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        return False
    workspace = assignment.workspace
    if not _final_setup_allowed(user, workspace):
        return False
    return user_may_manage_final_presentation_panels(user, workspace.template, workspace.level)


def user_may_update_final_presentation_assignment_schedule(
    user: AbstractBaseUser, assignment: FYPFinalPresentationAssignment
) -> bool:
    if assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        return False
    workspace = assignment.workspace
    if not _final_setup_allowed(user, workspace):
        return False
    return user_may_manage_final_presentation_panels(user, workspace.template, workspace.level)


def _user_is_final_panel_member_for_submission(
    user: AbstractBaseUser, submission: FYPFinalPresentationPanelSubmission
) -> bool:
    return submission.panel_member is not None and submission.panel_member.user_id == user.id


def user_may_edit_final_presentation_submission(
    user: AbstractBaseUser, submission: FYPFinalPresentationPanelSubmission
) -> bool:
    if submission.status == FYPFinalPresentationSubmissionStatus.SUBMITTED:
        return False
    assignment = submission.assignment
    if assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        return False
    if not user_may_view_final_presentation_assignment(user, assignment):
        return False
    if not _final_setup_allowed(user, assignment.workspace):
        return False
    if user.is_superuser:
        return True
    return _user_is_final_panel_member_for_submission(user, submission)


def user_may_submit_final_presentation_submission(
    user: AbstractBaseUser, submission: FYPFinalPresentationPanelSubmission
) -> bool:
    return user_may_edit_final_presentation_submission(user, submission)


def _user_is_final_panel_head_for_assignment(
    user: AbstractBaseUser, assignment: FYPFinalPresentationAssignment
) -> bool:
    return assignment.panel.members.filter(
        user=user,
        role=FYPFinalPresentationPanelMemberRole.HEAD,
    ).exists()


def user_may_finalize_final_presentation_assignment(
    user: AbstractBaseUser, assignment: FYPFinalPresentationAssignment
) -> bool:
    if assignment.status != FYPFinalPresentationAssignmentStatus.READY_TO_FINALIZE:
        return False
    if not user_may_view_final_presentation_assignment(user, assignment):
        return False
    workspace = assignment.workspace
    if user.is_superuser:
        return True
    if user_may_manage_final_presentation_panels(user, workspace.template, workspace.level):
        return True
    return _user_is_final_panel_head_for_assignment(user, assignment)


def user_may_view_final_presentation_submission(
    user: AbstractBaseUser, submission: FYPFinalPresentationPanelSubmission
) -> bool:
    return user_may_view_final_presentation_assignment(user, submission.assignment)


def user_may_enter_supervisor_assessment(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if not user_may_view_project_workspace(user, workspace):
        return False
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    if not _supervisor_assessment_entry_allowed(user, workspace):
        return False
    if user.is_superuser:
        return True
    return workspace.supervisor_id == user.id


def _report_review_workspace(user, report_review_or_workspace):
    if isinstance(report_review_or_workspace, FYPProjectReportReview):
        return report_review_or_workspace.workspace
    return report_review_or_workspace


def _report_review_setup_user_allowed(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if user.is_superuser:
        return True
    from .report_review_services import report_review_setup_allowed

    if not report_review_setup_allowed(user, workspace):
        return False
    template = workspace.template
    if user_is_upc_for_template(user, template):
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    if user_is_level_coordinator_for_template_level(user, template, workspace.level):
        return True
    return False


def user_may_view_report_review(user: AbstractBaseUser, report_review_or_workspace) -> bool:
    workspace = _report_review_workspace(user, report_review_or_workspace)
    return user_may_view_project_workspace(user, workspace)


def user_may_upload_report_for_review(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if not user_may_view_project_workspace(user, workspace):
        return False
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    return _report_review_setup_user_allowed(user, workspace)


def user_may_request_ai_report_review(
    user: AbstractBaseUser, report_review: FYPProjectReportReview
) -> bool:
    if report_review.status == FYPProjectReportReviewStatus.FINALIZED:
        return False
    return user_may_upload_report_for_review(user, report_review.workspace)


def user_may_perform_report_reviewer_1(
    user: AbstractBaseUser, report_review: FYPProjectReportReview
) -> bool:
    if not user_may_view_report_review(user, report_review):
        return False
    if report_review.status == FYPProjectReportReviewStatus.FINALIZED:
        return False
    workspace = report_review.workspace
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    if user.is_superuser:
        return True
    if user_is_upc_for_template(user, workspace.template):
        return True
    return user_is_level_coordinator_for_template_level(
        user, workspace.template, workspace.level
    )


def user_may_perform_report_reviewer_2(
    user: AbstractBaseUser, report_review: FYPProjectReportReview
) -> bool:
    if not user_may_view_report_review(user, report_review):
        return False
    if report_review.status == FYPProjectReportReviewStatus.FINALIZED:
        return False
    workspace = report_review.workspace
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    if user.is_superuser:
        return True
    if user_is_upc_for_template(user, workspace.template):
        return True
    return user_is_program_coordinator_for_template(user, workspace.template)


def user_may_finalize_report_review(
    user: AbstractBaseUser, report_review: FYPProjectReportReview
) -> bool:
    return user_may_perform_report_reviewer_2(user, report_review)


def user_may_manage_report_review_criteria(
    user: AbstractBaseUser, template_or_workspace
) -> bool:
    if isinstance(template_or_workspace, FYPProjectWorkspace):
        template = template_or_workspace.template
    elif isinstance(template_or_workspace, FYPReportReviewCriteriaSet):
        template = template_or_workspace.template
    else:
        template = template_or_workspace
    if not user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    if user_is_upc_for_template(user, template):
        return True
    return user_is_program_coordinator_for_template(user, template)


def user_may_view_final_assessment_summary(
    user: AbstractBaseUser, workspace: FYPProjectWorkspace
) -> bool:
    return user_may_view_project_workspace(user, workspace)


def _logbook_assessment_workspace(user, assessment_or_workspace):
    if isinstance(assessment_or_workspace, FYPProjectLogbookAssessment):
        return assessment_or_workspace.workspace
    return assessment_or_workspace


def _logbook_assessment_entry_allowed(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> bool:
    if user.is_superuser:
        return True
    from .logbook_assessment_services import logbook_assessment_setup_allowed

    return logbook_assessment_setup_allowed(user, workspace)


def _logbook_assessment_score_user_allowed(
    user: AbstractBaseUser, workspace: FYPProjectWorkspace
) -> bool:
    """Level PC (assigned level), PC, or UPC in scope may enter logbook score."""
    if user.is_superuser:
        return True
    if not _logbook_assessment_entry_allowed(user, workspace):
        return False
    template = workspace.template
    if user_is_upc_for_template(user, template):
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    return user_is_level_coordinator_for_template_level(user, template, workspace.level)


def user_may_view_logbook_assessment(
    user: AbstractBaseUser, assessment_or_workspace
) -> bool:
    workspace = _logbook_assessment_workspace(user, assessment_or_workspace)
    return user_may_view_project_workspace(user, workspace)


def user_may_edit_logbook_assessment(
    user: AbstractBaseUser, assessment_or_workspace
) -> bool:
    if isinstance(assessment_or_workspace, FYPProjectLogbookAssessment):
        assessment = assessment_or_workspace
        workspace = assessment.workspace
        if assessment.status == FYPProjectLogbookAssessmentStatus.FINALIZED:
            return False
    else:
        workspace = assessment_or_workspace
    if not user_may_view_logbook_assessment(user, workspace):
        return False
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    return _logbook_assessment_score_user_allowed(user, workspace)


def user_may_finalize_logbook_assessment(
    user: AbstractBaseUser, assessment: FYPProjectLogbookAssessment
) -> bool:
    return user_may_edit_logbook_assessment(user, assessment)


def _final_assessment_record_workspace(user, workspace_or_record):
    if isinstance(workspace_or_record, FYPProjectFinalAssessmentRecord):
        return workspace_or_record.workspace
    return workspace_or_record


def user_may_view_final_assessment_record(
    user: AbstractBaseUser, workspace_or_record
) -> bool:
    workspace = _final_assessment_record_workspace(user, workspace_or_record)
    return user_may_view_final_assessment_summary(user, workspace)


def _final_assessment_record_prepare_allowed(
    user: AbstractBaseUser, workspace: FYPProjectWorkspace
) -> bool:
    if not user_may_view_final_assessment_record(user, workspace):
        return False
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    if user.is_superuser:
        return True
    template = workspace.template
    if user_is_upc_for_template(user, template):
        return True
    if user_is_program_coordinator_for_template(user, template):
        return True
    return user_is_level_coordinator_for_template_level(user, template, workspace.level)


def user_may_prepare_final_assessment_record(
    user: AbstractBaseUser, workspace_or_record
) -> bool:
    if isinstance(workspace_or_record, FYPProjectFinalAssessmentRecord):
        record = workspace_or_record
        if record.status == FYPProjectFinalAssessmentRecordStatus.LOCKED:
            return False
        workspace = record.workspace
    else:
        workspace = workspace_or_record
        record = getattr(workspace, "final_assessment_record", None)
        if record is not None and record.status == FYPProjectFinalAssessmentRecordStatus.LOCKED:
            return False
    return _final_assessment_record_prepare_allowed(user, workspace)


def user_may_lock_final_assessment_record(
    user: AbstractBaseUser, record: FYPProjectFinalAssessmentRecord
) -> bool:
    if record.status == FYPProjectFinalAssessmentRecordStatus.LOCKED:
        return False
    if not user_may_view_final_assessment_record(user, record):
        return False
    if record.workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        return False
    if user.is_superuser:
        return True
    template = record.workspace.template
    if user_is_upc_for_template(user, template):
        return True
    return user_is_program_coordinator_for_template(user, template)
