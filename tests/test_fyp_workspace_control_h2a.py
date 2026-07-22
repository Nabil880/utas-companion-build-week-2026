"""FYP-WORKSPACE-CONTROL-H2A — compact workspace control page."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import assessment_plan_services as plan_services
from apps.final_year_projects import hou_package_services as hou_pkg
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import workspace_detail_display as ws_display
from apps.final_year_projects.models import (
    FYPProposal,
    FYPHoUProposalDecision,
    FYPProjectWorkspace,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)

EECE_UNIT = "Electrical, Electronics & Computer Engineering"

FYP_FLAGS = {
    "FYP_ENABLE_SUPERVISOR_PROPOSALS": True,
    "FYP_ENABLE_PANEL_REVIEW": False,
    "FYP_ENABLE_AI_PROPOSAL_REVIEW": True,
    "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW": True,
    "FYP_ENABLE_HOU_APPROVAL": True,
    "FYP_ENABLE_STUDENT_ASSIGNMENT": True,
    "FYP_ENABLE_DOCX_EXPORT": True,
}

LONG_HUB_COPY = (
    "Official supervisor mark list structure",
    "Panel-based interim presentation",
    "Panel-based final presentation/poster",
    "will be available after supervisor assessment is finalized",
    "will be available after interim marks are finalized",
    "will be available after final presentation marks are finalized",
    "will be available after Reviewer 2 finalizes",
)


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


def _complete_plan_for_submit(plan, user):
    weights = [5, 40, 10, 30, 15]
    for idx, item in enumerate(plan.items.order_by("sort_order", "pk")):
        plan_services.update_assessment_plan_item(
            item=item,
            user=user,
            title=(item.title or "").strip() or f"Task {idx + 1}",
            description=(item.description or "").strip() or "Configured task description.",
            weight=weights[idx] if item.weight is None else weights[idx],
            due_date=date.today() + timedelta(days=20 + idx),
        )


def _confirm_ready_plan(plan, user):
    _complete_plan_for_submit(plan, user)
    plan_services.confirm_assessment_plan(plan=plan, user=user)


@override_settings(**FYP_FLAGS)
class FYPWorkspaceControlH2ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("h2a_pc", "h2a_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("h2a_upc", "h2a_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("h2a_coord", "h2a_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("h2a_sup", "h2a_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("h2a_hou", "h2a_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("h2a_upc_s", "h2a_upc_s@test.edu", "pass")
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.sup, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            _staff(u, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        _staff(
            cls.upc_s,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_upc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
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
        cls.assign = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
            required_proposal_count=1,
        )
        fyp_services.ensure_proposal_slots_for_assignment(cls.assign)
        cls.proposal = cls.assign.proposals.get(slot=1)
        cls.proposal.title = "H2A Control Page Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=self.proposal, actor=self.hou
        )
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal,
            user=self.sup,
            student_id="H2A-1",
            student_name="Student Alpha",
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal, actor=self.sup
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _confirm_ready_plan(plan, self.upc)

    def _detail_url(self):
        return reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])

    def _get(self, user):
        client = Client()
        client.force_login(user)
        return client.get(self._detail_url())

    def test_compact_project_overview_renders(self):
        response = self._get(self.pc)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Project overview")
        self.assertContains(response, "H2A Control Page Project")
        self.assertContains(response, "Computer Engineering")
        self.assertContains(response, "Student Alpha")

    def test_next_actions_card_renders(self):
        response = self._get(self.sup)
        self.assertContains(response, "Next actions")

    def test_next_actions_max_three_primary(self):
        ctx = ws_display.build_project_workspace_detail_context(
            user=self.sup, workspace=self.workspace
        )
        self.assertLessEqual(len(ctx["workspace_control"]["next_actions"]["primary_actions"]), 3)

    def test_student_group_summary_appears(self):
        response = self._get(self.pc)
        self.assertContains(response, "Student group")
        self.assertContains(response, "student assigned")

    def test_assessment_plan_summary_shows_confirmed(self):
        response = self._get(self.pc)
        self.assertContains(response, "Assessment plan")
        self.assertContains(response, "Confirmed")
        self.assertContains(response, "5 components")
        self.assertContains(response, "Total weight 100")

    def test_hub_does_not_render_full_plan_description_table(self):
        response = self._get(self.pc)
        self.assertNotContains(response, "<th>Description</th>")
        self.assertNotContains(response, "<th>Due date</th>")
        self.assertNotContains(response, "Configured task description.")

    def test_assessment_components_compact_table(self):
        response = self._get(self.pc)
        self.assertContains(response, "Assessment components")
        self.assertContains(response, "Project Logbook score")
        self.assertContains(response, "Supervisor Assessment")
        self.assertContains(response, "Interim Presentation")
        self.assertContains(response, "Final Presentation / Poster")
        self.assertContains(response, "Report Review")

    def test_component_table_weight_columns(self):
        response = self._get(self.pc)
        for weight in ("5", "40", "10", "30", "15"):
            self.assertContains(response, f"<td>{weight}</td>")

    def test_component_table_action_links(self):
        response = self._get(self.pc)
        self.assertContains(
            response,
            reverse("final_year_projects:supervisor_assessment_detail", args=[self.workspace.pk]),
        )
        self.assertContains(
            response,
            reverse("final_year_projects:logbook_assessment_detail", args=[self.workspace.pk]),
        )
        self.assertContains(
            response,
            reverse("final_year_projects:interim_presentation_detail", args=[self.workspace.pk]),
        )
        self.assertContains(
            response,
            reverse("final_year_projects:final_presentation_detail", args=[self.workspace.pk]),
        )
        self.assertContains(
            response,
            reverse("final_year_projects:report_review_detail", args=[self.workspace.pk]),
        )

    def test_logbook_meetings_summary(self):
        response = self._get(self.sup)
        self.assertContains(response, "Logbook meetings")
        self.assertContains(response, "Total entries:")
        self.assertContains(response, "Add logbook entry")

    def test_final_assessment_summary_compact_card(self):
        response = self._get(self.pc)
        self.assertContains(response, "Final assessment summary")
        self.assertContains(response, "components finalized")
        self.assertContains(response, "/ 100")

    def test_documents_card_appears(self):
        response = self._get(self.pc)
        self.assertContains(response, "Documents")
        self.assertContains(response, "Available finalized documents")

    def test_long_explanatory_copy_not_on_hub(self):
        response = self._get(self.pc)
        for phrase in LONG_HUB_COPY:
            self.assertNotContains(response, phrase)

    def test_no_coming_later_on_hub(self):
        response = self._get(self.pc)
        self.assertNotContains(response, "Coming later")

    def test_supervisor_sees_logbook_and_assessment_actions(self):
        response = self._get(self.sup)
        self.assertContains(response, "Add logbook entry")
        self.assertContains(response, "Enter supervisor assessment marks")

    def test_level_pc_sees_coordinator_actions(self):
        response = self._get(self.coord)
        self.assertContains(response, "Enter logbook score")
        self.assertContains(response, "View interim presentation")

    def test_hou_read_only_without_edit_actions(self):
        response = self._get(self.hou)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Add logbook entry")
        self.assertNotContains(response, "Enter supervisor assessment marks")
        self.assertNotContains(response, "Enter logbook score")

    def test_branch_isolation_enforced(self):
        response = self._get(self.upc_s)
        self.assertEqual(response.status_code, 403)

    def test_view_assessment_plan_link_present(self):
        response = self._get(self.pc)
        self.assertContains(
            response,
            reverse("final_year_projects:assessment_task_plan", args=[self.cycle.pk, self.tpl.pk]),
        )

    def test_open_assessment_summary_link_present(self):
        response = self._get(self.pc)
        self.assertContains(
            response,
            reverse("final_year_projects:final_assessment_summary", args=[self.workspace.pk]),
        )
