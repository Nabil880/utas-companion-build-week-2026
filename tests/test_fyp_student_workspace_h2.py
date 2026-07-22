"""FYP-STUDENT-WORKSPACE-H2 — draft student assignment before workspace creation."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import metrics as fyp_metrics
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPProjectWorkspace,
    FYPProposal,
    FYPProposalStudent,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import hou_package_services as hou_pkg
from apps.workflows.models import AuditLog
from tests.fyp_ai_review_test_helpers import ensure_completed_ai_review_for_proposal

EECE_UNIT = "Electrical, Electronics & Computer Engineering"

_H2_FLAGS = dict(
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


def _staff(user, *, unit, spec, branch, role, name=None):
    StaffProfile.objects.create(
        user=user,
        name=name or user.username.replace("_", " ").title(),
        email=user.email,
        unit=unit,
        specialization=spec,
        branch=branch,
        role=role,
    )


@override_settings(**_H2_FLAGS)
class FYPStudentWorkspaceH2Tests(TestCase):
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
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.pc = User.objects.create_user("h2_pc", "h2_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("h2_upc", "h2_upc@test.edu", "pass")
        cls.hou = User.objects.create_user("h2_hou", "h2_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("h2_hod", "h2_hod@test.edu", "pass")
        cls.coord = User.objects.create_user("h2_coord", "h2_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("h2_sup", "h2_sup@test.edu", "pass")
        for u, role, name in (
            (cls.pc, cls.role_pc, "Program Coord"),
            (cls.upc, cls.role_upc, "Unit Project Coord"),
            (cls.hou, cls.role_hou, "Head of Unit"),
            (cls.hod, cls.role_hod, "Head of Dept"),
            (cls.coord, cls.role_lec, "Level Coord"),
            (cls.sup, cls.role_lec, "Proposal Supervisor"),
        ):
            _staff(
                u,
                unit=EECE_UNIT,
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=role,
                name=name,
            )
        cls.tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2025-26",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.cycle = cls.tpl.unit_cycle
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.ADVANCED_DIPLOMA,
            user=cls.coord,
        )
        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.ADVANCED_DIPLOMA,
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
            slots=[
                {
                    "title": "Draft Group Project",
                    "description": "Draft group.",
                    "objectives": "Assign students.",
                    "expected_outcomes": "Workspace later.",
                    "nature_of_project": "Design",
                    "software_used": "Python",
                    "idea_source": "Students",
                }
            ],
            submit_final=True,
            bypass_deadline=False,
        )
        cls.proposal = FYPProposal.objects.get(assignment=cls.assignment, slot=1)
        ensure_completed_ai_review_for_proposal(cls.proposal, requested_by=cls.pc)
        coord_services.record_coordinator_proposal_decision(
            proposal=cls.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=cls.coord,
        )
        cls.proposal.refresh_from_db()
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=cls.proposal, user=cls.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=cls.tpl, user=cls.pc)
        hou_pkg.hou_approve_proposal_phase4(
            template=cls.tpl, proposal=cls.proposal, actor=cls.hou
        )
        cls.proposal.refresh_from_db()
        cls.tpl.refresh_from_db()

    def _detail_url(self):
        return reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[self.cycle.pk, self.tpl.pk, self.proposal.pk],
        )

    def _students_url(self):
        return reverse("final_year_projects:student_assignments", args=[self.proposal.pk])

    def test_first_student_does_not_create_workspace_or_correction_mode(self):
        before = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"]["active_workspaces"]
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal,
            user=self.sup,
            student_id="H2-1",
            student_name="Student One",
        )
        self.assertFalse(FYPProjectWorkspace.objects.filter(proposal=self.proposal).exists())
        self.assertFalse(fyp_perm.proposal_post_approval_student_correction_required(self.proposal))
        self.assertEqual(
            fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"]["active_workspaces"],
            before,
        )
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._students_url())
        self.assertContains(r, "Draft student group")
        self.assertContains(r, "Save student group")
        self.assertContains(r, "You can edit the group until the workspace is created")
        self.assertNotContains(r, "Further student changes require a correction request")
        self.assertNotContains(r, "Request correction")
        self.assertContains(r, "Finalize student group and open workspace")
        self.assertContains(r, "Remove row")

    def test_supervisor_and_lpc_can_add_and_remove_before_workspace(self):
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal, user=self.sup, student_id="H2-A", student_name="A"
        )
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal, user=self.sup, student_id="H2-B", student_name="B"
        )
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal, user=self.coord, student_id="H2-C", student_name="C"
        )
        self.assertEqual(self.proposal.students.count(), 3)
        row = FYPProposalStudent.objects.get(proposal=self.proposal, student_id="H2-B")
        fyp_services.remove_student_from_proposal_phase4(student=row, user=self.sup)
        row2 = FYPProposalStudent.objects.get(proposal=self.proposal, student_id="H2-C")
        fyp_services.remove_student_from_proposal_phase4(student=row2, user=self.coord)
        self.assertEqual(self.proposal.students.count(), 1)
        self.assertFalse(FYPProjectWorkspace.objects.filter(proposal=self.proposal).exists())

    def test_pc_upc_hou_hod_cannot_manage_students(self):
        for user in (self.pc, self.upc, self.hou, self.hod):
            self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(user, self.proposal))
            with self.assertRaises(ValueError):
                fyp_services.add_student_to_proposal_phase4(
                    proposal=self.proposal,
                    user=user,
                    student_id=f"X-{user.username}",
                    student_name="Nope",
                )

    def test_finalize_requires_student_and_creates_workspace(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._students_url())
        self.assertContains(r, "Add at least one student before creating the workspace")
        self.assertNotContains(r, 'name="action" value="finalize_workspace"')
        with self.assertRaises(ValueError):
            fyp_services.finalize_student_group_and_create_workspace(
                proposal=self.proposal, actor=self.sup
            )
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal, user=self.sup, student_id="H2-F1", student_name="Final One"
        )
        r2 = c.get(self._students_url())
        self.assertContains(r2, "Finalize student group and open workspace")
        before = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"]["active_workspaces"]
        r3 = c.post(self._students_url(), {"action": "finalize_workspace"})
        self.assertEqual(r3.status_code, 302)
        ws = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.assertEqual(
            r3["Location"],
            reverse("final_year_projects:project_workspace_detail", args=[ws.pk]),
        )
        after = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"]["active_workspaces"]
        self.assertGreater(after, before)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_PROJECT_WORKSPACE_CREATED", entity_id=str(ws.pk)
            ).exists()
        )

    def test_after_workspace_locked_to_correction(self):
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal, user=self.sup, student_id="H2-L1", student_name="Locked One"
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal, actor=self.sup
        )
        self.assertTrue(fyp_perm.proposal_post_approval_student_correction_required(self.proposal))
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.proposal))
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._students_url())
        self.assertContains(r, "Workspace is active")
        self.assertContains(r, "Student changes after workspace creation require a correction request")
        self.assertContains(r, "Request student correction")
        self.assertContains(r, "Open workspace")
        self.assertContains(r, "Locked One")
        self.assertNotContains(r, "Finalize student group and open workspace")
        self.assertNotContains(r, "Save student group")
        self.assertNotContains(r, "Draft student group")
        with self.assertRaises(ValueError):
            fyp_services.add_student_to_proposal_phase4(
                proposal=self.proposal, user=self.sup, student_id="H2-L2", student_name="Blocked"
            )
        row = FYPProposalStudent.objects.get(proposal=self.proposal)
        with self.assertRaises(ValueError):
            fyp_services.remove_student_from_proposal_phase4(student=row, user=self.sup)
        r_post = c.post(
            self._students_url(),
            {
                "action": "save_group",
                "group-TOTAL_FORMS": "1",
                "group-INITIAL_FORMS": "0",
                "group-MIN_NUM_FORMS": "0",
                "group-MAX_NUM_FORMS": "1000",
                "group-0-student_pk": "",
                "group-0-student_id": "H2-L3",
                "group-0-student_name": "Blocked Post",
            },
        )
        self.assertEqual(r_post.status_code, 403)

    def test_proposal_detail_states(self):
        c = Client()
        c.force_login(self.sup)
        r0 = c.get(self._detail_url())
        self.assertContains(r0, "Awaiting student assignment")
        self.assertContains(r0, "Assign students")
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal, user=self.sup, student_id="H2-D1", student_name="Draft"
        )
        r1 = c.get(self._detail_url())
        self.assertContains(r1, "Finalize student group and open workspace")
        self.assertContains(r1, "Manage students")
        self.assertNotContains(r1, "Open workspace")
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal, actor=self.sup
        )
        r2 = c.get(self._detail_url())
        self.assertContains(r2, "Workspace: Active")
        self.assertContains(r2, "Open workspace")
        self.assertContains(r2, "Manage students")
        self.assertContains(r2, self._students_url())

    def test_h2b_manage_students_and_correction_entry_after_workspace(self):
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal, user=self.sup, student_id="H2B-1", student_name="Active One"
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal, actor=self.sup
        )
        c = Client()
        c.force_login(self.sup)
        detail = c.get(self._detail_url())
        self.assertContains(detail, "Manage students")
        self.assertContains(detail, "Open workspace")
        manage = c.get(self._students_url())
        self.assertEqual(manage.status_code, 200)
        self.assertContains(manage, "Request student correction")
        corr_url = reverse(
            "final_year_projects:request_student_correction", args=[self.proposal.pk]
        )
        self.assertContains(manage, corr_url)
        corr = c.get(corr_url)
        self.assertEqual(corr.status_code, 200)
        self.assertContains(corr, "Back to proposals")
        self.assertContains(corr, "Back to proposal detail")
        self.assertContains(corr, "Back to manage students")
        self.assertContains(corr, "Current students")
        self.assertContains(corr, "Active One")
        self.assertContains(corr, "Add student")
        self.assertTrue(fyp_perm.user_may_create_student_correction_request(self.sup, self.proposal))
        self.assertTrue(fyp_perm.user_may_create_student_correction_request(self.coord, self.proposal))
        for user in (self.pc, self.upc, self.hou, self.hod):
            self.assertFalse(
                fyp_perm.user_may_create_student_correction_request(user, self.proposal),
                msg=user.username,
            )
        from apps.final_year_projects import correction_services

        req = correction_services.create_student_correction_request(
            proposal=self.proposal,
            user=self.coord,
            operation="add",
            reason="Need second student.",
            student_id="H2B-2",
            student_name="Active Two",
        )
        self.assertEqual(req.status, "REQUESTED")

    def test_correction_apply_still_syncs_workspace(self):
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal, user=self.sup, student_id="H2-S1", student_name="Sync One"
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal, actor=self.sup
        )
        ws = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.assertEqual(ws.student_count, 1)
        fyp_services.apply_student_correction_change(
            proposal=self.proposal,
            operation="add",
            student_id="H2-S2",
            student_name="Sync Two",
            actor=self.pc,
        )
        ws.refresh_from_db()
        self.assertEqual(ws.student_count, 2)
        self.assertEqual(self.proposal.students.count(), 2)
