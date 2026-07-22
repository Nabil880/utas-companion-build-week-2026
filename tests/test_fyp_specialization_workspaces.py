"""FYP C4 — specialization workspaces page with level-grouped card grid."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import hou_package_services as hou_pkg
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPHoUProposalDecision,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.specialization_dashboard import specialization_dashboard_title
from apps.final_year_projects.workspaces_display import WORKSPACE_EMPTY_LEVEL_MESSAGE
from tests.fyp_workspace_test_helpers import hou_approve_proposal_for_student_assignment

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
FYP_FLAGS = {
    "FYP_ENABLE_SUPERVISOR_PROPOSALS": True,
    "FYP_ENABLE_ADVANCED_WORKFLOW": False,
    "FYP_ENABLE_PANEL_REVIEW": True,
    "FYP_ENABLE_HOU_APPROVAL": True,
    "FYP_ENABLE_STUDENT_ASSIGNMENT": True,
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


def _mark_proposal_hou_approved(tpl, proposal, hou):
    """Include + approve a proposal when the package is no longer editable."""
    proposal.selected_for_hou = True
    proposal.selected_for_hou_at = timezone.now()
    proposal.selected_for_hou_by = hou
    proposal.save(
        update_fields=["selected_for_hou", "selected_for_hou_at", "selected_for_hou_by", "updated_at"]
    )
    pkg_round = hou_pkg.current_hou_package_round(tpl)
    if hou_pkg.latest_hou_decision_for_proposal(proposal, round=pkg_round) is None:
        FYPHoUProposalDecision.objects.create(
            proposal=proposal,
            template=tpl,
            package_round=pkg_round,
            decision=FYPHoUProposalDecision.DECISION_APPROVED,
            decided_by=hou,
            decided_at=timezone.now(),
        )
    proposal.refresh_from_db()


@override_settings(**FYP_FLAGS)
class FYPSpecializationWorkspacesC4Tests(TestCase):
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
        cls.pc = User.objects.create_user("c4_pc", "c4_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c4_upc", "c4_upc@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c4_upc_s", "c4_upc_s@test.edu", "pass")
        cls.coord = User.objects.create_user("c4_coord", "c4_coord@test.edu", "pass")
        cls.sup_b = User.objects.create_user("c4_sup_b", "c4_sup_b@test.edu", "pass")
        cls.sup_a = User.objects.create_user("c4_sup_a", "c4_sup_a@test.edu", "pass")
        cls.hou = User.objects.create_user("c4_hou", "c4_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("c4_hod", "c4_hod@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.upc_s, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.sup_b, cls.role_lec),
            (cls.sup_a, cls.role_lec),
            (cls.hou, cls.role_hou),
            (cls.hod, cls.role_hod),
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
        cls.ready_b = cls.assign_b.proposals.get(slot=1)
        cls.ready_b.title = "IoT Energy Monitor"
        cls.ready_b.status = FYPProposal.STATUS_PANEL_APPROVED
        cls.ready_b.save()
        cls.pending_b = cls.assign_b.proposals.get(slot=2)
        cls.pending_b.title = "Pending Workspace Project"
        cls.pending_b.status = FYPProposal.STATUS_PANEL_APPROVED
        cls.pending_b.save()
        cls.ready_a = cls.assign_a.proposals.get(slot=1)
        cls.ready_a.title = "Smart Grid Monitor"
        cls.ready_a.status = FYPProposal.STATUS_PANEL_APPROVED
        cls.ready_a.save()
        cls.rejected_b = FYPProposal.objects.create(
            assignment=cls.assign_b,
            slot=99,
            title="Rejected Project",
            status=FYPProposal.STATUS_PANEL_REJECTED,
        )

    def _workspaces_url(self):
        return reverse(
            "final_year_projects:specialization_workspaces",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def _dashboard_url(self):
        return reverse(
            "final_year_projects:specialization_dashboard",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def _make_workspace_ready(self, proposal, *, student_id="S100", student_name="Student One"):
        self.tpl.refresh_from_db()
        if self.tpl.hou_package_state != FYPTemplate.HOU_PACKAGE_APPROVED:
            hou_approve_proposal_for_student_assignment(
                proposal=proposal, pc=self.pc, hou=self.hou
            )
        else:
            _mark_proposal_hou_approved(self.tpl, proposal, self.hou)
        proposal.refresh_from_db()
        if not proposal.students.filter(student_id=student_id).exists():
            FYPProposalStudent.objects.create(
                proposal=proposal,
                student_id=student_id,
                student_name=student_name,
            )
        from apps.final_year_projects import workspace_services

        workspace_services.ensure_project_workspace_for_proposal(proposal, created_by=self.pc)

    def test_page_loads_with_title_and_breadcrumb(self):
        self._make_workspace_ready(self.ready_b)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertEqual(r.status_code, 200)
        expected = f"{specialization_dashboard_title(self.tpl)} — Workspaces"
        self.assertContains(r, expected)
        self.assertContains(r, "FYP home")
        self.assertContains(r, "Specialization Dashboard")
        self.assertContains(r, "Workspaces")

    def test_grouped_by_level_with_coordinator_and_empty_state(self):
        self._make_workspace_ready(self.ready_b)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertContains(r, "B.Tech.B")
        self.assertContains(r, "B.Tech.A")
        self.assertContains(r, "Level Project Coordinator: C4 Coord")
        self.assertContains(r, WORKSPACE_EMPTY_LEVEL_MESSAGE)

    def test_summary_metrics_and_coming_later_labels(self):
        self._make_workspace_ready(self.ready_b, student_id="S1", student_name="Ali Student")
        _mark_proposal_hou_approved(self.tpl, self.pending_b, self.hou)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertContains(r, "active workspace")
        self.assertContains(r, "student")
        self.assertContains(r, "supervisor")
        self.assertContains(r, "pending workspace")
        self.assertContains(r, "Logbooks:")
        self.assertContains(r, "Supervisor marks:")
        self.assertContains(r, "Coming later")

    def test_workspace_card_content(self):
        self._make_workspace_ready(
            self.ready_b, student_id="S200", student_name="Fatima Al Hinai"
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertContains(r, "IoT Energy Monitor")
        self.assertContains(r, "C4 Sup B")
        self.assertContains(r, "B.Tech.B")
        self.assertContains(r, "Fatima Al Hinai")
        self.assertContains(r, "Active")
        self.assertContains(r, "Logbook: Logbook entries: 0")
        self.assertContains(r, "Supervisor marks: Coming later")

    def test_not_hou_approved_no_workspace_card(self):
        self.ready_a.selected_for_hou = True
        self.ready_a.save()
        FYPProposalStudent.objects.create(
            proposal=self.ready_a,
            student_id="S300",
            student_name="No Hou",
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertNotContains(r, "Smart Grid Monitor")

    def test_without_students_no_workspace_card(self):
        self._make_workspace_ready(self.ready_b, student_id="S1", student_name="First Student")
        _mark_proposal_hou_approved(self.tpl, self.pending_b, self.hou)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertNotContains(r, "Pending Workspace Project")
        self.assertContains(r, "pending workspace")

    def test_rejected_proposal_no_workspace_card(self):
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
        self.tpl.save(update_fields=["hou_package_state"])
        self.rejected_b.selected_for_hou = True
        self.rejected_b.save(update_fields=["selected_for_hou"])
        FYPProposalStudent.objects.create(
            proposal=self.rejected_b,
            student_id="SX",
            student_name="Should Not Show",
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertNotContains(r, "Rejected Project")

    def test_hou_approved_selected_with_students_creates_card(self):
        self._make_workspace_ready(self.ready_a, student_id="S400", student_name="Grid Student")
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertContains(r, "Smart Grid Monitor")

    def test_supervisor_sees_only_own_workspace_cards(self):
        self._make_workspace_ready(self.ready_b)
        self._make_workspace_ready(
            self.ready_a, student_id="S401", student_name="Other Level"
        )
        c = Client()
        c.force_login(self.sup_b)
        r = c.get(self._workspaces_url())
        self.assertContains(r, "IoT Energy Monitor")
        self.assertNotContains(r, "Smart Grid Monitor")

    def test_level_coordinator_sees_assigned_level_only(self):
        self._make_workspace_ready(self.ready_b)
        self._make_workspace_ready(
            self.ready_a, student_id="S402", student_name="Other Level"
        )
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._workspaces_url())
        self.assertContains(r, "IoT Energy Monitor")
        self.assertNotContains(r, "Smart Grid Monitor")
        self.assertNotContains(r, "B.Tech.A")

    def test_pc_sees_all_workspace_cards(self):
        self._make_workspace_ready(self.ready_b)
        self._make_workspace_ready(
            self.ready_a, student_id="S403", student_name="Grid Student"
        )
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertContains(r, "IoT Energy Monitor")
        self.assertContains(r, "Smart Grid Monitor")

    def test_upc_sees_scoped_specialization_workspaces(self):
        self._make_workspace_ready(self.ready_b)
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._workspaces_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "IoT Energy Monitor")

    def test_cross_branch_denied(self):
        self._make_workspace_ready(self.ready_b)
        c = Client()
        c.force_login(self.upc_s)
        r = c.get(self._workspaces_url())
        self.assertEqual(r.status_code, 403)

    def test_hou_read_only_disabled_action(self):
        self._make_workspace_ready(self.ready_b)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._workspaces_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "View details coming later")
        self.assertNotContains(
            r, reverse("final_year_projects:student_assignments", args=[self.ready_b.pk])
        )

    def test_hod_read_only_disabled_action(self):
        self._make_workspace_ready(self.ready_b)
        c = Client()
        c.force_login(self.hod)
        r = c.get(self._workspaces_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "View details coming later")

    def test_pc_workspace_card_links_to_project_workspace(self):
        self._make_workspace_ready(self.ready_b)
        workspace = self.ready_b.project_workspace
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertContains(
            r, reverse("final_year_projects:project_workspace_detail", args=[workspace.pk])
        )
        self.assertContains(r, "Open workspace")

    def test_dashboard_workspaces_card_links_to_page(self):
        self._make_workspace_ready(self.ready_b)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._dashboard_url())
        self.assertContains(r, self._workspaces_url())

    def test_no_legacy_template_detail_link(self):
        self._make_workspace_ready(self.ready_b)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._workspaces_url())
        self.assertNotContains(r, reverse("final_year_projects:detail", args=[self.tpl.pk]))
