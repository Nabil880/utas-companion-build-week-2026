"""FYP-HOU-PACKAGE-H2A — per-proposal HoU decision foundation."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.views import _merge_dashboard_my_tasks, _workflow_task_dashboard_item
from apps.dashboard.audit_scope import get_audit_logs_for_user
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import hou_package_services as hou_pkg
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import workspace_eligibility
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPHoUProposalDecision,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.tasks import TASK_COORDINATOR_DECISION, TASK_HOU, TASK_HOU_PROPOSAL_RETURNED
from apps.workflows.models import Task
from tests.fyp_ai_review_test_helpers import ensure_completed_ai_review_for_proposal

_H2A_FLAGS = dict(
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

EECE_UNIT = "Electrical, Electronics & Computer Engineering"


def _staff(user, *, unit, spec, branch, role):
    StaffProfile.objects.create(
        user=user,
        name=user.username.replace("_", " ").title(),
        email=user.email,
        unit=unit,
        specialization=spec,
        branch=branch,
        role=role,
    )


@override_settings(**_H2A_FLAGS)
class FYPHouPackagePerProposalH2ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("h2a_pc", "h2a_pc@test.edu", "pass")
        cls.coord = User.objects.create_user("h2a_coord", "h2a_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("h2a_sup", "h2a_sup@test.edu", "pass")
        cls.sup2 = User.objects.create_user("h2a_sup2", "h2a_sup2@test.edu", "pass")
        cls.hou = User.objects.create_user("h2a_hou", "h2a_hou@test.edu", "pass")
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.coord, cls.role_lec),
            (cls.sup, cls.role_lec),
            (cls.sup2, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            _staff(
                u,
                unit=EECE_UNIT,
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=role,
            )
        cls.tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=cls.coord,
        )
        cls.assignment1 = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
            required_proposal_count=1,
        )
        cls.assignment2 = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup2,
            assigned_by=cls.pc,
            required_proposal_count=1,
        )
        fyp_services.ensure_proposal_slots_for_assignment(cls.assignment1)
        fyp_services.ensure_proposal_slots_for_assignment(cls.assignment2)
        cls.proposal1 = cls.assignment1.proposals.get(slot=1)
        cls.proposal2 = cls.assignment2.proposals.get(slot=1)

    def setUp(self):
        self.tpl.refresh_from_db()
        self.tpl.status = FYPTemplate.STATUS_OPEN
        self.tpl.hou_package_state = ""
        self.tpl.hou_package_round = 1
        self.tpl.hou_approved_at = None
        self.tpl.hou_return_remarks = ""
        self.tpl.save(
            update_fields=[
                "status",
                "hou_package_state",
                "hou_package_round",
                "hou_approved_at",
                "hou_return_remarks",
                "updated_at",
            ]
        )
        for proposal in (self.proposal1, self.proposal2):
            proposal.refresh_from_db()
            proposal.title = f"Title {proposal.pk}"
            proposal.status = FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION
            proposal.selected_for_hou = False
            proposal.save(update_fields=["title", "status", "selected_for_hou", "updated_at"])
            ensure_completed_ai_review_for_proposal(proposal, requested_by=self.coord)
            coord_services.record_coordinator_proposal_decision(
                proposal=proposal,
                decision=CoordinatorProposalDecision.APPROVED,
                decided_by=self.coord,
            )
            proposal.refresh_from_db()

    def _submit_package(self, *proposals):
        for proposal in proposals:
            fyp_services.set_proposal_selected_for_hou_phase4(
                proposal=proposal, user=self.pc, selected=True
            )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        self.tpl.refresh_from_db()
        for proposal in proposals:
            proposal.refresh_from_db()

    def test_hou_can_approve_one_selected_proposal(self):
        self._submit_package(self.proposal1)
        decision = hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=self.proposal1, actor=self.hou
        )
        self.assertEqual(decision.decision, FYPHoUProposalDecision.DECISION_APPROVED)
        self.assertTrue(hou_pkg.proposal_hou_approved(self.proposal1))

    def test_hou_can_return_one_selected_proposal_with_remarks(self):
        self._submit_package(self.proposal1)
        decision = hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal1,
            actor=self.hou,
            remarks="Revise scope.",
        )
        self.assertEqual(decision.decision, FYPHoUProposalDecision.DECISION_RETURNED)
        self.assertTrue(hou_pkg.proposal_hou_returned(self.proposal1))

    def test_return_without_remarks_is_blocked(self):
        self._submit_package(self.proposal1)
        with self.assertRaises(ValueError) as ctx:
            hou_pkg.hou_return_proposal_phase4(
                template=self.tpl,
                proposal=self.proposal1,
                actor=self.hou,
                remarks="   ",
            )
        self.assertIn("Remarks are required", str(ctx.exception))

    def test_returned_proposal_is_auto_deselected(self):
        self._submit_package(self.proposal1)
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal1,
            actor=self.hou,
            remarks="Needs correction.",
        )
        self.proposal1.refresh_from_db()
        self.assertFalse(self.proposal1.selected_for_hou)

    def test_returned_proposal_not_eligible_for_student_assignment_or_workspace(self):
        self._submit_package(self.proposal1)
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal1,
            actor=self.hou,
            remarks="Needs correction.",
        )
        self.proposal1.refresh_from_db()
        self.assertFalse(fyp_perm._proposal_eligible_for_student_assignment(self.proposal1))
        self.assertFalse(
            workspace_eligibility.proposal_is_workspace_ready(
                proposal=self.proposal1, template=self.tpl
            )
        )

    def test_approved_proposal_eligible_after_per_proposal_hou_approval(self):
        self._submit_package(self.proposal1)
        hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=self.proposal1, actor=self.hou
        )
        self.proposal1.refresh_from_db()
        self.assertTrue(fyp_perm._proposal_eligible_for_student_assignment(self.proposal1))
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal1,
            user=self.sup,
            student_id="S1001",
            student_name="Student One",
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal1, actor=self.sup
        )
        self.assertTrue(
            workspace_eligibility.proposal_is_workspace_ready(
                proposal=self.proposal1, template=self.tpl
            )
        )

    def test_one_approved_one_pending_keeps_package_submitted(self):
        self._submit_package(self.proposal1, self.proposal2)
        hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=self.proposal1, actor=self.hou
        )
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU)
        self.assertIsNone(self.tpl.hou_approved_at)

    def test_all_decided_with_one_approved_sets_package_hou_approved(self):
        self._submit_package(self.proposal1, self.proposal2)
        hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=self.proposal1, actor=self.hou
        )
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal2,
            actor=self.hou,
            remarks="Rework required.",
        )
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_APPROVED)
        self.assertIsNotNone(self.tpl.hou_approved_at)

    def test_all_returned_sets_package_hou_returned(self):
        self._submit_package(self.proposal1, self.proposal2)
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal1,
            actor=self.hou,
            remarks="Return one.",
        )
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal2,
            actor=self.hou,
            remarks="Return two.",
        )
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_RETURNED)

    def test_duplicate_decision_in_same_round_is_blocked(self):
        self._submit_package(self.proposal1, self.proposal2)
        hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=self.proposal1, actor=self.hou
        )
        with self.assertRaises(ValueError) as ctx:
            hou_pkg.hou_approve_proposal_phase4(
                template=self.tpl,
                proposal=self.proposal1,
                actor=self.hou,
            )
        self.assertIn("already been recorded", str(ctx.exception))

    def test_resubmission_uses_new_round_and_preserves_history(self):
        from apps.final_year_projects import hou_return_routing_services as hou_route

        self._submit_package(self.proposal1)
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal1,
            actor=self.hou,
            remarks="Fix title.",
        )
        self.assertEqual(
            FYPHoUProposalDecision.objects.filter(proposal=self.proposal1).count(),
            1,
        )
        hou_route.route_hou_return_to_lpc_phase4(
            proposal=self.proposal1,
            actor=self.pc,
            routing_note="Re-review before resubmit.",
        )
        self.proposal1.refresh_from_db()
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal1,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord,
        )
        self.proposal1.refresh_from_db()
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal1, user=self.pc, selected=True
        )
        self.proposal1.refresh_from_db()
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_round, 2)
        self.assertEqual(
            FYPHoUProposalDecision.objects.filter(proposal=self.proposal1).count(),
            1,
        )
        hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=self.proposal1, actor=self.hou
        )
        self.assertEqual(
            FYPHoUProposalDecision.objects.filter(proposal=self.proposal1).count(),
            2,
        )
        round1 = FYPHoUProposalDecision.objects.get(proposal=self.proposal1, package_round=1)
        round2 = FYPHoUProposalDecision.objects.get(proposal=self.proposal1, package_round=2)
        self.assertEqual(round1.decision, FYPHoUProposalDecision.DECISION_RETURNED)
        self.assertEqual(round2.decision, FYPHoUProposalDecision.DECISION_APPROVED)

    def test_audit_actions_recorded_with_safe_payload(self):
        self._submit_package(self.proposal1, self.proposal2)
        hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=self.proposal1, actor=self.hou
        )
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal2,
            actor=self.hou,
            remarks="Needs work.",
        )
        logs = get_audit_logs_for_user(self.hou, limit=50)
        actions = {entry.action for entry in logs}
        self.assertIn("FYP_HOU_PROPOSAL_APPROVED", actions)
        self.assertIn("FYP_HOU_PROPOSAL_RETURNED", actions)
        approved_log = next(e for e in logs if e.action == "FYP_HOU_PROPOSAL_APPROVED")
        returned_log = next(e for e in logs if e.action == "FYP_HOU_PROPOSAL_RETURNED")
        for entry in (approved_log, returned_log):
            payload = entry.after or {}
            self.assertIn("proposal_id", payload)
            self.assertIn("template_id", payload)
            self.assertIn("package_round", payload)
            self.assertIn("pending_count", payload)
            self.assertIn("approved_count", payload)
            self.assertIn("returned_count", payload)
            self.assertNotIn("prompt", str(payload).lower())

    def test_existing_full_package_return_still_works(self):
        self._submit_package(self.proposal1)
        fyp_services.hou_return_package_phase4(
            template=self.tpl,
            user=self.hou,
            remarks="Return entire package.",
        )
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_RETURNED)
        self.assertIn("Return entire package", self.tpl.hou_return_remarks)

    def test_legacy_hou_decide_path_unchanged_with_advanced_workflow(self):
        with override_settings(FYP_ENABLE_ADVANCED_WORKFLOW=True):
            proposal = self.proposal1
            proposal.status = FYPProposal.STATUS_HOU_QUEUED
            proposal.save(update_fields=["status", "updated_at"])
            fyp_services.hou_decide(
                proposal=proposal,
                user=self.hou,
                approve=False,
                justification="Legacy decline.",
            )
            proposal.refresh_from_db()
            self.assertEqual(proposal.status, FYPProposal.STATUS_HOU_DECLINED)
            self.assertEqual(proposal.hou_decided_by_id, self.hou.pk)
            self.assertEqual(proposal.hou_justification, "Legacy decline.")
            self.assertFalse(
                FYPHoUProposalDecision.objects.filter(proposal=proposal).exists()
            )


@override_settings(**_H2A_FLAGS)
class FYPHouPackageH2BReviewPageTests(FYPHouPackagePerProposalH2ATests):
    def _hou_review_url(self):
        return reverse("final_year_projects:hou_review", args=[self.tpl.pk])

    def _detail_url(self, proposal):
        cycle = self.tpl.unit_cycle
        return (
            reverse(
                "final_year_projects:specialization_proposal_detail",
                args=[cycle.pk, self.tpl.pk, proposal.pk],
            )
            + "?from_hou=1"
        )

    def test_hou_review_page_shows_return_action_for_pending(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Approve proposal")
        self.assertNotContains(r, 'name="action" value="approve_proposal"')
        self.assertContains(r, "Return proposal")
        self.assertContains(r, "View proposal details")

    def test_return_proposal_via_page_requires_remarks(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "   ",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertFalse(
            FYPHoUProposalDecision.objects.filter(
                proposal=self.proposal1,
                decision=FYPHoUProposalDecision.DECISION_RETURNED,
            ).exists()
        )

    def test_return_proposal_via_page_creates_returned_decision(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "Revise objectives.",
            },
        )
        decision = FYPHoUProposalDecision.objects.get(proposal=self.proposal1)
        self.assertEqual(decision.decision, FYPHoUProposalDecision.DECISION_RETURNED)
        self.proposal1.refresh_from_db()
        self.assertFalse(self.proposal1.selected_for_hou)

    def test_returned_proposal_shows_badge_and_remarks_on_review_page(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "Scope too broad for one semester.",
            },
        )
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Returned by HoU")
        self.assertContains(r, "Scope too broad for one semester")
        self.assertNotContains(r, 'value="approve_proposal"')

    def test_approved_proposal_shows_badge_without_duplicate_actions(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        c.post(self._hou_review_url(), {"action": "approve"})
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Approved by HoU")
        self.assertNotContains(r, 'value="approve_proposal"')
        self.assertNotContains(r, ">Return proposal</button>")

    def test_one_approved_one_pending_keeps_package_submitted_on_page(self):
        self._submit_package(self.proposal1, self.proposal2)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal2.pk,
                "remarks": "Needs revision.",
            },
        )
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Submitted to HoU")
        self.assertContains(r, "Approve remaining proposals")
        self.assertNotContains(r, "Approve proposal")

    def test_one_approved_one_returned_completes_package_on_page(self):
        self._submit_package(self.proposal1, self.proposal2)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal2.pk,
                "remarks": "Needs revision.",
            },
        )
        c.post(self._hou_review_url(), {"action": "approve"})
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_APPROVED)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Approved by HoU")
        self.assertContains(r, "Returned by HoU")

    def test_all_returned_hides_bulk_approve_on_page(self):
        self._submit_package(self.proposal1, self.proposal2)
        c = Client()
        c.force_login(self.hou)
        for proposal, note in (
            (self.proposal1, "Return one."),
            (self.proposal2, "Return two."),
        ):
            c.post(
                self._hou_review_url(),
                {
                    "action": "return_proposal",
                    "proposal_id": proposal.pk,
                    "remarks": note,
                },
            )
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_RETURNED)
        r = c.get(self._hou_review_url())
        self.assertNotContains(r, 'name="action" value="approve"')
        self.assertNotContains(r, "Approve package")
        self.assertNotContains(r, "Approve remaining proposals")

    def test_bulk_approve_via_page_approves_remaining_pending(self):
        self._submit_package(self.proposal1, self.proposal2)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "Return first.",
            },
        )
        c.post(self._hou_review_url(), {"action": "approve"})
        self.assertFalse(hou_pkg.proposal_hou_approved(self.proposal1))
        self.assertTrue(hou_pkg.proposal_hou_approved(self.proposal2))

    def test_hou_review_shows_compact_decision_counts(self):
        self._submit_package(self.proposal1, self.proposal2)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "2 pending · 0 approved · 0 returned")

    def test_hou_review_summary_uses_compact_layout(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "fyp-hou-review__summary")
        self.assertNotContains(r, "<dt>Package status</dt>")

    def test_hou_detail_shows_ai_review_and_read_only_lpc(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._detail_url(self.proposal1))
        self.assertContains(r, "AI Proposal Review")
        self.assertContains(r, "Recorded Level Project Coordinator decision")
        self.assertNotContains(r, "Your decision")
        self.assertNotContains(r, "Request updated AI-assisted review")
        self.assertNotContains(r, "Record decision")
        self.assertNotContains(r, "Correct Level Project Coordinator decision")

    def test_hou_review_post_creates_audit_via_services(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "Audit return check.",
            },
        )
        actions = {e.action for e in get_audit_logs_for_user(self.hou, limit=50)}
        self.assertIn("FYP_HOU_PROPOSAL_RETURNED", actions)

    def test_full_package_return_via_review_page_still_works(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {"action": "return", "remarks": "Return entire package from review page."},
        )
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_RETURNED)
        self.assertIn("Return entire package from review page.", self.tpl.hou_return_remarks)


@override_settings(**_H2A_FLAGS)
class FYPHouPackageH2BUIFixTests(FYPHouPackageH2BReviewPageTests):
    def test_pending_card_does_not_show_approve_proposal(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertNotContains(r, "Approve proposal")
        self.assertNotContains(r, 'value="approve_proposal"')

    def test_pending_card_shows_return_proposal(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, ">Return proposal</button>")

    def test_return_remarks_textarea_not_visible_on_card_by_default(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        content = r.content.decode()
        card_start = content.index(f"Title {self.proposal1.pk}")
        dialog_start = content.index(f'id="hou-return-dialog-{self.proposal1.pk}"')
        card_body = content[card_start:dialog_start]
        self.assertNotIn('name="remarks"', card_body)
        self.assertIn('name="remarks"', content[dialog_start:dialog_start + 2000])

    def test_return_modal_markup_present_for_pending_proposal(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Return proposal for correction")
        self.assertContains(r, f'id="hou-return-dialog-{self.proposal1.pk}"')
        self.assertContains(r, "Confirm return")

    def test_return_modal_requires_remarks(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "   ",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertFalse(hou_pkg.proposal_hou_returned(self.proposal1))

    def test_successful_modal_return_creates_returned_decision(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "Modal return note.",
            },
        )
        self.assertEqual(r.status_code, 302)
        self.assertTrue(hou_pkg.proposal_hou_returned(self.proposal1))

    def test_returned_proposal_shows_badge_and_remarks_snippet(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "Scope too broad.",
            },
        )
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Returned by HoU")
        self.assertContains(r, "Scope too broad")
        self.assertNotContains(r, ">Return proposal</button>")

    def test_returned_proposal_does_not_show_return_again(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "Done once.",
            },
        )
        r = c.get(self._hou_review_url())
        self.assertNotContains(r, f'hou-return-dialog-{self.proposal1.pk}')

    def test_package_level_approve_bulk_approves_pending(self):
        self._submit_package(self.proposal1, self.proposal2)
        c = Client()
        c.force_login(self.hou)
        c.post(self._hou_review_url(), {"action": "approve"})
        self.assertTrue(hou_pkg.proposal_hou_approved(self.proposal1))
        self.assertTrue(hou_pkg.proposal_hou_approved(self.proposal2))

    def test_one_returned_package_approve_approves_remaining_pending(self):
        self._submit_package(self.proposal1, self.proposal2)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "Return one.",
            },
        )
        c.post(self._hou_review_url(), {"action": "approve"})
        self.assertTrue(hou_pkg.proposal_hou_returned(self.proposal1))
        self.assertTrue(hou_pkg.proposal_hou_approved(self.proposal2))

    def test_hou_detail_shows_return_proposal_for_pending(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._detail_url(self.proposal1))
        self.assertContains(r, ">Return proposal</button>")
        self.assertContains(r, "Return proposal for correction")

    def test_hou_detail_return_requires_remarks(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.post(
            self._detail_url(self.proposal1),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "  ",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertFalse(hou_pkg.proposal_hou_returned(self.proposal1))

    def test_hou_detail_does_not_show_per_proposal_approve(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._detail_url(self.proposal1))
        self.assertNotContains(r, "Approve proposal")
        self.assertNotContains(r, 'value="approve_proposal"')

    def test_hou_detail_still_shows_ai_review(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._detail_url(self.proposal1))
        self.assertContains(r, "AI Proposal Review")

    def test_h2c_returned_proposal_task_still_created_from_modal_return(self):
        self._submit_package(self.proposal1)
        c = Client()
        c.force_login(self.hou)
        c.post(
            self._hou_review_url(),
            {
                "action": "return_proposal",
                "proposal_id": self.proposal1.pk,
                "remarks": "Task check.",
            },
        )
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_HOU_PROPOSAL_RETURNED,
                assigned_to=self.pc,
                payload__fyp_proposal_id=self.proposal1.pk,
            ).exists()
        )


@override_settings(**_H2A_FLAGS)
class FYPHouPackageH2CReturnedProposalTests(FYPHouPackagePerProposalH2ATests):
    def setUp(self):
        super().setUp()
        Task.objects.filter(
            payload__fyp_template_id=self.tpl.pk,
            task_type__in=(TASK_HOU, TASK_HOU_PROPOSAL_RETURNED),
        ).delete()

    def _proposals_url(self):
        cycle = self.tpl.unit_cycle
        return reverse(
            "final_year_projects:specialization_proposals",
            args=[cycle.pk, self.tpl.pk],
        )

    def _detail_url(self, proposal):
        cycle = self.tpl.unit_cycle
        return reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[cycle.pk, self.tpl.pk, proposal.pk],
        )

    def _return_proposal1(self, remarks="Revise scope and resubmit."):
        self._submit_package(self.proposal1)
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal1,
            actor=self.hou,
            remarks=remarks,
        )
        self.proposal1.refresh_from_db()
        self.tpl.refresh_from_db()

    def test_hou_return_creates_pc_upc_returned_proposal_task(self):
        self._return_proposal1()
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_HOU_PROPOSAL_RETURNED,
                status="TODO",
                assigned_to=self.pc,
                payload__fyp_proposal_id=self.proposal1.pk,
            ).exists()
        )

    def test_returned_proposal_task_dashboard_label_is_meaningful(self):
        self._return_proposal1()
        task = Task.objects.get(
            task_type=TASK_HOU_PROPOSAL_RETURNED,
            assigned_to=self.pc,
            payload__fyp_proposal_id=self.proposal1.pk,
        )
        item = _workflow_task_dashboard_item(task)
        self.assertEqual(item["fyp_display_title"], "Review returned FYP proposal")
        self.assertEqual(item["fyp_object_label"], f"Title {self.proposal1.pk}")
        self.assertIn("Computer Engineering", item["fyp_context_line"])
        self.assertEqual(item["fyp_requester_line"], "Returned by HoU · remarks available")
        merged = _merge_dashboard_my_tasks(self.pc)
        task_items = [
            i for i in merged if i.get("type") == "workflow" and i["task"].pk == task.pk
        ]
        self.assertEqual(len(task_items), 1)
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("dashboard_home"))
        self.assertContains(r, "Review returned FYP proposal")
        self.assertContains(r, f"Title {self.proposal1.pk}")
        my_tasks_html = r.content.decode().split("My Tasks", 1)[1].split("Tasks I Issued", 1)[0]
        self.assertNotIn(f"Final Year Projects #{task.workflow_id}", my_tasks_html)

    def test_returned_proposal_task_payload_includes_required_fields(self):
        self._return_proposal1(remarks="Needs clearer objectives.")
        task = Task.objects.get(
            task_type=TASK_HOU_PROPOSAL_RETURNED,
            assigned_to=self.pc,
            payload__fyp_proposal_id=self.proposal1.pk,
        )
        payload = task.payload or {}
        self.assertEqual(payload["fyp_proposal_id"], self.proposal1.pk)
        self.assertEqual(payload["proposal_title"], f"Title {self.proposal1.pk}")
        self.assertEqual(payload["hou_return_remarks"], "Needs clearer objectives.")
        self.assertEqual(payload["package_round"], 1)
        self.assertEqual(payload["returned_by_id"], self.hou.pk)
        self.assertTrue(payload.get("returned_by_name"))
        self.assertTrue(payload.get("returned_at"))

    def test_proposals_page_shows_returned_badge_and_remarks(self):
        self._return_proposal1(remarks="Revise scope and resubmit.")
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Returned by HoU")
        self.assertContains(r, "HoU remarks:")
        self.assertContains(r, "Revise scope and resubmit.")

    def test_returned_proposal_visible_after_deselected(self):
        self._return_proposal1()
        self.assertFalse(self.proposal1.selected_for_hou)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, f"Title {self.proposal1.pk}")
        self.assertContains(r, "Returned by HoU")

    def test_returned_proposal_hides_include_in_hou_package(self):
        self._return_proposal1()
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        content = r.content.decode()
        returned_anchor = content.index(f"Title {self.proposal1.pk}")
        next_card = content.find('<div class="card fyp-proposal-card">', returned_anchor + 1)
        returned_card = content[returned_anchor:next_card if next_card != -1 else len(content)]
        self.assertNotIn("Include in HoU package", returned_card)
        self.assertIn("Correction required before resubmission", returned_card)

    def test_lpc_sees_returned_status_read_only(self):
        self._return_proposal1(remarks="LPC read-only check.")
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Returned by HoU")
        self.assertNotContains(r, ">Review returned proposal</a>")
        self.assertNotContains(r, "Include in HoU package")

    def test_proposal_detail_shows_returned_by_at_and_remarks(self):
        self._return_proposal1(remarks="Detail remarks test.")
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._detail_url(self.proposal1))
        self.assertContains(r, "Returned by HoU")
        self.assertContains(r, "Returned by:")
        self.assertContains(r, "Returned at:")
        self.assertContains(r, "Detail remarks test.")

    def test_proposal_detail_shows_correction_required_message(self):
        self._return_proposal1()
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._detail_url(self.proposal1))
        self.assertContains(
            r,
            "This proposal must be corrected before it can be resubmitted to HoU.",
        )

    def test_package_summary_shows_decision_counts(self):
        self._submit_package(self.proposal1, self.proposal2)
        hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=self.proposal1, actor=self.hou
        )
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal2,
            actor=self.hou,
            remarks="Return second.",
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "1 approved · 1 returned · 0 pending")

    def test_partial_approval_does_not_imply_returned_is_approved(self):
        self._submit_package(self.proposal1, self.proposal2)
        hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=self.proposal1, actor=self.hou
        )
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal2,
            actor=self.hou,
            remarks="Not approved.",
        )
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_APPROVED)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Approved by HoU")
        self.assertContains(r, "1 returned proposal")
        self.assertFalse(hou_pkg.proposal_hou_approved(self.proposal2))
        self.assertTrue(hou_pkg.proposal_hou_returned(self.proposal2))

    def test_returned_proposal_still_blocks_student_assignment(self):
        self._return_proposal1()
        with self.assertRaises(ValueError):
            fyp_services.add_student_to_proposal_phase4(
                proposal=self.proposal1,
                user=self.pc,
                student_id="S9001",
                student_name="Blocked Student",
            )

    def test_proposals_page_shows_review_returned_action(self):
        self._return_proposal1()
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Review returned proposal")


class FYPHouPackageH2DRoutingTests(FYPHouPackageH2CReturnedProposalTests):
    def setUp(self):
        super().setUp()
        Task.objects.filter(
            payload__fyp_template_id=self.tpl.pk,
            task_type__in=(TASK_HOU_PROPOSAL_RETURNED, "FYP_COORDINATOR_PROPOSAL_DECISION"),
        ).delete()

    def _route_to_lpc(self, proposal=None, note="Please re-review."):
        from apps.final_year_projects import hou_return_routing_services as hou_route

        proposal = proposal or self.proposal1
        hou_route.route_hou_return_to_lpc_phase4(
            proposal=proposal,
            actor=self.pc,
            routing_note=note,
        )
        proposal.refresh_from_db()

    def _route_to_replacement(self, proposal=None, note="Submit a new proposal."):
        from apps.final_year_projects import hou_return_routing_services as hou_route

        proposal = proposal or self.proposal1
        return hou_route.route_hou_return_to_supervisor_replacement_phase4(
            proposal=proposal,
            actor=self.pc,
            routing_note=note,
        )

    def test_pc_sees_hou_return_routing_action_card(self):
        self._return_proposal1()
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._detail_url(self.proposal1))
        self.assertContains(r, "Action required after HoU return")
        self.assertContains(r, "Return to Level Project Coordinator")
        self.assertContains(r, "Request replacement proposal")

    def test_lpc_and_supervisor_do_not_see_routing_buttons(self):
        self._return_proposal1()
        c = Client()
        for user in (self.coord, self.sup):
            c.force_login(user)
            r = c.get(self._detail_url(self.proposal1))
            self.assertNotContains(r, "Action required after HoU return")
            self.assertNotContains(r, "Return to Level Project Coordinator")
            self.assertNotContains(r, "Request replacement proposal")

    def test_route_to_lpc_creates_coordinator_task(self):
        self._return_proposal1()
        self._route_to_lpc()
        task = Task.objects.get(
            task_type="FYP_COORDINATOR_PROPOSAL_DECISION",
            assigned_to=self.coord,
            payload__fyp_proposal_id=self.proposal1.pk,
            payload__hou_return_rereview=True,
        )
        self.assertEqual(task.title, "Review HoU-returned FYP proposal")
        self.assertEqual(task.payload.get("hou_return_remarks"), "Revise scope and resubmit.")
        self.assertEqual(task.payload.get("pc_routing_note"), "Please re-review.")

    def test_route_to_lpc_completes_pc_returned_task(self):
        self._return_proposal1()
        self._route_to_lpc()
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_HOU_PROPOSAL_RETURNED,
                status="TODO",
                payload__fyp_proposal_id=self.proposal1.pk,
            ).exists()
        )

    def test_lpc_sees_regular_decision_options_after_route(self):
        self._return_proposal1()
        self._route_to_lpc()
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._detail_url(self.proposal1))
        self.assertContains(r, "Your Level Project Coordinator decision")
        self.assertContains(r, "Recorded Level Project Coordinator decision")
        self.assertNotContains(r, "This proposal has moved to the HoU package stage and cannot be changed here")
        self.assertNotContains(r, "Correct Level Project Coordinator decision")

    def test_lpc_can_reapprove_hou_returned_proposal(self):
        self._return_proposal1()
        self._route_to_lpc()
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal1,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord,
        )
        self.proposal1.refresh_from_db()
        self.assertEqual(self.proposal1.status, FYPProposal.STATUS_COORDINATOR_APPROVED)

    def test_reapproved_proposal_can_be_included_again(self):
        self._return_proposal1()
        self._route_to_lpc()
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal1,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord,
        )
        self.proposal1.refresh_from_db()
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal1, user=self.pc, selected=True
        )
        self.proposal1.refresh_from_db()
        self.assertTrue(self.proposal1.selected_for_hou)

    def test_lpc_approve_with_modifications_follows_revision_flow(self):
        self._return_proposal1()
        self._route_to_lpc()
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal1,
            decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            decided_by=self.coord,
            remarks="Adjust objectives.",
        )
        self.proposal1.refresh_from_db()
        self.assertEqual(self.proposal1.status, FYPProposal.STATUS_REVISION_REQUESTED)

    def test_lpc_reject_follows_replacement_slot_flow(self):
        self._return_proposal1()
        self._route_to_lpc()
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal1,
            decision=CoordinatorProposalDecision.REJECTED,
            decided_by=self.coord,
            remarks="Not suitable.",
        )
        replacement = FYPProposal.objects.get(assignment=self.assignment1, slot=1)
        self.assertEqual(replacement.status, FYPProposal.STATUS_DRAFT)
        self.assertNotEqual(replacement.pk, self.proposal1.pk)

    def test_request_replacement_archives_and_creates_draft(self):
        self._return_proposal1()
        original_pk = self.proposal1.pk
        original_slot = self.proposal1.slot
        replacement = self._route_to_replacement()
        archived = FYPProposal.objects.get(pk=original_pk)
        self.assertGreaterEqual(archived.slot, 9000)
        self.assertEqual(replacement.slot, original_slot)
        self.assertEqual(replacement.status, FYPProposal.STATUS_DRAFT)

    def test_request_replacement_creates_supervisor_task(self):
        self._return_proposal1()
        replacement = self._route_to_replacement()
        self.assertTrue(
            Task.objects.filter(
                task_type="FYP_SUPERVISOR_PROPOSALS",
                status="TODO",
                assigned_to=self.sup,
                payload__replacement_proposal_id=replacement.pk,
            ).exists()
        )

    def test_request_replacement_completes_pc_returned_task(self):
        self._return_proposal1()
        self._route_to_replacement()
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_HOU_PROPOSAL_RETURNED,
                status="TODO",
                payload__fyp_proposal_id=self.proposal1.pk,
            ).exists()
        )

    def test_hou_returned_decision_remains_on_archived_proposal(self):
        self._return_proposal1()
        decision_id = hou_pkg.latest_hou_decision_for_proposal(self.proposal1).pk
        self._route_to_replacement()
        archived = FYPProposal.objects.get(pk=self.proposal1.pk)
        decision = hou_pkg.latest_hou_decision_for_proposal(archived)
        self.assertEqual(decision.pk, decision_id)
        self.assertEqual(decision.decision, FYPHoUProposalDecision.DECISION_RETURNED)

    def test_detail_avoids_duplicate_returned_by_hou_label(self):
        self._return_proposal1()
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._detail_url(self.proposal1))
        content = r.content.decode()
        self.assertEqual(content.count("Returned by HoU"), 1)

    def test_pc_sees_recorded_lpc_heading_not_your_decision(self):
        self._return_proposal1()
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._detail_url(self.proposal1))
        self.assertContains(r, "Recorded Level Project Coordinator decision")
        self.assertNotContains(r, ">Your decision</h2>")

    def test_cross_branch_user_denied_routing(self):
        self._return_proposal1()
        outsider = User.objects.create_user("h2d_out", "h2d_out@test.edu", "pass")
        _staff(
            outsider,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.SALALAH,
            role=self.role_pc,
        )
        c = Client()
        c.force_login(outsider)
        c.post(
            self._detail_url(self.proposal1),
            {"action": "route_hou_return_to_lpc", "routing_note": "nope"},
        )
        self.proposal1.refresh_from_db()
        self.assertIsNone(self.proposal1.hou_return_routed_at)

    def test_route_to_lpc_creates_audit_entry(self):
        from apps.workflows.models import AuditLog

        self._return_proposal1()
        self._route_to_lpc(note="Audit LPC route.")
        log = AuditLog.objects.filter(
            action="FYP_HOU_RETURN_ROUTED_TO_LPC",
            entity_type="FYPProposal",
            entity_id=str(self.proposal1.pk),
        ).first()
        self.assertIsNotNone(log)
        after = log.after or {}
        self.assertEqual(after.get("route"), "LPC")
        self.assertEqual(after.get("proposal_id"), self.proposal1.pk)
        self.assertNotIn("prompt", str(after).lower())

    def test_request_replacement_creates_audit_entry(self):
        from apps.workflows.models import AuditLog

        self._submit_package(self.proposal2)
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal2,
            actor=self.hou,
            remarks="Replace this one.",
        )
        replacement = self._route_to_replacement(proposal=self.proposal2, note="Need replacement.")
        log = AuditLog.objects.filter(
            action="FYP_HOU_RETURN_ROUTED_TO_SUPERVISOR_REPLACEMENT",
            entity_type="FYPProposal",
        ).latest("created_at")
        after = log.after or {}
        self.assertEqual(after.get("replacement_proposal_id"), replacement.pk)
        self.assertEqual(after.get("route"), "SUPERVISOR_REPLACEMENT")

    def test_returned_proposal_still_blocks_student_assignment_after_return(self):
        self._return_proposal1()
        with self.assertRaises(ValueError):
            fyp_services.add_student_to_proposal_phase4(
                proposal=self.proposal1,
                user=self.pc,
                student_id="S9002",
                student_name="Still Blocked",
            )

    def test_hou_returned_awaiting_pc_route_blocks_ai_request(self):
        self._return_proposal1()
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.pc, self.proposal1))

    def test_route_to_lpc_without_revision_blocks_ai_rerun(self):
        self._return_proposal1()
        self._route_to_lpc()
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.pc, self.proposal1))
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.coord, self.proposal1))
