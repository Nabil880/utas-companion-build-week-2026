"""FYP C3 — specialization proposals page with level-grouped card grid."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPTemplate,
    FYPTemplatePanelMember,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.tasks import TASK_COORDINATOR_DECISION, TASK_PANEL
from apps.workflows.models import Task
from apps.final_year_projects.specialization_dashboard import specialization_dashboard_title

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
FYP_FLAGS = {
    "FYP_ENABLE_SUPERVISOR_PROPOSALS": True,
    "FYP_ENABLE_ADVANCED_WORKFLOW": False,
    "FYP_ENABLE_PANEL_REVIEW": False,
    "FYP_ENABLE_AI_PROPOSAL_REVIEW": True,
    "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW": True,
    "FYP_AI_REVIEW_PROVIDER": "mock",
    "FYP_ENABLE_HOU_APPROVAL": True,
    "FYP_ENABLE_STUDENT_ASSIGNMENT": True,
}

FYP_PANEL_FLAGS = {
    **FYP_FLAGS,
    "FYP_ENABLE_PANEL_REVIEW": True,
    "FYP_ENABLE_AI_PROPOSAL_REVIEW": False,
    "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW": False,
}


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


def _joint_proposal_post(slots: int = 1):
    data = {}
    for i in range(1, slots + 1):
        prefix = f"s{i}"
        data[f"{prefix}-title"] = f"Proposal {i}"
        data[f"{prefix}-description"] = "Desc"
        data[f"{prefix}-objectives"] = "Obj"
        data[f"{prefix}-expected_outcomes"] = "Out"
        data[f"{prefix}-nature_of_project"] = "Design"
        data[f"{prefix}-software_used"] = "Python"
        data[f"{prefix}-idea_source"] = "Industry"
    data["submit_final"] = "1"
    return data


class _FYPSpecializationProposalsFixtures:
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("c3_pc", "c3_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c3_upc", "c3_upc@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c3_upc_s", "c3_upc_s@test.edu", "pass")
        cls.coord = User.objects.create_user("c3_coord", "c3_coord@test.edu", "pass")
        cls.coord_a = User.objects.create_user("c3_coord_a", "c3_coord_a@test.edu", "pass")
        cls.sup_b = User.objects.create_user("c3_sup_b", "c3_sup_b@test.edu", "pass")
        cls.sup_a = User.objects.create_user("c3_sup_a", "c3_sup_a@test.edu", "pass")
        cls.hou = User.objects.create_user("c3_hou", "c3_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("c3_hod", "c3_hod@test.edu", "pass")
        cls.pm_a1 = User.objects.create_user("c3_pm_a1", "c3_pm_a1@test.edu", "pass")
        cls.pm_a2 = User.objects.create_user("c3_pm_a2", "c3_pm_a2@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.upc_s, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.coord_a, cls.role_lec),
            (cls.sup_b, cls.role_lec),
            (cls.sup_a, cls.role_lec),
            (cls.hou, cls.role_hou),
            (cls.hod, cls.role_hod),
            (cls.pm_a1, cls.role_lec),
            (cls.pm_a2, cls.role_lec),
        ):
            branch = UtasBranch.SOHAR if u == cls.upc_s else UtasBranch.MUSCAT
            _staff(u, unit=unit, spec="Computer Engineering", branch=branch, role=role)
        cls.tpl = FYPTemplate.objects.create(
            unit=unit,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=cls.coord,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_A,
            user=cls.coord_a,
        )
        cls.assign_b = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup_b,
            assigned_by=cls.pc,
            required_proposal_count=2,
        )
        cls.assign_a = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_A,
            supervisor=cls.sup_a,
            assigned_by=cls.pc,
            required_proposal_count=1,
        )
        fyp_services.ensure_proposal_slots_for_assignment(cls.assign_b)
        fyp_services.ensure_proposal_slots_for_assignment(cls.assign_a)
        cls.draft_b = cls.assign_b.proposals.get(slot=1)
        cls.draft_b2 = cls.assign_b.proposals.get(slot=2)
        cls.submitted_a = cls.assign_a.proposals.get(slot=1)
        cls.submitted_a.title = "Smart Grid Monitor"
        cls.submitted_a.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
        cls.submitted_a.save()
        FYPTemplatePanelMember.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_A, user=cls.pm_a1
        )
        FYPTemplatePanelMember.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_A, user=cls.pm_a2
        )

    def setUp(self):
        self.tpl.refresh_from_db()
        if self.tpl.status != FYPTemplate.STATUS_OPEN:
            self.tpl.status = FYPTemplate.STATUS_OPEN
            self.tpl.save(update_fields=["status"])
        for pm_user in (self.pm_a1, self.pm_a2):
            FYPTemplatePanelMember.objects.get_or_create(
                template=self.tpl,
                level=ProjectCoordinatorLevel.BTECH_A,
                user=pm_user,
            )
        self.submitted_a.refresh_from_db()
        if self.submitted_a.status != FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR:
            self.submitted_a.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
            self.submitted_a.panel_review_round = 1
            self.submitted_a.save(update_fields=["status", "panel_review_round", "updated_at"])
            Task.objects.filter(payload__fyp_proposal_id=self.submitted_a.pk).delete()
            self.submitted_a.ai_reviews.all().delete()
            self.submitted_a.coordinator_reviews.all().delete()

    def _proposals_url(self):
        return reverse(
            "final_year_projects:specialization_proposals",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def _supervisors_url(self):
        return reverse(
            "final_year_projects:specialization_supervisor_manage",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def _detail_url(self, proposal=None):
        proposal = proposal or self.submitted_a
        return reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[self.cycle.pk, self.tpl.pk, proposal.pk],
        )

    def _request_ai_url(self, proposal=None):
        proposal = proposal or self.submitted_a
        return reverse("final_year_projects:request_ai_proposal_review", args=[proposal.pk])


@override_settings(**FYP_FLAGS)
class FYPSpecializationProposalsC3Tests(_FYPSpecializationProposalsFixtures, TestCase):

    def test_page_loads_with_title_and_breadcrumb(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertEqual(r.status_code, 200)
        expected = f"{specialization_dashboard_title(self.tpl)} — Proposals"
        self.assertContains(r, expected)
        self.assertContains(r, "FYP home")
        self.assertContains(r, "Specialization Dashboard")

    def test_grouped_by_level_with_coordinator_name(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "B.Tech.B")
        self.assertContains(r, "B.Tech.A")
        self.assertContains(r, "Level Project Coordinator: C3 Coord")
        self.assertContains(r, "Advanced Diploma")
        self.assertContains(r, "No proposal requests assigned for this level")

    def test_summary_metrics(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "proposal requests")
        self.assertContains(r, "awaiting supervisor")
        self.assertContains(r, "approved by HoU")

    def test_unsubmitted_card_shows_ai_not_requested(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Untitled — awaiting supervisor submission")
        self.assertContains(r, "AI-assisted review: Not requested")
        self.assertNotContains(r, "AI review: Not enabled")
        self.assertContains(r, "Awaiting supervisor")

    def test_submitted_proposal_shows_request_ai_on_proposals_page(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Request AI-assisted review")
        self.assertContains(r, self._request_ai_url())
        self.assertNotContains(r, "Send to panel")

    def test_pc_can_request_ai_from_cycle_first_detail(self):
        c = Client()
        c.force_login(self.pc)
        r = c.post(self._request_ai_url())
        self.assertEqual(r.status_code, 302)
        self.submitted_a.refresh_from_db()
        self.assertEqual(self.submitted_a.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION)
        follow = c.get(self._detail_url())
        self.assertContains(follow, "AI Proposal Review: Ready")

    def test_request_ai_creates_coordinator_decision_task(self):
        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_COORDINATOR_DECISION,
                assigned_to=self.coord_a,
                status="TODO",
                payload__fyp_proposal_id=self.submitted_a.pk,
            ).exists()
        )

    def test_level_pc_sees_decision_form_after_ai(self):
        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        c.force_login(self.coord_a)
        r = c.get(self._detail_url())
        self.assertContains(r, "Your Level Project Coordinator decision")

    def test_level_pc_can_approve_via_detail_form(self):
        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        c.force_login(self.coord_a)
        r = c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": CoordinatorProposalDecision.APPROVED,
                "remarks": "",
                "approved_title": "",
            },
        )
        self.assertEqual(r.status_code, 302)
        self.submitted_a.refresh_from_db()
        self.assertEqual(self.submitted_a.status, FYPProposal.STATUS_COORDINATOR_APPROVED)

    def test_pc_cannot_submit_level_pc_decision(self):
        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertNotContains(r, "Your Level Project Coordinator decision")

    def test_supervisor_cannot_request_ai_review(self):
        c = Client()
        c.force_login(self.sup_a)
        r = c.post(self._request_ai_url())
        # Policy denial redirects to proposal detail with an error message (not raw 403).
        self.assertEqual(r.status_code, 302)
        self.submitted_a.refresh_from_db()
        self.assertNotEqual(
            self.submitted_a.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION
        )

    def test_cross_branch_pc_cannot_request_ai_review(self):
        c = Client()
        c.force_login(self.upc_s)
        r = c.post(self._request_ai_url())
        self.assertEqual(r.status_code, 403)

    def test_drafts_do_not_block_ai_request_on_submitted_proposal(self):
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(self.draft_b.status, FYPProposal.STATUS_DRAFT)
        r = c.post(self._request_ai_url())
        self.assertEqual(r.status_code, 302)
        self.submitted_a.refresh_from_db()
        self.assertEqual(self.submitted_a.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION)
        self.draft_b.refresh_from_db()
        self.assertEqual(self.draft_b.status, FYPProposal.STATUS_DRAFT)

    def test_panel_send_not_shown_when_ai_path_active(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._detail_url())
        self.assertNotContains(r, "Send to panel")

    def test_ai_path_no_panel_blocker_copy_on_submitted(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertNotContains(r, "sending proposals to panel")
        self.assertNotContains(r, "Send to panel")
        detail = c.get(self._detail_url())
        self.assertNotContains(detail, "sending proposals to panel")

    def test_draft_template_allows_request_ai_without_open_step(self):
        self.tpl.status = FYPTemplate.STATUS_DRAFT
        self.tpl.save(update_fields=["status"])
        c = Client()
        c.force_login(self.pc)
        proposals = c.get(self._proposals_url())
        self.assertContains(proposals, "Request AI-assisted review")
        self.assertNotContains(proposals, "Open template")
        self.assertNotContains(proposals, "Open the FYP template")
        self.assertNotContains(proposals, "sending proposals to panel")
        detail = c.get(self._detail_url())
        self.assertContains(detail, "Request AI-assisted review")
        self.assertNotContains(detail, "Open template")
        self.assertNotContains(detail, "Open the FYP template")

    def test_pc_can_request_ai_while_template_is_draft(self):
        self.tpl.status = FYPTemplate.STATUS_DRAFT
        self.tpl.save(update_fields=["status"])
        c = Client()
        c.force_login(self.pc)
        r = c.post(self._request_ai_url())
        self.assertEqual(r.status_code, 302)
        self.submitted_a.refresh_from_db()
        self.assertEqual(self.submitted_a.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION)

    def test_lpc_decision_form_after_ai_when_template_is_draft(self):
        self.tpl.status = FYPTemplate.STATUS_DRAFT
        self.tpl.save(update_fields=["status"])
        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        c.force_login(self.coord_a)
        r = c.get(self._detail_url())
        self.assertContains(r, "Your Level Project Coordinator decision")

    def test_review_workflow_disabled_message_when_no_paths_enabled(self):
        c = Client()
        c.force_login(self.pc)
        with override_settings(
            FYP_ENABLE_PANEL_REVIEW=False,
            FYP_ENABLE_AI_PROPOSAL_REVIEW=False,
            FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=False,
        ):
            r = c.get(self._proposals_url())
        self.assertContains(r, "Review workflow is not enabled for this cycle.")
        self.assertNotContains(r, "AI review: Not enabled")

    def test_submitted_card_shows_title(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Smart Grid Monitor")

    def test_supervisor_sees_only_own_cards(self):
        c = Client()
        c.force_login(self.sup_b)
        r = c.get(self._proposals_url())
        self.assertContains(r, "B.Tech.B")
        self.assertNotContains(r, "Smart Grid Monitor")
        self.assertNotContains(r, "B.Tech.A")

    def test_level_coordinator_sees_assigned_level_only(self):
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._proposals_url())
        self.assertContains(r, "B.Tech.B")
        self.assertNotContains(r, "Smart Grid Monitor")
        self.assertNotContains(r, "B.Tech.A")

    def test_pc_sees_assign_button(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Assign proposal requests")
        self.assertContains(r, self._supervisors_url())
        self.assertNotContains(
            r, reverse("final_year_projects:supervisor_manage", args=[self.tpl.pk])
        )

    def test_cycle_first_supervisor_manage_renders_page(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._supervisors_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Supervisor assignments")
        self.assertContains(r, "B.Tech.B")
        self.assertContains(r, "Back to proposals")
        self.assertContains(r, self._proposals_url())

    def test_cycle_template_mismatch_returns_404(self):
        c = Client()
        c.force_login(self.pc)
        wrong_cycle_pk = self.cycle.pk + 9999
        r = c.get(
            reverse(
                "final_year_projects:specialization_supervisor_manage",
                args=[wrong_cycle_pk, self.tpl.pk],
            )
        )
        self.assertEqual(r.status_code, 404)

    def test_legacy_supervisor_route_still_works_for_cycle_linked_template(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("final_year_projects:supervisor_manage", args=[self.tpl.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Supervisor assignments")

    def test_supervisor_manage_back_to_proposals_when_cycle_linked(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._supervisors_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Back to proposals")
        self.assertContains(r, self._proposals_url())
        self.assertNotContains(r, "Back to template")

    def test_supervisor_remove_still_works_from_cycle_first_manage_page(self):
        c = Client()
        c.force_login(self.pc)
        self.assertTrue(FYPSupervisorAssignment.objects.filter(pk=self.assign_b.pk).exists())
        r = c.post(
            reverse("final_year_projects:remove_supervisor", args=[self.tpl.pk]),
            {"supervisor_id": self.sup_b.pk, "return_to": "manage"},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, self._supervisors_url())
        self.assertFalse(FYPSupervisorAssignment.objects.filter(pk=self.assign_b.pk).exists())

    def test_level_pc_sees_assign_for_assigned_level_only(self):
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Assign proposal requests")
        self.assertContains(r, self._supervisors_url())
        self.assertEqual(c.get(self._supervisors_url()).status_code, 200)
        denied = c.post(
            reverse("final_year_projects:assign_supervisor", args=[self.tpl.pk]),
            {
                "level": ProjectCoordinatorLevel.BTECH_A,
                "supervisor_id": self.sup_a.pk,
            },
        )
        self.assertEqual(denied.status_code, 403)

    def test_level_coordinator_url_unchanged(self):
        c = Client()
        c.force_login(self.pc)
        url = reverse(
            "final_year_projects:specialization_level_coordinators",
            args=[self.cycle.pk, self.tpl.pk],
        )
        self.assertEqual(c.get(url).status_code, 200)

    def test_hou_read_only_no_assign_button(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._proposals_url())
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Assign proposal requests")
        self.assertContains(r, "View")

    def test_hod_sees_monitoring_scope_proposals(self):
        c = Client()
        c.force_login(self.hod)
        r = c.get(self._proposals_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Smart Grid Monitor")

    def test_cross_branch_denied(self):
        c = Client()
        c.force_login(self.upc_s)
        r = c.get(self._proposals_url())
        self.assertEqual(r.status_code, 403)

    def test_supervisor_fill_action_for_own_draft(self):
        c = Client()
        c.force_login(self.sup_b)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Fill proposal")
        self.assertContains(
            r, reverse("final_year_projects:supervisor_proposals", args=[self.assign_b.pk])
        )

    def test_unrelated_supervisor_cannot_open_proposal_form(self):
        c = Client()
        c.force_login(self.sup_a)
        r = c.get(reverse("final_year_projects:supervisor_proposals", args=[self.assign_b.pk]))
        self.assertEqual(r.status_code, 403)

    def test_supervisor_joint_submit_still_works(self):
        c = Client()
        c.force_login(self.sup_b)
        data = _joint_proposal_post(slots=2)
        r = c.post(
            reverse("final_year_projects:supervisor_proposals", args=[self.assign_b.pk]),
            data,
        )
        self.assertEqual(r.status_code, 302)
        self.draft_b.refresh_from_db()
        self.assertEqual(self.draft_b.status, FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR)

    def test_supervisor_submit_redirects_to_cycle_first_not_legacy_template(self):
        c = Client()
        c.force_login(self.sup_b)
        data = _joint_proposal_post(slots=2)
        r = c.post(
            reverse("final_year_projects:supervisor_proposals", args=[self.assign_b.pk]),
            data,
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(
            r.url,
            reverse(
                "final_year_projects:specialization_proposals",
                args=[self.cycle.pk, self.tpl.pk],
            ),
        )
        follow = c.get(r.url)
        self.assertEqual(follow.status_code, 200)
        self.assertNotContains(follow, "Panel review")
        self.assertNotContains(follow, "All templates")
        self.assertNotContains(follow, "Include in HoU package on panel-approved proposals")
        self.assertNotContains(follow, "Open template")

    def test_proposal_detail_read_only_for_pc(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(
            reverse(
                "final_year_projects:specialization_proposal_detail",
                args=[self.cycle.pk, self.tpl.pk, self.submitted_a.pk],
            )
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Smart Grid Monitor")
        self.assertNotContains(r, 'name="submit_joint"')

    def test_hou_approved_workspace_link(self):
        from tests.fyp_workspace_test_helpers import (
            add_student_for_workspace_fixture,
            hou_approve_proposal_for_student_assignment,
        )

        self.submitted_a.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        self.submitted_a.save(update_fields=["status", "updated_at"])
        hou_approve_proposal_for_student_assignment(
            proposal=self.submitted_a, pc=self.pc, hou=self.hou
        )
        add_student_for_workspace_fixture(
            proposal=self.submitted_a,
            actor=self.sup_a,
            student_id="S100",
            student_name="Student A",
            finalize_workspace=False,
        )
        # PC sees finalize-readonly; supervisor sees Manage students (draft, no workspace yet).
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Finalize student group and open workspace")
        c2 = Client()
        c2.force_login(self.sup_a)
        r2 = c2.get(self._proposals_url())
        self.assertContains(r2, "Manage students")

    def test_pc_can_remove_last_empty_proposal_request(self):
        c = Client()
        c.force_login(self.pc)
        r = c.post(
            reverse(
                "final_year_projects:specialization_proposal_delete_empty",
                args=[self.cycle.pk, self.tpl.pk, self.draft_b2.pk],
            )
        )
        self.assertEqual(r.status_code, 302)
        self.assign_b.refresh_from_db()
        self.assertEqual(self.assign_b.required_proposal_count, 1)


@override_settings(**FYP_PANEL_FLAGS)
class FYPSpecializationProposalsPanelH1BTests(_FYPSpecializationProposalsFixtures, TestCase):
    """Legacy panel send-to-panel on cycle-first pages (panel flag only)."""

    def test_submitted_proposal_shows_send_to_panel(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Send to panel")
        self.assertContains(
            r, reverse("final_year_projects:send_proposal_to_panel", args=[self.submitted_a.pk])
        )
        self.assertContains(r, "Review: Ready to send to panel")

    def test_pc_can_post_send_to_panel_from_proposals_page(self):
        c = Client()
        c.force_login(self.pc)
        r = c.post(
            reverse("final_year_projects:send_proposal_to_panel", args=[self.submitted_a.pk])
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, self._proposals_url())
        self.submitted_a.refresh_from_db()
        self.assertEqual(self.submitted_a.status, FYPProposal.STATUS_PANEL_REVIEW_PENDING)
        n = Task.objects.filter(
            task_type=TASK_PANEL,
            assigned_to_id__in=(self.pm_a1.pk, self.pm_a2.pk),
            status="TODO",
            payload__fyp_proposal_id=self.submitted_a.pk,
        ).count()
        self.assertEqual(n, 2)

    def test_draft_proposal_does_not_show_send_to_panel(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertNotContains(
            r, reverse("final_year_projects:send_proposal_to_panel", args=[self.draft_b.pk])
        )

    def test_awaiting_supervisor_proposal_does_not_show_send_to_panel(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Awaiting supervisor")
        send_urls = [
            reverse("final_year_projects:send_proposal_to_panel", args=[self.draft_b.pk]),
            reverse("final_year_projects:send_proposal_to_panel", args=[self.draft_b2.pk]),
        ]
        for url in send_urls:
            self.assertNotContains(r, url)

    def test_other_drafts_do_not_block_sending_submitted_proposal(self):
        c = Client()
        c.force_login(self.pc)
        self.assertEqual(self.draft_b.status, FYPProposal.STATUS_DRAFT)
        r = c.post(
            reverse("final_year_projects:send_proposal_to_panel", args=[self.submitted_a.pk])
        )
        self.assertEqual(r.status_code, 302)
        self.submitted_a.refresh_from_db()
        self.assertEqual(self.submitted_a.status, FYPProposal.STATUS_PANEL_REVIEW_PENDING)
        self.draft_b.refresh_from_db()
        self.assertEqual(self.draft_b.status, FYPProposal.STATUS_DRAFT)

    def test_cross_branch_pc_cannot_send_proposal_to_panel(self):
        c = Client()
        c.force_login(self.upc_s)
        r = c.post(
            reverse("final_year_projects:send_proposal_to_panel", args=[self.submitted_a.pk])
        )
        self.assertEqual(r.status_code, 403)
        self.submitted_a.refresh_from_db()
        self.assertEqual(self.submitted_a.status, FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR)

    def test_missing_panel_members_shows_helper_without_send_button(self):
        FYPTemplatePanelMember.objects.filter(template=self.tpl).delete()
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Panel members are not assigned for this level.")
        self.assertNotContains(r, "Send to panel")

    def test_template_not_open_shows_helper_without_send_button(self):
        self.tpl.status = FYPTemplate.STATUS_DRAFT
        self.tpl.save(update_fields=["status"])
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Open the FYP template before sending proposals to panel.")
        self.assertNotContains(r, "Send to panel")
