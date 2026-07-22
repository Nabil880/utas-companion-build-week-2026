"""FYP Phase C5B: AI-assisted proposal review backend + coordinator decision (mock only)."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.audit_scope import get_audit_logs_for_user
from apps.final_year_projects import ai_review_services as ai_services
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import guards as fyp_guards
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPProposalAIReviewStatus,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.proposal_status import APPROVED_FOR_HOU_STATUSES, HOU_PACKAGE_SELECTABLE_STATUSES
from apps.final_year_projects.workspaces_display import proposal_is_workspace_ready
from apps.workflows.models import AuditLog, Task

from tests.fyp_ai_review_test_helpers import ensure_completed_ai_review_for_proposal


def _staff(user, *, unit, spec, branch, role):
    StaffProfile.objects.create(
        user=user,
        name=user.username,
        email=user.email,
        unit=unit,
        specialization=spec,
        branch=branch,
        role=role,
    )


def _slot(n: int) -> dict:
    return {
        "title": f"C5B Title {n}",
        "description": f"C5B Abstract {n}",
        "objectives": f"C5B Obj {n}",
        "expected_outcomes": f"C5B Out {n}",
        "nature_of_project": f"C5B Nat {n}",
        "software_used": f"C5B Sw {n}",
        "idea_source": f"C5B Idea {n}",
    }


_C5B_SETTINGS = dict(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=False,
    FYP_ENABLE_AI_PROPOSAL_REVIEW=True,
    FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=True,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
    FYP_ENABLE_HOU_APPROVAL=True,
    FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=False,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
    FYP_AI_REVIEW_PROVIDER="mock",
)


@override_settings(**_C5B_SETTINGS)
class FYPAIProposalReviewC5BTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.pc = User.objects.create_user("c5b_pc", "c5b_pc@test.edu", "pass")
        cls.coord_b = User.objects.create_user("c5b_coord_b", "c5b_coord_b@test.edu", "pass")
        cls.coord_a = User.objects.create_user("c5b_coord_a", "c5b_coord_a@test.edu", "pass")
        cls.sup = User.objects.create_user("c5b_sup", "c5b_sup@test.edu", "pass")
        cls.upc = User.objects.create_user("c5b_upc", "c5b_upc@test.edu", "pass")
        cls.hou = User.objects.create_user("c5b_hou", "c5b_hou@test.edu", "pass")
        cls.pc_sohar = User.objects.create_user("c5b_pc_s", "c5b_pc_s@test.edu", "pass")
        for u in (cls.pc, cls.coord_b, cls.coord_a, cls.sup, cls.upc, cls.hou, cls.pc_sohar):
            _staff(
                u,
                unit="C5B FYP Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=cls.role_lec,
            )
        cls.pc.staff_profile.role = cls.role_pc
        cls.pc.staff_profile.save()
        cls.pc_sohar.staff_profile.role = cls.role_pc
        cls.pc_sohar.staff_profile.branch = UtasBranch.SOHAR
        cls.pc_sohar.staff_profile.save()
        cls.upc.staff_profile.role = cls.role_upc
        cls.upc.staff_profile.save()
        cls.hou.staff_profile.role = cls.role_hou
        cls.hou.staff_profile.save()

        cls.tpl = FYPTemplate.objects.create(
            unit="C5B FYP Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2061-62",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=25),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.coord_b
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_A, user=cls.coord_a
        )
        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
        )
        cls.assignment = FYPSupervisorAssignment.objects.get(template=cls.tpl, supervisor=cls.sup)
        fyp_services.update_supervisor_required_proposal_count(
            assignment=cls.assignment, new_count=1, actor=cls.pc
        )
        fyp_services.submit_supervisor_proposals_joint(
            assignment=cls.assignment,
            user=cls.sup,
            slots=[_slot(1)],
            submit_final=True,
            bypass_deadline=False,
        )
        cls.proposal = FYPProposal.objects.get(assignment=cls.assignment, slot=1)

    def test_level_a_proposal_denied_for_b_level_coordinator(self):
        assign_a = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_A,
            supervisor=self.coord_a,
            assigned_by=self.pc,
        )
        proposal_a = FYPProposal.objects.create(
            assignment=assign_a,
            slot=1,
            title="Level A proposal",
            description="A abstract",
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.coord_b, proposal_a))
        review = ensure_completed_ai_review_for_proposal(
            self.proposal, requested_by=self.coord_b
        )
        self.proposal.refresh_from_db()
        review.refresh_from_db()
        self.assertEqual(review.status, FYPProposalAIReviewStatus.COMPLETED)
        self.assertTrue(review.input_hash)
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION)

    def test_payload_excludes_student_data(self):
        FYPProposalStudent.objects.create(
            proposal=self.proposal, student_id="STU1", student_name="Hidden Student"
        )
        payload = ai_services.build_proposal_review_payload(self.proposal)
        blob = str(payload).lower()
        self.assertNotIn("hidden student", blob)
        self.assertNotIn("stu1", blob)
        self.assertIn("title", payload)

    def test_content_edit_marks_latest_review_stale(self):
        review = ensure_completed_ai_review_for_proposal(
            self.proposal, requested_by=self.coord_b
        )
        original_hash = review.input_hash
        self.proposal.title = "Edited title after AI review"
        self.proposal.save()
        changed = ai_services.mark_ai_review_stale_if_content_changed(
            proposal=self.proposal, actor=self.coord_b
        )
        self.assertTrue(changed)
        review.refresh_from_db()
        self.assertEqual(review.status, FYPProposalAIReviewStatus.STALE)
        self.assertNotEqual(original_hash, ai_services.compute_proposal_content_hash(self.proposal))

    def test_stale_review_does_not_corrupt_proposal_status(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord_b)
        self.proposal.title = "Another edit"
        self.proposal.save()
        ai_services.mark_ai_review_stale_if_content_changed(proposal=self.proposal, actor=self.coord_b)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION)

    def test_level_pc_can_request_ai_for_own_level_only(self):
        self.assertTrue(fyp_perm.user_may_request_ai_proposal_review(self.coord_b, self.proposal))
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.coord_a, self.proposal))
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.sup, self.proposal))

    def test_pc_upc_can_request_ai_in_scope(self):
        self.assertTrue(fyp_perm.user_may_request_ai_proposal_review(self.pc, self.proposal))
        self.assertTrue(fyp_perm.user_may_request_ai_proposal_review(self.upc, self.proposal))

    def test_cross_branch_denied(self):
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.pc_sohar, self.proposal))

    def test_coordinator_approve_sets_coordinator_approved_status(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord_b)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord_b,
        )
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)
        self.assertIn(self.proposal.status, APPROVED_FOR_HOU_STATUSES)
        self.assertIn(self.proposal.status, HOU_PACKAGE_SELECTABLE_STATUSES)

    def test_coordinator_approved_is_hou_selectable_and_workspace_eligible_after_hou(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord_b)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord_b,
        )
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        fyp_services.hou_approve_package_phase4(template=self.tpl, user=self.hou)
        self.proposal.refresh_from_db()
        self.tpl.refresh_from_db()
        FYPProposalStudent.objects.create(
            proposal=self.proposal, student_id="C5B1", student_name="Student C5B"
        )
        self.assertTrue(proposal_is_workspace_ready(proposal=self.proposal, template=self.tpl))

    def test_title_modification_requires_approved_title_and_remarks(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord_b)
        with self.assertRaises(ValueError):
            coord_services.record_coordinator_proposal_decision(
                proposal=self.proposal,
                decision=CoordinatorProposalDecision.APPROVED_WITH_TITLE_MODIFICATION,
                decided_by=self.coord_b,
                approved_title="New official title",
                remarks="",
            )
        row = coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED_WITH_TITLE_MODIFICATION,
            decided_by=self.coord_b,
            approved_title="New official title",
            remarks="Align with department naming.",
        )
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)
        self.assertEqual(row.approved_title, "New official title")
        self.assertEqual(self.proposal.title, "C5B Title 1")

    def test_return_for_revision_requires_remarks_and_sets_revision_status(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord_b)
        with self.assertRaises(ValueError):
            coord_services.record_coordinator_proposal_decision(
                proposal=self.proposal,
                decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
                decided_by=self.coord_b,
                remarks="",
            )
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            decided_by=self.coord_b,
            remarks="Clarify outcomes.",
        )
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_REVISION_REQUESTED)
        self.assertTrue(
            Task.objects.filter(
                task_type="FYP_SUPERVISOR_PROPOSAL_REVISION",
                assigned_to=self.sup,
                status="TODO",
                payload__fyp_proposal_id=self.proposal.pk,
            ).exists()
        )

    def test_rejected_not_hou_selectable(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord_b)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.REJECTED,
            decided_by=self.coord_b,
            remarks="Out of scope.",
        )
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_REJECTED)
        self.assertNotIn(self.proposal.status, HOU_PACKAGE_SELECTABLE_STATUSES)

    def test_supervisor_and_pc_upc_cannot_decide(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord_b)
        self.assertFalse(fyp_perm.user_may_decide_proposal_as_coordinator(self.sup, self.proposal))
        self.assertFalse(fyp_perm.user_may_decide_proposal_as_coordinator(self.pc, self.proposal))
        self.assertFalse(fyp_perm.user_may_decide_proposal_as_coordinator(self.upc, self.proposal))

    @override_settings(FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=True)
    def test_strict_ai_required_blocks_without_completed_review(self):
        self.proposal.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
        self.proposal.save()
        with self.assertRaises(ValueError):
            coord_services.record_coordinator_proposal_decision(
                proposal=self.proposal,
                decision=CoordinatorProposalDecision.APPROVED,
                decided_by=self.coord_b,
            )

    @override_settings(FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=True)
    def test_strict_ai_required_blocks_stale_review(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord_b)
        self.proposal.title = "Stale trigger edit"
        self.proposal.save()
        ai_services.mark_ai_review_stale_if_content_changed(proposal=self.proposal, actor=self.coord_b)
        with self.assertRaises(ValueError):
            coord_services.record_coordinator_proposal_decision(
                proposal=self.proposal,
                decision=CoordinatorProposalDecision.APPROVED,
                decided_by=self.coord_b,
            )

    def test_ai_path_blocks_decision_without_completed_review_even_when_setting_false(self):
        self.proposal.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
        self.proposal.save(update_fields=["status", "updated_at"])
        with self.assertRaises(ValueError) as ctx:
            coord_services.record_coordinator_proposal_decision(
                proposal=self.proposal,
                decision=CoordinatorProposalDecision.APPROVED,
                decided_by=self.coord_b,
            )
        self.assertIn("AI-assisted review is required", str(ctx.exception))

    @override_settings(
        FYP_ENABLE_AI_PROPOSAL_REVIEW=False,
        FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=True,
        FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=False,
    )
    def test_legacy_coordinator_audit_note_without_ai_path(self):
        self.proposal.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
        self.proposal.save(update_fields=["status", "updated_at"])
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord_b,
        )
        log = AuditLog.objects.filter(action="FYP_COORDINATOR_PROPOSAL_APPROVED").latest("created_at")
        self.assertIn("ai_review_present", log.after)
        self.assertFalse(log.after.get("ai_review_present"))

    def test_audit_actions_logged_for_ai_and_coordinator(self):
        ai_services.request_proposal_ai_review(proposal=self.proposal, requested_by=self.coord_b)
        requested = AuditLog.objects.filter(action="FYP_AI_PROPOSAL_REVIEW_REQUESTED").latest(
            "created_at"
        )
        self.assertEqual(requested.after.get("proposal_id"), self.proposal.pk)
        self.assertIn("cycle_id", requested.after)
        self.assertIn("specialization", requested.after)
        self.assertIn("level", requested.after)
        self.assertIn("requested_by_id", requested.after)
        self.assertIn("provider", requested.after)
        self.assertNotIn("description", requested.after)
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord_b)
        self.proposal.title = "Audit stale edit"
        self.proposal.save()
        ai_services.mark_ai_review_stale_if_content_changed(proposal=self.proposal, actor=self.coord_b)
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord_b)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.REJECTED,
            decided_by=self.coord_b,
            remarks="Not suitable.",
        )
        actions = {log.action for log in get_audit_logs_for_user(self.coord_b, limit=80)}
        self.assertIn("FYP_AI_PROPOSAL_REVIEW_REQUESTED", actions)
        self.assertIn("FYP_AI_PROPOSAL_REVIEW_COMPLETED", actions)
        self.assertIn("FYP_AI_PROPOSAL_REVIEW_STALE", actions)
        self.assertIn("FYP_COORDINATOR_PROPOSAL_REJECTED", actions)

    def test_guards_allow_phase4_when_ai_path_enabled_without_panel(self):
        fyp_guards.require_fyp_proposal_review_path()
        fyp_guards.require_fyp_hou_approval()
        fyp_guards.require_fyp_student_assignment()


@override_settings(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=True,
    FYP_ENABLE_AI_PROPOSAL_REVIEW=False,
    FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=False,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
    FYP_ENABLE_HOU_APPROVAL=True,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
)
class FYPC5BPanelCompatibilityTests(TestCase):
    """Panel-approved proposals remain HoU-selectable (shared eligibility helpers)."""

    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.pc = User.objects.create_user("c5b_panel_pc", "c5b_panel_pc@test.edu", "pass")
        cls.sup = User.objects.create_user("c5b_panel_sup", "c5b_panel_sup@test.edu", "pass")
        _staff(
            cls.pc,
            unit="C5B Panel Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        _staff(
            cls.sup,
            unit="C5B Panel Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit="C5B Panel Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2062-63",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        assignment = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
        )
        cls.proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Panel approved title",
            status=FYPProposal.STATUS_PANEL_APPROVED,
        )

    def test_panel_approved_remains_hou_selectable(self):
        self.assertIn(self.proposal.status, HOU_PACKAGE_SELECTABLE_STATUSES)
        self.assertTrue(fyp_perm.user_may_toggle_select_for_hou_phase4(self.pc, self.proposal))


@override_settings(**_C5B_SETTINGS)
class FYPAIRunPolicyH1Tests(FYPAIProposalReviewC5BTests):
    def _proposals_url(self):
        cycle = self.tpl.unit_cycle
        return reverse(
            "final_year_projects:specialization_proposals",
            args=[cycle.pk, self.tpl.pk],
        )

    def _detail_url(self, proposal=None):
        proposal = proposal or self.proposal
        cycle = self.tpl.unit_cycle
        return reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[cycle.pk, self.tpl.pk, proposal.pk],
        )

    def _request_ai_url(self, proposal=None):
        proposal = proposal or self.proposal
        return reverse(
            "final_year_projects:request_ai_proposal_review",
            args=[proposal.pk],
        )

    def test_submitted_proposal_without_ai_shows_request(self):
        self.assertTrue(fyp_perm.user_may_request_ai_proposal_review(self.pc, self.proposal))
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Request AI-assisted review")

    def test_pending_ai_review_blocks_repeat_request(self):
        from apps.final_year_projects.models import FYPProposalAIReview

        FYPProposalAIReview.objects.create(
            proposal=self.proposal,
            status=FYPProposalAIReviewStatus.PENDING,
            requested_by=self.pc,
        )
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.pc, self.proposal))
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertNotContains(r, ">Request AI-assisted review</button>")

    def test_completed_ai_review_blocks_repeat_request(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.pc)
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.pc, self.proposal))
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Review guidance ready")
        self.assertNotContains(r, ">Request AI-assisted review</button>")

    def test_failed_ai_review_allows_retry(self):
        from apps.final_year_projects.models import FYPProposalAIReview

        FYPProposalAIReview.objects.create(
            proposal=self.proposal,
            status=FYPProposalAIReviewStatus.FAILED,
            requested_by=self.pc,
            user_message="Provider error.",
        )
        self.assertTrue(fyp_perm.user_may_request_ai_proposal_review(self.pc, self.proposal))
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.pc
        )
        self.assertEqual(review.status, FYPProposalAIReviewStatus.COMPLETED)

    def test_stale_ai_review_allows_retry(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.pc)
        self.proposal.title = "Revised title after stale"
        self.proposal.save()
        ai_services.mark_ai_review_stale_if_content_changed(
            proposal=self.proposal, actor=self.pc
        )
        self.assertTrue(fyp_perm.user_may_request_ai_proposal_review(self.pc, self.proposal))

    def test_lpc_approve_blocks_further_ai_request(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.pc)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord_b,
        )
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.pc, self.proposal))

    def test_supervisor_revision_after_modifications_allows_new_ai_request(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.pc)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            decided_by=self.coord_b,
            remarks="Revise objectives.",
        )
        fyp_services.submit_proposal_revision_phase3(
            proposal=self.proposal,
            user=self.sup,
            cleaned={
                "title": "Revised C5B Title",
                "description": "Revised abstract",
                "objectives": "Revised obj",
                "expected_outcomes": "Revised out",
                "nature_of_project": "Revised nat",
                "software_used": "Revised sw",
                "idea_source": "Revised idea",
            },
        )
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_REVISION_SUBMITTED)
        latest = ai_services.get_latest_ai_review(self.proposal)
        self.assertEqual(latest.status, FYPProposalAIReviewStatus.STALE)
        self.assertTrue(fyp_perm.user_may_request_ai_proposal_review(self.pc, self.proposal))

    def test_replacement_proposal_allows_ai_request(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.pc)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.REJECTED,
            decided_by=self.coord_b,
            remarks="Reject for replacement.",
        )
        replacement = FYPProposal.objects.get(assignment=self.assignment, slot=1)
        replacement.title = "Replacement C5B Title"
        replacement.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
        replacement.save()
        self.assertTrue(fyp_perm.user_may_request_ai_proposal_review(self.pc, replacement))

    def test_detail_hides_request_updated_for_completed_review(self):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.pc)
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertNotContains(r, "Request updated AI-assisted review")
        self.assertNotContains(r, ">Request AI-assisted review</button>")

    def test_lpc_decision_gate_still_requires_completed_ai(self):
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertContains(r, "AI-assisted guidance must be prepared")

    def test_online_library_with_completed_ai_hides_request_on_proposals_page(self):
        self.proposal.title = "Online Library Website for Downloading Engineering Notes"
        self.proposal.save(update_fields=["title", "updated_at"])
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.pc)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Online Library Website for Downloading Engineering Notes")
        self.assertContains(r, "Review guidance ready")
        content = r.content.decode()
        anchor = content.index("Online Library Website for Downloading Engineering Notes")
        next_card = content.find('<div class="card fyp-proposal-card">', anchor + 1)
        card_html = content[anchor:next_card if next_card != -1 else len(content)]
        self.assertNotIn("Request AI-assisted review", card_html)
