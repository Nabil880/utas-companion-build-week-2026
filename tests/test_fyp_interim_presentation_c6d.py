"""FYP Phase C6D / C6D.1 — Interim Presentation panel workflow."""

from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import assessment_plan_services as plan_services
from apps.final_year_projects import interim_presentation_services as ip_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPInterimPresentationAssignmentStatus,
    FYPInterimPresentationPanelMemberRole,
    FYPInterimPresentationSubmissionStatus,
    FYPProjectInterimPresentationAssessment,
    FYPProjectWorkspace,
    FYPProposal,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)

from tests.fyp_workspace_test_helpers import (
    add_student_for_workspace_fixture,
    hou_approve_proposal_for_student_assignment,
)
from apps.final_year_projects.tasks import TASK_INTERIM_MARKS
from apps.workflows.models import AuditLog, Task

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


def _marks_payload(student_pk, *, tech="3", qa="3", comm="2", tm="1", prog="1", comments="Good presentation.", signer="Dr Panel Member"):
    return {
        f"student_{student_pk}_technical_skills_mark": tech,
        f"student_{student_pk}_questions_answers_mark": qa,
        f"student_{student_pk}_communication_skills_mark": comm,
        f"student_{student_pk}_time_management_mark": tm,
        f"student_{student_pk}_progress_mark": prog,
        "panel_comments": comments,
        "signature_name": signer,
        "signature_confirm": "1",
    }


@override_settings(**FYP_FLAGS)
class FYPInterimPresentationPanelTests(TestCase):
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
        cls.pc = User.objects.create_user("c6d1_pc", "c6d1_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6d1_upc", "c6d1_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6d1_coord", "c6d1_coord@test.edu", "pass")
        cls.other_coord = User.objects.create_user("c6d1_other_coord", "c6d1_other@test.edu", "pass")
        cls.head = User.objects.create_user("c6d1_head", "c6d1_head@test.edu", "pass")
        cls.member = User.objects.create_user("c6d1_member", "c6d1_member@test.edu", "pass")
        cls.sup = User.objects.create_user("c6d1_sup", "c6d1_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6d1_hou", "c6d1_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6d1_upc_s", "c6d1_upc_s@test.edu", "pass")
        cls.superuser = User.objects.create_superuser("c6d1_admin", "c6d1_admin@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.other_coord, cls.role_lec),
            (cls.head, cls.role_lec),
            (cls.member, cls.role_lec),
            (cls.sup, cls.role_lec),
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
        cls.proposal.title = "C6D.1 Interim Panel Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6D1-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.scheduled_date = date.today() + timedelta(days=7)

    def _create_panel(self):
        panel = ip_services.create_interim_panel(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            name="Interim Panel A",
            user=self.coord,
        )
        ip_services.add_interim_panel_member(
            panel=panel,
            user_id=self.head.pk,
            role=FYPInterimPresentationPanelMemberRole.HEAD,
            display_order=1,
            actor=self.coord,
        )
        ip_services.add_interim_panel_member(
            panel=panel,
            user_id=self.member.pk,
            role=FYPInterimPresentationPanelMemberRole.MEMBER,
            display_order=2,
            actor=self.coord,
        )
        return panel

    def _create_assignment(self, panel=None):
        panel = panel or self._create_panel()
        return ip_services.assign_interim_panel_to_workspace(
            workspace=self.workspace,
            panel=panel,
            scheduled_date=self.scheduled_date,
            start_time=time(10, 0),
            end_time=time(11, 0),
            venue="Lab 1",
            user=self.coord,
        )

    def test_panel_requires_head_and_blocks_duplicate_member(self):
        panel = ip_services.create_interim_panel(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            name="Headless Panel",
            user=self.coord,
        )
        with self.assertRaises(ValueError):
            ip_services.validate_interim_panel_ready(panel)
        ip_services.add_interim_panel_member(
            panel=panel,
            user_id=self.head.pk,
            role=FYPInterimPresentationPanelMemberRole.HEAD,
            display_order=1,
            actor=self.coord,
        )
        with self.assertRaises(ValueError):
            ip_services.add_interim_panel_member(
                panel=panel,
                user_id=self.head.pk,
                role=FYPInterimPresentationPanelMemberRole.MEMBER,
                display_order=2,
                actor=self.coord,
            )

    def test_one_active_assignment_per_workspace(self):
        self._create_assignment()
        panel2 = ip_services.create_interim_panel(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            name="Panel B",
            user=self.coord,
        )
        ip_services.add_interim_panel_member(
            panel=panel2,
            user_id=self.head.pk,
            role=FYPInterimPresentationPanelMemberRole.HEAD,
            display_order=1,
            actor=self.coord,
        )
        with self.assertRaises(ValueError):
            ip_services.assign_interim_panel_to_workspace(
                workspace=self.workspace,
                panel=panel2,
                scheduled_date=self.scheduled_date,
                start_time=time(12, 0),
                user=self.coord,
            )

    def test_component_limits_and_negative_rejected(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        submission = assignment.submissions.get(panel_member__user=self.head)
        with patch.object(ip_services.timezone, "localdate", return_value=self.scheduled_date):
            with self.assertRaises(ValueError):
                ip_services.save_interim_panel_submission_draft(
                    submission,
                    _marks_payload(self.student.pk, tech="4"),
                    user=self.head,
                )

    def test_date_gating_blocks_before_scheduled_date(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        submission = assignment.submissions.get(panel_member__user=self.head)
        with self.assertRaises(ValueError):
            ip_services.save_interim_panel_submission_draft(
                submission,
                _marks_payload(self.student.pk),
                user=self.head,
            )

    def test_submit_requires_signature_and_final_average(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        head_sub = assignment.submissions.get(panel_member__user=self.head)
        member_sub = assignment.submissions.get(panel_member__user=self.member)
        with patch.object(ip_services.timezone, "localdate", return_value=self.scheduled_date):
            ip_services.submit_interim_panel_submission(
                head_sub,
                _marks_payload(self.student.pk, tech="3"),
                user=self.head,
            )
            ip_services.submit_interim_panel_submission(
                member_sub,
                _marks_payload(self.student.pk, tech="1"),
                user=self.member,
            )
        assignment.refresh_from_db()
        self.assertEqual(assignment.status, FYPInterimPresentationAssignmentStatus.READY_TO_FINALIZE)
        rows = ip_services.calculate_final_interim_averages(assignment)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["technical_skills_mark"], Decimal("2.00"))
        self.assertEqual(rows[0]["total_mark"], Decimal("9.00"))
        merged = ip_services.merge_interim_panel_comments(assignment)
        self.assertIn("Panel Head", merged)
        self.assertIn("Panel Member", merged)

    def test_finalize_blocked_without_plan_approval(self):
        assignment = self._create_assignment()
        self._submit_all_members(assignment)
        with self.assertRaises(ValueError):
            ip_services.finalize_interim_assignment(assignment=assignment, user=self.head)

    def test_full_panel_workflow_with_plan_approval(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        for item in plan.items.all():
            plan_services.update_assessment_plan_item(
                item=item,
                user=self.upc,
                description=item.description or "Configured description.",
                due_date=date.today() + timedelta(days=10),
            )
        plan_services.submit_assessment_plan(plan=plan, user=self.upc)
        plan_services.approve_assessment_plan(plan=plan, user=self.hou)
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        before_tasks = Task.objects.filter(task_type=TASK_INTERIM_MARKS).count()
        new_date = self.scheduled_date + timedelta(days=3)
        ip_services.update_interim_assignment_schedule(
            assignment=assignment,
            scheduled_date=new_date,
            start_time=time(14, 0),
            user=self.coord,
        )
        self.assertEqual(Task.objects.filter(task_type=TASK_INTERIM_MARKS).count(), before_tasks)
        self._submit_all_members(assignment, on_date=new_date)
        assessment = ip_services.finalize_interim_assignment(assignment=assignment, user=self.head)
        self.assertEqual(assessment.student_marks.count(), 1)
        row = assessment.student_marks.get()
        self.assertEqual(row.total_mark, Decimal("10.00"))
        self.assertTrue(
            AuditLog.objects.filter(action="FYP_INTERIM_MARKS_FINALIZED").exists()
        )

    def _submit_all_members(self, assignment, *, on_date=None):
        on_date = on_date or self.scheduled_date
        with patch.object(ip_services.timezone, "localdate", return_value=on_date):
            for submission in assignment.submissions.select_related("panel_member__user"):
                ip_services.submit_interim_panel_submission(
                    submission,
                    _marks_payload(
                        self.student.pk,
                        signer=f"Signed {submission.panel_member.user.username}",
                    ),
                    user=submission.panel_member.user,
                )

    def test_level_pc_cannot_manage_other_level(self):
        other_tpl_coord = FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.DIPLOMA,
            user=self.other_coord,
        )
        self.assertFalse(
            fyp_perm.user_may_manage_interim_panels(
                self.other_coord, self.tpl, ProjectCoordinatorLevel.BTECH_B
            )
        )

    def test_supervisor_view_only_not_panel_member(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        submission = assignment.submissions.first()
        self.assertFalse(fyp_perm.user_may_edit_interim_submission(self.sup, submission))
        self.assertTrue(fyp_perm.user_may_view_interim_assignment(self.sup, assignment))

    def test_tasks_created_and_completed_on_submit(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        self.assertEqual(
            Task.objects.filter(task_type=TASK_INTERIM_MARKS, status="TODO").count(),
            2,
        )
        submission = assignment.submissions.get(panel_member__user=self.head)
        with patch.object(ip_services.timezone, "localdate", return_value=self.scheduled_date):
            ip_services.submit_interim_panel_submission(
                submission,
                _marks_payload(self.student.pk),
                user=self.head,
            )
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_INTERIM_MARKS,
                assigned_to=self.head,
                status="DONE",
                payload__fyp_interim_submission_id=submission.pk,
            ).exists()
        )

    def test_workspace_detail_and_submission_page(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        c = Client()
        c.force_login(self.coord)
        r = c.get(reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk]))
        self.assertContains(r, "Interim Presentation")
        self.assertContains(r, "View interim presentation")
        detail_r = c.get(
            reverse("final_year_projects:interim_presentation_detail", args=[self.workspace.pk])
        )
        self.assertContains(detail_r, "Interim presentation setup")
        submission = assignment.submissions.get(panel_member__user=self.head)
        c = Client()
        c.force_login(self.head)
        with patch.object(ip_services.timezone, "localdate", return_value=self.scheduled_date):
            r2 = c.get(
                reverse("final_year_projects:interim_submission_edit", args=[submission.pk])
            )
        self.assertContains(r2, "Technical Skills / 3")
        self.assertContains(r2, "Sign and submit")
        self.assertNotContains(r2, "final grade")

    def test_submitted_submission_read_only(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        submission = assignment.submissions.get(panel_member__user=self.head)
        with patch.object(ip_services.timezone, "localdate", return_value=self.scheduled_date):
            ip_services.submit_interim_panel_submission(
                submission,
                _marks_payload(self.student.pk),
                user=self.head,
            )
        with self.assertRaises(ValueError):
            ip_services.save_interim_panel_submission_draft(
                submission, _marks_payload(self.student.pk), user=self.head
            )

    def test_excluded_plan_blocks_setup_for_normal_users(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        plan.items.filter(task_type=FYPAssessmentTaskType.INTERIM_PRESENTATION).delete()
        for item in plan.items.all():
            plan_services.update_assessment_plan_item(
                item=item,
                user=self.upc,
                description=item.description or "Configured.",
                due_date=date.today() + timedelta(days=10),
            )
        report = plan.items.get(task_type=FYPAssessmentTaskType.REPORT_REVIEW)
        plan_services.update_assessment_plan_item(item=report, user=self.upc, weight=Decimal("25"))
        plan_services.submit_assessment_plan(plan=plan, user=self.upc)
        plan_services.approve_assessment_plan(plan=plan, user=self.hou)
        self.assertFalse(fyp_perm.user_may_assign_interim_panel(self.coord, self.workspace))
