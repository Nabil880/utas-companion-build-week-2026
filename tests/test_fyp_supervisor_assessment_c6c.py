"""FYP Phase C6C — Supervisor Assessment marks foundation."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import assessment_plan_services as plan_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import supervisor_assessment_services as sa_services
from apps.final_year_projects.models import (
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPProjectSupervisorAssessment,
    FYPProjectSupervisorAssessmentStatus,
    FYPProjectSupervisorAssessmentStudentMark,
    FYPProjectWorkspace,
    FYPProposal,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.workflows.models import AuditLog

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


def _full_marks_payload(student_pk):
    return {
        f"student_{student_pk}_task_1_mark": "8",
        f"student_{student_pk}_task_2_mark": "8",
        f"student_{student_pk}_task_3_mark": "8",
        f"student_{student_pk}_task_4_mark": "8",
        f"student_{student_pk}_final_report_mark": "8",
        "comments": "Strong progress across all tasks.",
    }


@override_settings(**FYP_FLAGS)
class FYPSupervisorAssessmentC6CTests(TestCase):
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
        cls.pc = User.objects.create_user("c6c_pc", "c6c_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6c_upc", "c6c_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6c_coord", "c6c_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6c_sup", "c6c_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("c6c_other_sup", "c6c_other@test.edu", "pass")
        cls.hou = User.objects.create_user("c6c_hou", "c6c_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6c_upc_s", "c6c_upc_s@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.sup, cls.role_lec),
            (cls.other_sup, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            _staff(u, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        _staff(
            cls.upc_s,
            unit=unit,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_upc,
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
        cls.proposal.title = "C6C Supervisor Assessment Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6C-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)

    def _create_assessment(self, user=None):
        return sa_services.get_or_create_supervisor_assessment(
            self.workspace, user=user or self.sup
        )[0]

    def test_assessment_created_with_one_row_per_student(self):
        assessment = self._create_assessment()
        self.assertEqual(assessment.student_marks.count(), 1)
        row = assessment.student_marks.get()
        self.assertEqual(row.proposal_student_id, self.student.pk)

    def test_no_duplicate_assessment_or_mark_rows(self):
        self._create_assessment()
        assessment2, created = sa_services.get_or_create_supervisor_assessment(
            self.workspace, user=self.sup
        )
        self.assertFalse(created)
        self.assertEqual(FYPProjectSupervisorAssessment.objects.filter(workspace=self.workspace).count(), 1)
        self.assertEqual(assessment2.student_marks.count(), 1)
        with self.assertRaises(Exception):
            FYPProjectSupervisorAssessmentStudentMark.objects.create(
                assessment=assessment2,
                proposal_student=self.student,
            )

    def test_total_calculation_and_limits(self):
        assessment = self._create_assessment()
        row = assessment.student_marks.get()
        row.task_1_mark = Decimal("8")
        row.task_2_mark = Decimal("8")
        row.task_3_mark = Decimal("8")
        row.task_4_mark = Decimal("8")
        row.final_report_mark = Decimal("8")
        total = sa_services.calculate_student_supervisor_total(row)
        self.assertEqual(total, Decimal("40"))
        with self.assertRaises(ValueError):
            sa_services._parse_component_mark("9")
        with self.assertRaises(ValueError):
            sa_services._parse_component_mark("-1")

    def test_draft_allows_blanks_and_finalize_requires_all_marks(self):
        assessment = self._create_assessment()
        row = assessment.student_marks.get()
        row.task_1_mark = Decimal("5")
        row.save()
        with self.assertRaises(ValueError):
            sa_services.finalize_supervisor_assessment(assessment=assessment, user=self.sup)
        sa_services.update_supervisor_assessment_marks(
            assessment,
            _full_marks_payload(row.proposal_student_id),
            user=self.sup,
        )
        sa_services.finalize_supervisor_assessment(assessment=assessment, user=self.sup)
        assessment.refresh_from_db()
        self.assertEqual(assessment.status, FYPProjectSupervisorAssessmentStatus.FINALIZED)

    def test_finalized_assessment_locked_for_supervisor(self):
        assessment = self._create_assessment()
        row = assessment.student_marks.get()
        sa_services.update_supervisor_assessment_marks(
            assessment,
            _full_marks_payload(row.proposal_student_id),
            user=self.sup,
        )
        sa_services.finalize_supervisor_assessment(assessment=assessment, user=self.sup)
        with self.assertRaises(ValueError):
            sa_services.update_supervisor_assessment_marks(
                assessment,
                _full_marks_payload(row.proposal_student_id),
                user=self.sup,
            )

    def test_supervisor_cannot_edit_other_workspace(self):
        with self.assertRaises(ValueError):
            sa_services.get_or_create_supervisor_assessment(self.workspace, user=self.other_sup)

    def test_pc_can_view_not_edit(self):
        assessment = self._create_assessment()
        c = Client()
        c.force_login(self.pc)
        detail_url = reverse(
            "final_year_projects:supervisor_assessment_detail",
            args=[self.workspace.pk],
        )
        self.assertEqual(c.get(detail_url).status_code, 200)
        with self.assertRaises(ValueError):
            sa_services.update_supervisor_assessment_marks(
                assessment,
                _full_marks_payload(self.student.pk),
                user=self.pc,
            )

    def test_upc_view_only(self):
        self._create_assessment()
        c = Client()
        c.force_login(self.upc)
        r = c.get(
            reverse(
                "final_year_projects:supervisor_assessment_detail",
                args=[self.workspace.pk],
            )
        )
        self.assertEqual(r.status_code, 200)
        r2 = c.get(
            reverse(
                "final_year_projects:supervisor_assessment_edit",
                args=[self.workspace.pk],
            )
        )
        self.assertEqual(r2.status_code, 302)

    def test_level_pc_can_view(self):
        self._create_assessment()
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._workspace_url())
        self.assertContains(r, "Supervisor Assessment")
        self.assertContains(
            r,
            reverse("final_year_projects:supervisor_assessment_detail", args=[self.workspace.pk]),
        )

    def test_hou_read_only(self):
        assessment = self._create_assessment()
        row = assessment.student_marks.get()
        sa_services.update_supervisor_assessment_marks(
            assessment,
            _full_marks_payload(row.proposal_student_id),
            user=self.sup,
        )
        c = Client()
        c.force_login(self.hou)
        r = c.get(
            reverse(
                "final_year_projects:supervisor_assessment_detail",
                args=[self.workspace.pk],
            )
        )
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Edit draft assessment")

    def test_cross_branch_denied(self):
        c = Client()
        c.force_login(self.upc_s)
        r = c.get(self._workspace_url())
        self.assertEqual(r.status_code, 403)

    def _workspace_url(self):
        return reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])

    def test_workspace_detail_and_edit_flow(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._workspace_url())
        self.assertContains(r, "Supervisor Assessment")
        self.assertContains(r, "Enter supervisor assessment marks")
        self.assertNotContains(r, "final grade")
        edit_url = reverse(
            "final_year_projects:supervisor_assessment_edit",
            args=[self.workspace.pk],
        )
        r2 = c.get(edit_url)
        self.assertContains(r2, "Task No. 1 / 8")
        self.assertContains(r2, "Final Report / 8")
        self.assertContains(r2, "Total / 40")
        row_pk = self.student.pk
        r3 = c.post(edit_url, _full_marks_payload(row_pk))
        self.assertEqual(r3.status_code, 302)
        finalize_url = reverse(
            "final_year_projects:supervisor_assessment_finalize",
            args=[self.workspace.pk],
        )
        r4 = c.post(finalize_url)
        self.assertEqual(r4.status_code, 302)
        detail_url = reverse(
            "final_year_projects:supervisor_assessment_detail",
            args=[self.workspace.pk],
        )
        r5 = c.get(detail_url)
        self.assertContains(r5, "Finalized")
        self.assertNotContains(r5, "Edit draft assessment")

    def test_plan_pending_note_allows_entry(self):
        plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._workspace_url())
        self.assertContains(r, "Enter supervisor assessment marks")
        edit_url = reverse(
            "final_year_projects:supervisor_assessment_edit",
            args=[self.workspace.pk],
        )
        r2 = c.get(edit_url)
        self.assertContains(r2, "Assessment task plan is not approved yet")

    def test_excluded_from_approved_plan_blocks_supervisor_entry(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        plan.items.filter(task_type=FYPAssessmentTaskType.SUPERVISOR_ASSESSMENT).delete()
        for item in plan.items.all():
            plan_services.update_assessment_plan_item(
                item=item,
                user=self.upc,
                description=item.description or "Configured description.",
                due_date=date.today() + timedelta(days=10),
            )
        report = plan.items.get(task_type=FYPAssessmentTaskType.REPORT_REVIEW)
        plan_services.update_assessment_plan_item(
            item=report,
            user=self.upc,
            weight=Decimal("55"),
        )
        plan_services.submit_assessment_plan(plan=plan, user=self.upc)
        plan_services.approve_assessment_plan(plan=plan, user=self.hou)
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._workspace_url())
        self.assertContains(r, "Supervisor Assessment")
        self.assertContains(r, "Excluded")
        self.assertNotContains(r, "Enter supervisor assessment marks")
        detail_url = reverse(
            "final_year_projects:supervisor_assessment_detail",
            args=[self.workspace.pk],
        )
        r2 = c.get(detail_url)
        self.assertContains(r2, "not included in the approved assessment task plan")

    def test_audit_actions_logged(self):
        assessment = self._create_assessment()
        row = assessment.student_marks.get()
        sa_services.update_supervisor_assessment_marks(
            assessment,
            _full_marks_payload(row.proposal_student_id),
            user=self.sup,
        )
        sa_services.finalize_supervisor_assessment(assessment=assessment, user=self.sup)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_SUPERVISOR_ASSESSMENT_CREATED",
                entity_id=str(assessment.pk),
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_SUPERVISOR_ASSESSMENT_FINALIZED",
                entity_id=str(assessment.pk),
            ).exists()
        )
