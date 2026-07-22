"""FYP Phase C6E — Final Presentation / Poster panel workflow."""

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
from apps.final_year_projects import final_presentation_services as fp_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPAssessmentTaskType,
    FYPFinalPresentationAssignmentStatus,
    FYPFinalPresentationPanelMemberRole,
    FYPFinalPresentationSubmissionStatus,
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
from apps.final_year_projects.tasks import TASK_FINAL_MARKS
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


def _marks_payload(
    student_pk,
    *,
    tech="6",
    qa="8",
    comm="2",
    tm="1",
    obj="2",
    poster="4",
    comments="Strong final presentation.",
    signer="Dr Panel Member",
):
    return {
        f"student_{student_pk}_technical_skills_mark": tech,
        f"student_{student_pk}_questions_answers_mark": qa,
        f"student_{student_pk}_communication_skills_mark": comm,
        f"student_{student_pk}_time_management_mark": tm,
        f"student_{student_pk}_objective_achievement_mark": obj,
        f"student_{student_pk}_poster_mark": poster,
        "panel_comments": comments,
        "signature_name": signer,
        "signature_confirm": "1",
    }


def _complete_plan_for_submit(plan, user):
    items = list(plan.items.order_by("sort_order", "pk"))
    total = plan_services.total_plan_weight(plan)
    if total == Decimal("100") and all((item.description or "").strip() for item in items):
        for idx, item in enumerate(items):
            plan_services.update_assessment_plan_item(
                item=item,
                user=user,
                due_date=date.today() + timedelta(days=20 + idx),
            )
        return
    weights = [Decimal("20")] * len(items)
    if weights:
        weights[-1] = Decimal("100") - sum(weights[:-1])
    for idx, item in enumerate(items):
        plan_services.update_assessment_plan_item(
            item=item,
            user=user,
            description=(item.description or "").strip() or "Configured task description.",
            weight=weights[idx] if item.weight is None else weights[idx],
            due_date=date.today() + timedelta(days=20 + idx),
        )


@override_settings(**FYP_FLAGS)
class FYPFinalPresentationPanelTests(TestCase):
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
        cls.pc = User.objects.create_user("c6e_pc", "c6e_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6e_upc", "c6e_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6e_coord", "c6e_coord@test.edu", "pass")
        cls.other_coord = User.objects.create_user("c6e_other_coord", "c6e_other@test.edu", "pass")
        cls.head = User.objects.create_user("c6e_head", "c6e_head@test.edu", "pass")
        cls.member = User.objects.create_user("c6e_member", "c6e_member@test.edu", "pass")
        cls.sup = User.objects.create_user("c6e_sup", "c6e_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6e_hou", "c6e_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6e_upc_s", "c6e_upc_s@test.edu", "pass")
        cls.superuser = User.objects.create_superuser("c6e_admin", "c6e_admin@test.edu", "pass")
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
        cls.proposal.title = "C6E Final Presentation Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6E-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.scheduled_date = date.today() + timedelta(days=7)

    def _create_panel(self):
        panel = fp_services.create_final_presentation_panel(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            name="Final Panel A",
            user=self.coord,
        )
        fp_services.add_final_presentation_panel_member(
            panel=panel,
            user_id=self.head.pk,
            role=FYPFinalPresentationPanelMemberRole.HEAD,
            display_order=1,
            actor=self.coord,
        )
        fp_services.add_final_presentation_panel_member(
            panel=panel,
            user_id=self.member.pk,
            role=FYPFinalPresentationPanelMemberRole.MEMBER,
            display_order=2,
            actor=self.coord,
        )
        return panel

    def _create_assignment(self, panel=None):
        panel = panel or self._create_panel()
        return fp_services.assign_final_presentation_panel_to_workspace(
            workspace=self.workspace,
            panel=panel,
            scheduled_date=self.scheduled_date,
            start_time=time(10, 0),
            end_time=time(11, 0),
            venue="Lab 1",
            user=self.coord,
        )

    def _approve_plan(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        plan_services.submit_assessment_plan(plan=plan, user=self.upc)
        plan_services.approve_assessment_plan(plan=plan, user=self.hou)
        return plan

    def test_panel_requires_head_and_blocks_duplicate_member(self):
        panel = fp_services.create_final_presentation_panel(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            name="Headless Panel",
            user=self.coord,
        )
        with self.assertRaises(ValueError):
            fp_services.validate_final_presentation_panel_ready(panel)
        fp_services.add_final_presentation_panel_member(
            panel=panel,
            user_id=self.head.pk,
            role=FYPFinalPresentationPanelMemberRole.HEAD,
            display_order=1,
            actor=self.coord,
        )
        with self.assertRaises(ValueError):
            fp_services.add_final_presentation_panel_member(
                panel=panel,
                user_id=self.head.pk,
                role=FYPFinalPresentationPanelMemberRole.MEMBER,
                display_order=2,
                actor=self.coord,
            )

    def test_one_active_assignment_per_workspace(self):
        self._create_assignment()
        panel2 = fp_services.create_final_presentation_panel(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            name="Panel B",
            user=self.coord,
        )
        fp_services.add_final_presentation_panel_member(
            panel=panel2,
            user_id=self.head.pk,
            role=FYPFinalPresentationPanelMemberRole.HEAD,
            display_order=1,
            actor=self.coord,
        )
        with self.assertRaises(ValueError):
            fp_services.assign_final_presentation_panel_to_workspace(
                workspace=self.workspace,
                panel=panel2,
                scheduled_date=self.scheduled_date,
                start_time=time(12, 0),
                user=self.coord,
            )

    def test_component_limits_and_negative_rejected(self):
        assignment = self._create_assignment()
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        submission = assignment.submissions.get(panel_member__user=self.head)
        with patch.object(fp_services.timezone, "localdate", return_value=self.scheduled_date):
            with self.assertRaises(ValueError):
                fp_services.save_final_panel_submission_draft(
                    submission,
                    _marks_payload(self.student.pk, tech="9"),
                    user=self.head,
                )
            with self.assertRaises(ValueError):
                fp_services.save_final_panel_submission_draft(
                    submission,
                    _marks_payload(self.student.pk, qa="-1"),
                    user=self.head,
                )

    def test_date_gating_blocks_before_scheduled_date(self):
        assignment = self._create_assignment()
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        submission = assignment.submissions.get(panel_member__user=self.head)
        with self.assertRaises(ValueError):
            fp_services.save_final_panel_submission_draft(
                submission,
                _marks_payload(self.student.pk),
                user=self.head,
            )

    def test_external_token_hash_only_and_revoke_regenerate(self):
        assignment = self._create_assignment()
        external_member, token_result = fp_services.add_external_final_panel_member(
            assignment=assignment,
            name="Eng. External",
            user=self.coord,
        )
        self.assertNotEqual(external_member.access_token_hash, token_result.raw_token)
        self.assertTrue(external_member.access_token_hash)
        old_token = token_result.raw_token
        c = Client()
        r = c.get(reverse("final_year_projects:external_final_presentation", args=[old_token]))
        self.assertEqual(r.status_code, 200)
        new_result = fp_services.regenerate_external_final_panel_link(
            external_member=external_member,
            user=self.coord,
        )
        r_old = c.get(reverse("final_year_projects:external_final_presentation", args=[old_token]))
        self.assertEqual(r_old.status_code, 403)
        r_new = c.get(reverse("final_year_projects:external_final_presentation", args=[new_result.raw_token]))
        self.assertEqual(r_new.status_code, 200)
        fp_services.revoke_external_final_panel_link(external_member=external_member, user=self.coord)
        r_revoked = c.get(reverse("final_year_projects:external_final_presentation", args=[new_result.raw_token]))
        self.assertEqual(r_revoked.status_code, 403)

    def test_external_included_in_average_and_signature_map(self):
        assignment = self._create_assignment()
        external_member, token_result = fp_services.add_external_final_panel_member(
            assignment=assignment,
            name="Eng. External",
            user=self.coord,
        )
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        head_sub = assignment.submissions.get(panel_member__user=self.head)
        member_sub = assignment.submissions.get(panel_member__user=self.member)
        external_sub = assignment.submissions.get(external_member=external_member)
        with patch.object(fp_services.timezone, "localdate", return_value=self.scheduled_date):
            fp_services.submit_final_panel_submission(
                head_sub,
                _marks_payload(self.student.pk, tech="8", qa="10", poster="5"),
                user=self.head,
            )
            fp_services.submit_final_panel_submission(
                member_sub,
                _marks_payload(self.student.pk, tech="6", qa="8", poster="3", comments="Member view"),
                user=self.member,
            )
            fp_services.submit_final_panel_submission(
                external_sub,
                _marks_payload(
                    self.student.pk,
                    tech="4",
                    qa="6",
                    poster="1",
                    comments="External view",
                    signer="Eng. External",
                ),
                external_member=external_member,
            )
        rows = fp_services.calculate_final_presentation_averages(assignment)
        self.assertEqual(rows[0]["technical_skills_mark"], Decimal("6.00"))
        merged = fp_services.merge_final_presentation_panel_comments(assignment)
        self.assertIn("External Panel", merged)
        sig_map = fp_services.get_final_presentation_signature_map(assignment)
        self.assertEqual(sig_map["external_panel_name"], "Eng. External")

    def test_finalize_blocked_without_plan_and_when_excluded(self):
        assignment = self._create_assignment()
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        self._submit_all(assignment)
        with self.assertRaises(ValueError):
            fp_services.finalize_final_presentation_assignment(assignment=assignment, user=self.head)
        self._approve_plan()
        assessment = fp_services.finalize_final_presentation_assignment(
            assignment=assignment, user=self.head
        )
        self.assertEqual(assessment.student_marks.count(), 1)

    def test_excluded_plan_blocks_setup_for_normal_users(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        plan.items.filter(task_type=FYPAssessmentTaskType.FINAL_PRESENTATION_POSTER).delete()
        _complete_plan_for_submit(plan, self.upc)
        plan_services.submit_assessment_plan(plan=plan, user=self.upc)
        plan_services.approve_assessment_plan(plan=plan, user=self.hou)
        self.assertFalse(fyp_perm.user_may_assign_final_presentation_panel(self.coord, self.workspace))

    def _submit_all(self, assignment, *, on_date=None, include_external=True):
        on_date = on_date or self.scheduled_date
        with patch.object(fp_services.timezone, "localdate", return_value=on_date):
            for submission in assignment.submissions.select_related("panel_member__user", "external_member"):
                if submission.external_member_id and not include_external:
                    continue
                if submission.external_member_id:
                    fp_services.submit_final_panel_submission(
                        submission,
                        _marks_payload(self.student.pk, signer=submission.external_member.name),
                        external_member=submission.external_member,
                    )
                else:
                    fp_services.submit_final_panel_submission(
                        submission,
                        _marks_payload(
                            self.student.pk,
                            signer=f"Signed {submission.panel_member.user.username}",
                        ),
                        user=submission.panel_member.user,
                    )

    def test_tasks_created_not_for_external_and_schedule_change_no_duplicate(self):
        assignment = self._create_assignment()
        fp_services.add_external_final_panel_member(
            assignment=assignment,
            name="Eng. External",
            user=self.coord,
        )
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        self.assertEqual(
            Task.objects.filter(task_type=TASK_FINAL_MARKS, status="TODO").count(),
            2,
        )
        before = Task.objects.filter(task_type=TASK_FINAL_MARKS).count()
        fp_services.update_final_presentation_assignment_schedule(
            assignment=assignment,
            scheduled_date=self.scheduled_date + timedelta(days=2),
            start_time=time(14, 0),
            user=self.coord,
        )
        self.assertEqual(Task.objects.filter(task_type=TASK_FINAL_MARKS).count(), before)

    def test_permissions_and_external_scoped_access(self):
        assignment = self._create_assignment()
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        submission = assignment.submissions.get(panel_member__user=self.head)
        self.assertFalse(fyp_perm.user_may_edit_final_presentation_submission(self.sup, submission))
        self.assertTrue(fyp_perm.user_may_view_final_presentation_assignment(self.sup, assignment))
        self.assertFalse(
            fyp_perm.user_may_manage_final_presentation_panels(
                self.other_coord, self.tpl, ProjectCoordinatorLevel.BTECH_B
            )
        )
        external_member, token_result = fp_services.add_external_final_panel_member(
            assignment=assignment,
            name="Eng. External",
            user=self.coord,
        )
        external_sub = assignment.submissions.get(external_member=external_member)
        self.assertFalse(
            fyp_perm.user_may_edit_final_presentation_submission(self.head, external_sub)
        )
        c = Client()
        r = c.get(reverse("final_year_projects:external_final_presentation", args=[token_result.raw_token]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "FYP home")
        c.force_login(self.head)
        r2 = c.get(reverse("final_year_projects:final_submission_edit", args=[external_sub.pk]))
        self.assertEqual(r2.status_code, 200)
        self.assertNotContains(r2, "Sign and submit")

    def test_workspace_detail_submission_pages_and_finalize_ui(self):
        self._approve_plan()
        assignment = self._create_assignment()
        external_member, token_result = fp_services.add_external_final_panel_member(
            assignment=assignment,
            name="Eng. External",
            user=self.coord,
        )
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        submission = assignment.submissions.get(panel_member__user=self.head)
        c = Client()
        c.force_login(self.coord)
        r = c.get(reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk]))
        self.assertContains(r, "Final Presentation / Poster")
        self.assertContains(r, "View final presentation / poster")
        detail_r = c.get(
            reverse("final_year_projects:final_presentation_detail", args=[self.workspace.pk])
        )
        self.assertContains(detail_r, "Final presentation setup")
        c.force_login(self.head)
        with patch.object(fp_services.timezone, "localdate", return_value=self.scheduled_date):
            r2 = c.get(reverse("final_year_projects:final_submission_edit", args=[submission.pk]))
        self.assertContains(r2, "Technical Skills / 8")
        self.assertContains(r2, "Poster / 5")
        self.assertContains(r2, "Sign and submit")
        self.assertNotContains(r2, "final grade")
        self._submit_all(assignment)
        c.force_login(self.head)
        r3 = c.get(reverse("final_year_projects:final_assignment_detail", args=[assignment.pk]))
        self.assertContains(r3, "Averaged marks preview")
        self.assertContains(r3, "External Panel")
        c = Client()
        with patch.object(fp_services.timezone, "localdate", return_value=self.scheduled_date):
            r4 = c.get(reverse("final_year_projects:external_final_presentation", args=[token_result.raw_token]))
        self.assertContains(r4, "Technical Skills / 8")
        self.assertNotContains(r4, "dashboard")

    def test_submitted_submission_read_only_and_task_completes(self):
        assignment = self._create_assignment()
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        submission = assignment.submissions.get(panel_member__user=self.head)
        with patch.object(fp_services.timezone, "localdate", return_value=self.scheduled_date):
            fp_services.submit_final_panel_submission(
                submission,
                _marks_payload(self.student.pk),
                user=self.head,
            )
        with self.assertRaises(ValueError):
            fp_services.save_final_panel_submission_draft(
                submission, _marks_payload(self.student.pk), user=self.head
            )
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_FINAL_MARKS,
                assigned_to=self.head,
                status="DONE",
                payload__fyp_final_submission_id=submission.pk,
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action="FYP_FINAL_PRESENTATION_MARKS_SUBMITTED").exists()
        )

    def test_finalize_blocked_if_external_missing(self):
        self._approve_plan()
        assignment = self._create_assignment()
        fp_services.add_external_final_panel_member(
            assignment=assignment,
            name="Eng. External",
            user=self.coord,
        )
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        self._submit_all(assignment, include_external=False)
        with self.assertRaises(ValueError):
            fp_services.finalize_final_presentation_assignment(assignment=assignment, user=self.head)

    def test_date_change_updates_gating(self):
        assignment = self._create_assignment()
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        new_date = self.scheduled_date + timedelta(days=3)
        fp_services.update_final_presentation_assignment_schedule(
            assignment=assignment,
            scheduled_date=new_date,
            start_time=time(14, 0),
            user=self.coord,
        )
        submission = assignment.submissions.get(panel_member__user=self.head)
        with patch.object(fp_services.timezone, "localdate", return_value=self.scheduled_date):
            with self.assertRaises(ValueError):
                fp_services.save_final_panel_submission_draft(
                    submission, _marks_payload(self.student.pk), user=self.head
                )
        with patch.object(fp_services.timezone, "localdate", return_value=new_date):
            fp_services.save_final_panel_submission_draft(
                submission,
                _marks_payload(self.student.pk, tech="5"),
                user=self.head,
            )
