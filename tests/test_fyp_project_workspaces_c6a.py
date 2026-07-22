"""FYP Phase C6A — Project Workspace foundation."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import hou_package_services as hou_pkg
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import workspace_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPHoUProposalDecision,
    FYPProjectWorkspace,
    FYPProposal,
    FYPProposalStudent,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.workflows.models import AuditLog
from tests.fyp_ai_review_test_helpers import ensure_completed_ai_review_for_proposal
from tests.fyp_workspace_test_helpers import (
    add_student_for_workspace_fixture,
    hou_approve_proposal_for_student_assignment,
)

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
FYP_FLAGS = {
    "FYP_ENABLE_SUPERVISOR_PROPOSALS": True,
    "FYP_ENABLE_PANEL_REVIEW": False,
    "FYP_ENABLE_AI_PROPOSAL_REVIEW": True,
    "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW": True,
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


@override_settings(**FYP_FLAGS)
class FYPProjectWorkspacesC6ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("c6a_pc", "c6a_pc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6a_coord", "c6a_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6a_sup", "c6a_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("c6a_other_sup", "c6a_other@test.edu", "pass")
        cls.hou = User.objects.create_user("c6a_hou", "c6a_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("c6a_hod", "c6a_hod@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6a_upc_s", "c6a_upc_s@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.coord, cls.role_lec),
            (cls.sup, cls.role_lec),
            (cls.other_sup, cls.role_lec),
            (cls.hou, cls.role_hou),
            (cls.hod, cls.role_hod),
        ):
            _staff(u, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        _staff(
            cls.upc_s,
            unit=unit,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_pc,
        )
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
        cls.assign = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
            required_proposal_count=1,
        )
        fyp_services.ensure_proposal_slots_for_assignment(cls.assign)
        cls.proposal = cls.assign.proposals.get(slot=1)
        cls.proposal.title = "C6A Workspace Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def _hou_ready_with_student(self, *, student_id="C6A-1", student_name="Student One"):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        row = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id=student_id,
            student_name=student_name,
        )
        return row

    def test_workspace_created_after_coordinator_approved_proposal_gets_students(self):
        self._hou_ready_with_student()
        workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.assertEqual(workspace.student_count, 1)
        self.assertEqual(workspace.title, "C6A Workspace Project")
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_PROJECT_WORKSPACE_CREATED", entity_id=str(workspace.pk)
            ).exists()
        )

    def test_workspace_created_for_panel_approved_path(self):
        self.proposal.status = FYPProposal.STATUS_PANEL_APPROVED
        self.proposal.save()
        self._hou_ready_with_student(student_id="C6A-P1")
        self.assertTrue(FYPProjectWorkspace.objects.filter(proposal=self.proposal).exists())

    def test_no_workspace_without_students(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        workspace_services.ensure_project_workspace_for_proposal(self.proposal, created_by=self.pc)
        self.assertFalse(FYPProjectWorkspace.objects.filter(proposal=self.proposal).exists())

    def test_no_workspace_for_rejected_proposal(self):
        self.proposal.status = FYPProposal.STATUS_COORDINATOR_REJECTED
        self.proposal.selected_for_hou = True
        self.proposal.save()
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
        self.tpl.save(update_fields=["hou_package_state"])
        FYPProposalStudent.objects.create(
            proposal=self.proposal, student_id="BAD", student_name="Bad Student"
        )
        workspace_services.ensure_project_workspace_for_proposal(self.proposal, created_by=self.pc)
        self.assertFalse(FYPProjectWorkspace.objects.filter(proposal=self.proposal).exists())

    def test_duplicate_workspace_not_created(self):
        self._hou_ready_with_student()
        first = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        second = workspace_services.ensure_project_workspace_for_proposal(
            self.proposal, created_by=self.pc
        )
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(FYPProjectWorkspace.objects.filter(proposal=self.proposal).count(), 1)

    def test_student_count_updates_when_assignments_change(self):
        self._hou_ready_with_student()
        workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        fyp_services.apply_student_correction_change(
            proposal=self.proposal,
            operation="add",
            student_id="C6A-2",
            student_name="Student Two",
            actor=self.pc,
        )
        workspace.refresh_from_db()
        self.assertEqual(workspace.student_count, 2)

    def test_workspaces_page_uses_workspace_records(self):
        self._hou_ready_with_student()
        c = Client()
        c.force_login(self.pc)
        url = reverse(
            "final_year_projects:specialization_workspaces",
            args=[self.cycle.pk, self.tpl.pk],
        )
        r = c.get(url)
        self.assertContains(r, "C6A Workspace Project")
        self.assertContains(r, "Open workspace")
        self.assertContains(r, "Active")

    def test_workspace_detail_page_loads(self):
        self._hou_ready_with_student()
        workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        c = Client()
        c.force_login(self.pc)
        url = reverse("final_year_projects:project_workspace_detail", args=[workspace.pk])
        r = c.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "FYP Project Workspace")
        self.assertContains(r, "C6A Workspace Project")

    def test_supervisor_sees_own_workspace(self):
        self._hou_ready_with_student()
        workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("final_year_projects:project_workspace_detail", args=[workspace.pk]))
        self.assertEqual(r.status_code, 200)

    def test_supervisor_cannot_see_other_supervisor_workspace(self):
        self._hou_ready_with_student()
        other_assign = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_A,
            supervisor=self.other_sup,
            assigned_by=self.pc,
            required_proposal_count=1,
        )
        fyp_services.ensure_proposal_slots_for_assignment(other_assign)
        other_prop = other_assign.proposals.get(slot=1)
        other_prop.title = "Other Supervisor Project"
        other_prop.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        other_prop.selected_for_hou = True
        other_prop.save()
        FYPHoUProposalDecision.objects.create(
            proposal=other_prop,
            template=self.tpl,
            package_round=hou_pkg.current_hou_package_round(self.tpl),
            decision=FYPHoUProposalDecision.DECISION_APPROVED,
            decided_by=self.hou,
            decided_at=timezone.now(),
        )
        add_student_for_workspace_fixture(
            proposal=other_prop,
            actor=self.other_sup,
            student_id="OTHER-1",
            student_name="Other Student",
        )
        other_ws = FYPProjectWorkspace.objects.get(proposal=other_prop)
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("final_year_projects:project_workspace_detail", args=[other_ws.pk]))
        self.assertEqual(r.status_code, 403)

    def test_level_pc_sees_assigned_level_workspace(self):
        self._hou_ready_with_student()
        workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        c = Client()
        c.force_login(self.coord)
        r = c.get(reverse("final_year_projects:project_workspace_detail", args=[workspace.pk]))
        self.assertEqual(r.status_code, 200)

    def test_hou_read_only_workspace_detail(self):
        self._hou_ready_with_student()
        workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("final_year_projects:project_workspace_detail", args=[workspace.pk]))
        self.assertEqual(r.status_code, 200)

    def test_cross_branch_denied(self):
        self._hou_ready_with_student()
        workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        c = Client()
        c.force_login(self.upc_s)
        r = c.get(reverse("final_year_projects:project_workspace_detail", args=[workspace.pk]))
        self.assertEqual(r.status_code, 403)

    def test_previous_completed_projects_bank_eligibility_still_works(self):
        from apps.final_year_projects import title_bank_services as bank_services

        self._hou_ready_with_student()
        self.assertTrue(bank_services.proposal_is_eligible_for_title_bank(self.proposal))

    def test_coordinator_approved_path_via_ai_review(self):
        self.proposal.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
        self.proposal.save()
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord,
        )
        self._hou_ready_with_student(student_id="C6A-AI-1")
        self.assertTrue(FYPProjectWorkspace.objects.filter(proposal=self.proposal).exists())
