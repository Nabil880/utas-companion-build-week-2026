"""FYP-DASHBOARD-PROGRESS-H1 — active proposal metrics and honest progress."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import metrics as fyp_metrics
from apps.final_year_projects import proposal_metrics as prop_metrics
from apps.final_year_projects import proposals_display
from apps.final_year_projects import workspace_services
from apps.final_year_projects.models import (
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    FYPHoUProposalDecision,
    FYPTemplate,
    FYPProposal,
    FYPProposalAIReview,
    FYPProposalAIReviewStatus,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from tests.fyp_workspace_test_helpers import add_student_for_workspace_fixture

_H1_FLAGS = dict(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_AI_PROPOSAL_REVIEW=True,
    FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=True,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
    FYP_ENABLE_HOU_APPROVAL=True,
)


def _staff(user, *, role):
    StaffProfile.objects.create(
        user=user,
        name=user.username,
        email=user.email,
        unit="H1 Metrics Unit",
        specialization="Computer Engineering",
        branch=UtasBranch.MUSCAT,
        role=role,
    )


@override_settings(**_H1_FLAGS)
class FYPDashboardProgressH1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("h1_met_pc", "h1_met_pc@test.edu", "pass")
        cls.sup1 = User.objects.create_user("h1_sup1", "h1_sup1@test.edu", "pass")
        cls.sup2 = User.objects.create_user("h1_sup2", "h1_sup2@test.edu", "pass")
        cls.sup3 = User.objects.create_user("h1_sup3", "h1_sup3@test.edu", "pass")
        cls.sup4 = User.objects.create_user("h1_sup4", "h1_sup4@test.edu", "pass")
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.sup1, cls.role_lec),
            (cls.sup2, cls.role_lec),
            (cls.sup3, cls.role_lec),
            (cls.sup4, cls.role_lec),
        ):
            _staff(u, role=role)
        cls.tpl = FYPTemplate.objects.create(
            unit="H1 Metrics Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2027-28",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle

    def _assignment(self, supervisor, *, slot_seed: int):
        assignment = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=supervisor,
            assigned_by=self.pc,
            required_proposal_count=1,
        )
        return assignment

    def _hou_approve(self, proposal):
        FYPHoUProposalDecision.objects.create(
            proposal=proposal,
            template=self.tpl,
            package_round=1,
            decision=FYPHoUProposalDecision.DECISION_APPROVED,
            decided_by=self.pc,
            decided_at=timezone.now(),
        )

    def _hou_return(self, proposal):
        FYPHoUProposalDecision.objects.create(
            proposal=proposal,
            template=self.tpl,
            package_round=1,
            decision=FYPHoUProposalDecision.DECISION_RETURNED,
            remarks="Return",
            decided_by=self.pc,
            decided_at=timezone.now(),
        )

    def test_archived_proposal_excluded_from_active_counts(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        active = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Active",
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )
        FYPProposal.objects.create(
            assignment=assignment,
            slot=FYP_ARCHIVED_PROPOSAL_SLOT_BASE + 99,
            title="Archived rejected",
            status=FYPProposal.STATUS_COORDINATOR_REJECTED,
        )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["active_proposal_requests"], 1)
        self.assertEqual(active.pk, prop_metrics.active_proposal_requests_list(self.tpl)[0].pk)

    def test_replacement_history_excluded_from_in_review_count(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        FYPProposal.objects.create(
            assignment=assignment,
            slot=FYP_ARCHIVED_PROPOSAL_SLOT_BASE + 50,
            title="Old rejected",
            status=FYPProposal.STATUS_COORDINATOR_REJECTED,
        )
        FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Replacement draft",
            status=FYPProposal.STATUS_DRAFT,
        )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["active_proposal_requests"], 1)
        self.assertEqual(metrics["in_proposal_review"], 0)

    def test_active_count_matches_visible_proposal_cards(self):
        for idx, sup in enumerate((self.sup1, self.sup2, self.sup3, self.sup4), start=1):
            assignment = self._assignment(sup, slot_seed=idx)
            FYPProposal.objects.create(
                assignment=assignment,
                slot=1,
                title=f"Proposal {idx}",
                status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
            )
        ctx = proposals_display.build_proposals_page_context(
            user=self.pc,
            cycle=self.cycle,
            template=self.tpl,
        )
        card_count = sum(section["proposal_count"] for section in ctx["level_sections"])
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["active_proposal_requests"], 4)
        self.assertEqual(card_count, 4)
        self.assertEqual(ctx["summary"]["total_requests"], 4)

    def test_hou_approved_uses_per_proposal_decision_not_template_flag_only(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Approved path",
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
        self.tpl.save(update_fields=["hou_package_state"])
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["approved_by_hou"], 0)
        self._hou_approve(proposal)
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["approved_by_hou"], 1)

    def test_hou_returned_not_counted_as_hou_approved(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Returned",
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        self._hou_return(proposal)
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["approved_by_hou"], 0)
        self.assertEqual(metrics["returned_by_hou"], 1)

    def test_ai_guidance_ready_scoped_to_active_proposals(self):
        a1 = self._assignment(self.sup1, slot_seed=1)
        active = FYPProposal.objects.create(
            assignment=a1,
            slot=1,
            title="With AI",
            status=FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION,
        )
        FYPProposalAIReview.objects.create(
            proposal=active,
            status=FYPProposalAIReviewStatus.COMPLETED,
            requested_by=self.pc,
        )
        a2 = self._assignment(self.sup2, slot_seed=2)
        archived = FYPProposal.objects.create(
            assignment=a2,
            slot=FYP_ARCHIVED_PROPOSAL_SLOT_BASE + 1,
            title="Archived AI",
            status=FYPProposal.STATUS_COORDINATOR_REJECTED,
        )
        FYPProposalAIReview.objects.create(
            proposal=archived,
            status=FYPProposalAIReviewStatus.COMPLETED,
            requested_by=self.pc,
        )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["ai_review_ready"], 1)

    def test_live_like_scenario_progress_under_twenty_percent(self):
        specs = (
            (self.sup1, "Smart E-Cart", FYPProposal.STATUS_COORDINATOR_APPROVED, True, True),
            (self.sup2, "Smart Campus", FYPProposal.STATUS_REVISION_REQUESTED, False, False),
            (self.sup3, "Smart Traffic Light", FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR, False, False),
            (self.sup4, "Online Library", FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION, False, True),
        )
        for sup, title, status, hou, ai in specs:
            assignment = self._assignment(sup, slot_seed=hash(title) % 1000)
            proposal = FYPProposal.objects.create(
                assignment=assignment,
                slot=1,
                title=title,
                status=status,
                selected_for_hou=hou,
            )
            if ai:
                FYPProposalAIReview.objects.create(
                    proposal=proposal,
                    status=FYPProposalAIReviewStatus.COMPLETED,
                    requested_by=self.pc,
                )
            if hou:
                self._hou_approve(proposal)
        first_assignment = FYPSupervisorAssignment.objects.get(template=self.tpl, supervisor=self.sup1)
        FYPProposal.objects.create(
            assignment=first_assignment,
            slot=FYP_ARCHIVED_PROPOSAL_SLOT_BASE + 500,
            title="Old Online Library",
            status=FYPProposal.STATUS_COORDINATOR_REJECTED,
        )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["active_proposal_requests"], 4)
        self.assertEqual(metrics["approved_by_hou"], 1)
        self.assertEqual(metrics["active_workspaces"], 0)
        self.assertLess(metrics["progress_percent"], 20)
        self.assertEqual(metrics["project_setup_progress"], 0)
        self.assertEqual(metrics["assessment_progress"], 0)

    @override_settings(**_H1_FLAGS)
    def test_progress_increases_after_student_assignment(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="HoU approved",
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        self._hou_approve(proposal)
        before = fyp_metrics.build_specialization_metrics(self.tpl)["project_setup_progress"]
        add_student_for_workspace_fixture(
            proposal=proposal,
            actor=self.sup1,
            student_id="S9001",
            student_name="Student A",
            finalize_workspace=False,
        )
        after = fyp_metrics.build_specialization_metrics(self.tpl)["project_setup_progress"]
        self.assertEqual(before, 0)
        self.assertGreaterEqual(after, 50)

    @override_settings(**_H1_FLAGS)
    def test_progress_increases_after_workspace_creation(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="HoU approved",
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        self._hou_approve(proposal)
        add_student_for_workspace_fixture(
            proposal=proposal,
            actor=self.sup1,
            student_id="S9002",
            student_name="Student B",
        )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["active_workspaces"], 1)
        self.assertEqual(metrics["project_setup_progress"], 100)

    def test_project_setup_zero_before_student_assignment(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="HoU only",
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        self._hou_approve(proposal)
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["project_setup_progress"], 0)
        self.assertEqual(metrics["project_setup_label"], "Awaiting student assignment")

    def test_assessment_not_started_without_workspace(self):
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["assessment_progress"], 0)
        self.assertEqual(metrics["assessment_progress_label"], "Not started")

    def test_dashboard_and_proposals_page_share_denominator(self):
        for idx, sup in enumerate((self.sup1, self.sup2), start=1):
            assignment = self._assignment(sup, slot_seed=idx)
            FYPProposal.objects.create(
                assignment=assignment,
                slot=1,
                title=f"P{idx}",
                status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
            )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        ctx = proposals_display.build_proposals_page_context(
            user=self.pc,
            cycle=self.cycle,
            template=self.tpl,
        )
        self.assertEqual(metrics["active_proposal_requests"], ctx["summary"]["total_requests"])

    def test_cycle_rollup_uses_new_overall_progress(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Submitted",
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )
        rollup = fyp_metrics.build_cycle_rollup_metrics(self.cycle, [self.tpl])
        self.assertEqual(
            rollup["progress_percent"],
            fyp_metrics.compute_specialization_progress(self.tpl),
        )

    def test_ensure_workspace_alone_increases_setup_when_students_exist(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Ready",
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        self._hou_approve(proposal)
        add_student_for_workspace_fixture(
            proposal=proposal,
            actor=self.sup1,
            student_id="S9003",
            student_name="Student C",
        )
        proposal.refresh_from_db()
        workspace_services.ensure_project_workspace_for_proposal(proposal, created_by=self.pc)
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["project_setup_progress"], 100)


@override_settings(**_H1_FLAGS)
class FYPDashboardUIH1BTests(FYPDashboardProgressH1Tests):
    def _dashboard_url(self):
        from django.urls import reverse

        return reverse(
            "final_year_projects:specialization_dashboard",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def test_dashboard_renders_single_overall_progress_meter(self):
        from django.test import Client

        c = Client()
        c.force_login(self.pc)
        r = c.get(self._dashboard_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Overall cycle progress")
        self.assertNotContains(r, "Proposal review progress")
        self.assertNotContains(r, "Project setup progress")
        self.assertNotContains(r, "Assessment progress")

    def test_dashboard_shows_lifecycle_stage_metrics(self):
        from django.test import Client

        c = Client()
        c.force_login(self.pc)
        r = c.get(self._dashboard_url())
        self.assertContains(r, "Proposal requests")
        self.assertContains(r, "Submitted proposals")
        self.assertContains(r, "Approved proposals")
        self.assertContains(r, "Active workspaces")
        self.assertContains(r, "Interim assessment")
        self.assertContains(r, "Logbook assessment")
        self.assertContains(r, "Supervisor assessment")
        self.assertContains(r, "Final assessment")

    def test_dashboard_hides_intermediate_workflow_metric_cards(self):
        from django.test import Client

        assignment = self._assignment(self.sup1, slot_seed=1)
        FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Awaiting LPC",
            status=FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION,
        )
        FYPProposalAIReview.objects.create(
            proposal=FYPProposal.objects.get(assignment=assignment, slot=1),
            status=FYPProposalAIReviewStatus.COMPLETED,
            requested_by=self.pc,
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._dashboard_url())
        self.assertNotContains(r, "Awaiting LPC decision")
        self.assertNotContains(r, "Revision requested")
        self.assertNotContains(r, "Review guidance ready")
        self.assertNotContains(r, "Correction requests")
        self.assertNotContains(r, "Approved by LPC")
        self.assertNotContains(r, "HoU approved")

    def test_stage_metrics_use_hou_approval_for_approved_proposals(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="HoU approved",
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
        self.tpl.save(update_fields=["hou_package_state"])
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["stage_metrics"]["approved_proposals"], 0)
        self._hou_approve(proposal)
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["stage_metrics"]["approved_proposals"], 1)

    def test_stage_assessment_metrics_not_started_without_workspaces(self):
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["stage_metrics"]["interim_assessment"], "Not started")
        self.assertEqual(metrics["stage_metrics"]["logbook_assessment"], "Not started")
        self.assertEqual(metrics["stage_metrics"]["supervisor_assessment"], "Not started")
        self.assertEqual(metrics["stage_metrics"]["final_assessment"], "Not started")

    def test_stage_submitted_proposals_excludes_archived_rows(self):
        assignment = self._assignment(self.sup1, slot_seed=1)
        FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Active submitted",
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )
        FYPProposal.objects.create(
            assignment=assignment,
            slot=FYP_ARCHIVED_PROPOSAL_SLOT_BASE + 1,
            title="Archived",
            status=FYPProposal.STATUS_COORDINATOR_REJECTED,
        )
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["stage_metrics"]["submitted_proposals"], 1)
        self.assertEqual(metrics["stage_metrics"]["proposal_requests"], 1)

    def test_overall_progress_unchanged_from_h1_formula(self):
        from apps.final_year_projects import proposal_metrics as prop_metrics

        assignment = self._assignment(self.sup1, slot_seed=1)
        proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="HoU only",
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        self._hou_approve(proposal)
        snapshot = prop_metrics.build_progress_snapshot(self.tpl)
        metrics = fyp_metrics.build_specialization_metrics(self.tpl)
        self.assertEqual(metrics["progress_percent"], snapshot["progress_percent"])
        self.assertEqual(metrics["proposal_review_progress"], snapshot["proposal_review_progress"])
        self.assertEqual(metrics["project_setup_progress"], snapshot["project_setup_progress"])
        self.assertEqual(metrics["assessment_progress"], snapshot["assessment_progress"])
        self.assertEqual(metrics["stage_metrics"]["active_workspaces"], 0)
        self.assertEqual(metrics["project_setup_progress"], 0)
        self.assertEqual(metrics["assessment_progress"], 0)
        self.assertGreater(metrics["proposal_review_progress"], 0)
