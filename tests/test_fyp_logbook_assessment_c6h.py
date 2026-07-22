"""FYP Phase C6H / C6H.1 — Project Logbook mark scoring out of 5."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import assessment_plan_services as plan_services
from apps.final_year_projects import final_assessment_summary as fa_summary
from apps.final_year_projects import logbook_assessment_services as la_services
from apps.final_year_projects import logbook_services as lb_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPAssessmentTaskType,
    FYPProjectLogbookAssessment,
    FYPProjectLogbookAssessmentStatus,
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
class FYPLogbookAssessmentC6HTests(TestCase):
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
        cls.pc = User.objects.create_user("c6h_pc", "c6h_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6h_upc", "c6h_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6h_coord", "c6h_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6h_sup", "c6h_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("c6h_other_sup", "c6h_other@test.edu", "pass")
        cls.hou = User.objects.create_user("c6h_hou", "c6h_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6h_upc_s", "c6h_upc_s@test.edu", "pass")
        cls.superuser = User.objects.create_superuser("c6h_admin", "c6h_admin@test.edu", "pass")
        cls.student_user = User.objects.create_user("c6h_student", "c6h_student@test.edu", "pass")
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
        cls.proposal.title = "C6H Logbook Assessment Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6H-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.client = Client()

    def _approve_plan(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        plan_services.submit_assessment_plan(plan=plan, user=self.upc)
        plan_services.approve_assessment_plan(plan=plan, user=self.hou)
        self.tpl.refresh_from_db()
        return plan

    def _create_assessment(self, user=None):
        return la_services.get_or_create_logbook_assessment(
            self.workspace, user=user or self.coord
        )[0]

    def _other_level_workspace(self):
        other_assign = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_A,
            supervisor=self.other_sup,
            assigned_by=self.pc,
            required_proposal_count=1,
        )
        fyp_services.ensure_proposal_slots_for_assignment(other_assign)
        other_proposal = other_assign.proposals.get(slot=1)
        other_proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        other_proposal.save()
        from django.utils import timezone
        from apps.final_year_projects import hou_package_services as hou_pkg
        from apps.final_year_projects.models import FYPHoUProposalDecision

        other_proposal.selected_for_hou = True
        other_proposal.selected_for_hou_at = timezone.now()
        other_proposal.selected_for_hou_by = self.hou
        other_proposal.save(
            update_fields=[
                "selected_for_hou",
                "selected_for_hou_at",
                "selected_for_hou_by",
                "updated_at",
            ]
        )
        pkg_round = hou_pkg.current_hou_package_round(self.tpl)
        if hou_pkg.latest_hou_decision_for_proposal(other_proposal, round=pkg_round) is None:
            FYPHoUProposalDecision.objects.create(
                proposal=other_proposal,
                template=self.tpl,
                package_round=pkg_round,
                decision=FYPHoUProposalDecision.DECISION_APPROVED,
                decided_by=self.hou,
                decided_at=timezone.now(),
            )
        add_student_for_workspace_fixture(
            proposal=other_proposal,
            actor=self.other_sup,
            student_id="C6H-2",
            student_name="Student Two",
        )
        return FYPProjectWorkspace.objects.get(proposal=other_proposal)

    def _detail_url(self, workspace=None):
        workspace = workspace or self.workspace
        return reverse("final_year_projects:logbook_assessment_detail", args=[workspace.pk])

    def _edit_url(self, workspace=None):
        workspace = workspace or self.workspace
        return reverse("final_year_projects:logbook_assessment_edit", args=[workspace.pk])

    def _finalize_url(self, workspace=None):
        workspace = workspace or self.workspace
        return reverse("final_year_projects:logbook_assessment_finalize", args=[workspace.pk])

    def _workspace_url(self):
        return reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])

    def test_assessment_created_for_workspace(self):
        assessment = self._create_assessment()
        self.assertEqual(assessment.workspace_id, self.workspace.pk)
        self.assertEqual(assessment.status, FYPProjectLogbookAssessmentStatus.DRAFT)

    def test_one_assessment_per_workspace(self):
        self._create_assessment()
        assessment2, created = la_services.get_or_create_logbook_assessment(
            self.workspace, user=self.coord
        )
        self.assertFalse(created)
        self.assertEqual(
            FYPProjectLogbookAssessment.objects.filter(workspace=self.workspace).count(),
            1,
        )

    def test_score_cannot_exceed_five(self):
        with self.assertRaises(ValueError):
            la_services._parse_score("5.01")

    def test_score_cannot_be_negative(self):
        with self.assertRaises(ValueError):
            la_services._parse_score("-0.5")

    def test_draft_allows_blank_score(self):
        assessment = self._create_assessment()
        la_services.update_logbook_assessment(
            assessment,
            {"score": "", "comments": "Draft note only."},
            user=self.coord,
        )
        assessment.refresh_from_db()
        self.assertIsNone(assessment.score)

    def test_finalize_requires_score(self):
        assessment = self._create_assessment()
        with self.assertRaises(ValueError):
            la_services.finalize_logbook_assessment(assessment, user=self.coord)

    def test_finalized_assessment_locked(self):
        self._approve_plan()
        assessment = self._create_assessment()
        la_services.update_logbook_assessment(
            assessment,
            {"score": "4", "comments": "Good evidence trail."},
            user=self.coord,
        )
        la_services.finalize_logbook_assessment(assessment, user=self.coord)
        with self.assertRaises(ValueError):
            la_services.update_logbook_assessment(
                assessment,
                {"score": "3"},
                user=self.coord,
            )

    def test_evidence_summary_counts_entries(self):
        lb_services.create_logbook_entry(
            workspace=self.workspace,
            user=self.sup,
            entry_date=date.today(),
            week_no=1,
            work_completed="Built module.",
            issues_or_challenges="",
            next_actions="Continue testing.",
            supervisor_feedback="",
        )
        evidence = la_services.calculate_logbook_evidence_summary(self.workspace)
        self.assertEqual(evidence["total_entries"], 1)

    def test_zero_entries_warning(self):
        evidence = la_services.calculate_logbook_evidence_summary(self.workspace)
        self.assertTrue(evidence["no_entries_warning"])

    def test_supervisor_can_view_not_edit_or_finalize(self):
        self.assertTrue(fyp_perm.user_may_view_logbook_assessment(self.sup, self.workspace))
        self.assertFalse(fyp_perm.user_may_edit_logbook_assessment(self.sup, self.workspace))
        self.assertTrue(fyp_perm.user_may_create_logbook_entry(self.sup, self.workspace))
        with self.assertRaises(ValueError):
            la_services.get_or_create_logbook_assessment(self.workspace, user=self.sup)
        self.client.force_login(self.sup)
        self.assertEqual(self.client.get(self._detail_url()).status_code, 200)
        self.assertEqual(self.client.get(self._edit_url()).status_code, 302)

    def test_supervisor_still_manages_logbook_evidence(self):
        entry = lb_services.create_logbook_entry(
            workspace=self.workspace,
            user=self.sup,
            entry_date=date.today(),
            week_no=2,
            work_completed="Continued prototype work.",
            issues_or_challenges="",
            next_actions="Prepare demo.",
            supervisor_feedback="",
        )
        self.assertTrue(fyp_perm.user_may_edit_logbook_entry(self.sup, entry))

    def test_level_pc_can_create_edit_finalize_assigned_level(self):
        self._approve_plan()
        assessment = self._create_assessment(user=self.coord)
        la_services.update_logbook_assessment(
            assessment,
            {"score": "4.5", "comments": "Evidence reviewed."},
            user=self.coord,
        )
        la_services.finalize_logbook_assessment(assessment, user=self.coord)
        assessment.refresh_from_db()
        self.assertEqual(assessment.status, FYPProjectLogbookAssessmentStatus.FINALIZED)

    def test_level_pc_cannot_score_other_level(self):
        other_workspace = self._other_level_workspace()
        self.assertFalse(
            fyp_perm.user_may_edit_logbook_assessment(self.coord, other_workspace)
        )
        with self.assertRaises(ValueError):
            la_services.get_or_create_logbook_assessment(other_workspace, user=self.coord)

    def test_pc_can_create_edit_finalize_in_scope(self):
        self._approve_plan()
        assessment, _ = la_services.get_or_create_logbook_assessment(
            self.workspace, user=self.pc
        )
        la_services.update_logbook_assessment(
            assessment,
            {"score": "4"},
            user=self.pc,
        )
        la_services.finalize_logbook_assessment(assessment, user=self.pc)

    def test_upc_can_create_edit_finalize_in_scope(self):
        self._approve_plan()
        assessment, _ = la_services.get_or_create_logbook_assessment(
            self.workspace, user=self.upc
        )
        la_services.update_logbook_assessment(
            assessment,
            {"score": "3.5"},
            user=self.upc,
        )
        la_services.finalize_logbook_assessment(assessment, user=self.upc)

    def test_hou_read_only(self):
        self._create_assessment()
        self.client.force_login(self.hou)
        response = self.client.get(self._detail_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Edit draft score")

    def test_cross_branch_denied(self):
        self.client.force_login(self.upc_s)
        self.assertEqual(self.client.get(self._detail_url()).status_code, 403)

    def test_superuser_full_support(self):
        self._approve_plan()
        assessment = self._create_assessment(user=self.superuser)
        la_services.update_logbook_assessment(
            assessment,
            {"score": "5"},
            user=self.superuser,
        )
        la_services.finalize_logbook_assessment(assessment, user=self.superuser)

    def test_students_denied(self):
        self.assertFalse(fyp_perm.user_may_view_logbook_assessment(self.student_user, self.workspace))
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(self._detail_url()).status_code, 403)

    def test_pending_plan_allows_coordinator_draft(self):
        assessment = self._create_assessment()
        la_services.update_logbook_assessment(
            assessment,
            {"score": "3.5", "comments": "Draft while plan pending."},
            user=self.coord,
        )
        assessment.refresh_from_db()
        self.assertEqual(assessment.score, Decimal("3.5"))

    def test_pending_plan_blocks_finalization(self):
        assessment = self._create_assessment()
        la_services.update_logbook_assessment(
            assessment,
            {"score": "3.5"},
            user=self.coord,
        )
        with self.assertRaises(ValueError) as ctx:
            la_services.finalize_logbook_assessment(assessment, user=self.coord)
        self.assertIn("not approved yet", str(ctx.exception))

    def test_approved_plan_excluding_logbook_blocks_normal_users(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        plan.items.filter(task_type=FYPAssessmentTaskType.LOGBOOK).delete()
        _complete_plan_for_submit(plan, self.upc)
        plan_services.submit_assessment_plan(plan=plan, user=self.upc)
        plan_services.approve_assessment_plan(plan=plan, user=self.hou)
        self.client.force_login(self.coord)
        response = self.client.get(self._workspace_url())
        self.assertContains(response, "Project Logbook score")
        self.assertContains(response, "Excluded")
        self.assertNotContains(response, "Enter logbook score")
        detail = self.client.get(self._detail_url())
        self.assertContains(detail, "not included in the approved assessment task plan")

    def test_approved_plan_including_logbook_allows_coordinator_finalization(self):
        self._approve_plan()
        assessment = self._create_assessment()
        la_services.update_logbook_assessment(
            assessment,
            {"score": "4"},
            user=self.coord,
        )
        la_services.finalize_logbook_assessment(assessment, user=self.coord)
        self.assertEqual(
            la_services.get_workspace_logbook_assessment_summary(self.workspace)["status_label"],
            "Finalized",
        )

    def test_supervisor_workspace_detail_view_only(self):
        self.client.force_login(self.sup)
        response = self.client.get(self._workspace_url())
        self.assertContains(response, "Project Logbook score")
        self.assertContains(
            response,
            reverse("final_year_projects:logbook_assessment_detail", args=[self.workspace.pk]),
        )
        self.assertNotContains(response, "Enter logbook score")
        detail = self.client.get(self._detail_url())
        self.assertContains(detail, la_services.LOGBOOK_ASSESSMENT_OWNERSHIP_NOTE)

    def test_coordinator_workspace_detail_shows_enter_action(self):
        self.client.force_login(self.coord)
        response = self.client.get(self._workspace_url())
        self.assertContains(response, "Enter logbook score")
        detail = self.client.get(self._detail_url())
        self.assertContains(detail, la_services.LOGBOOK_ASSESSMENT_OWNERSHIP_NOTE)

    def test_edit_page_shows_evidence_guidance_and_ownership(self):
        self.client.force_login(self.coord)
        response = self.client.get(self._edit_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, la_services.LOGBOOK_ASSESSMENT_OWNERSHIP_NOTE)
        self.assertContains(response, la_services.LOGBOOK_ASSESSMENT_EDIT_GUIDANCE)
        self.assertContains(response, "Logbook score / 5")

    def test_finalize_flow_and_read_only_detail(self):
        self._approve_plan()
        self.client.force_login(self.coord)
        self.client.post(self._edit_url(), {"score": "4.25", "comments": "Solid weekly evidence."})
        response = self.client.post(self._finalize_url())
        self.assertEqual(response.status_code, 302)
        detail = self.client.get(self._detail_url())
        self.assertContains(detail, "Finalized")
        self.assertContains(detail, "4.25 / 5")
        self.assertNotContains(detail, "Edit draft score")

    def test_final_assessment_summary_includes_logbook_when_finalized(self):
        self._approve_plan()
        assessment = self._create_assessment()
        la_services.update_logbook_assessment(
            assessment,
            {"score": "4"},
            user=self.coord,
        )
        la_services.finalize_logbook_assessment(assessment, user=self.coord)
        row = fa_summary.get_student_final_assessment_rows(self.workspace)[0]
        self.assertEqual(row["components"]["logbook"]["display"], "4")

    def test_all_five_finalized_produces_100_total(self):
        from apps.final_year_projects import report_review_services as rr_services
        from apps.final_year_projects.models import (
            FYPProjectFinalPresentationAssessment,
            FYPProjectFinalPresentationAssessmentStatus,
            FYPProjectFinalPresentationStudentMark,
            FYPProjectInterimPresentationAssessment,
            FYPProjectInterimPresentationAssessmentStatus,
            FYPProjectInterimPresentationStudentMark,
            FYPProjectReportReviewStatus,
            FYPProjectSupervisorAssessmentStatus,
        )
        from apps.final_year_projects import supervisor_assessment_services as sa_services
        from django.utils import timezone

        self._approve_plan()
        assessment = self._create_assessment()
        la_services.update_logbook_assessment(assessment, {"score": "4.5"}, user=self.coord)
        la_services.finalize_logbook_assessment(assessment, user=self.coord)
        sa_assessment, _ = sa_services.get_or_create_supervisor_assessment(
            self.workspace, user=self.sup
        )
        row = sa_assessment.student_marks.get(proposal_student=self.student)
        row.task_1_mark = row.task_2_mark = row.task_3_mark = row.task_4_mark = Decimal("8")
        row.final_report_mark = Decimal("6")
        row.total_mark = Decimal("38")
        row.save()
        sa_assessment.status = FYPProjectSupervisorAssessmentStatus.FINALIZED
        sa_assessment.save()
        ip = FYPProjectInterimPresentationAssessment.objects.create(
            workspace=self.workspace,
            status=FYPProjectInterimPresentationAssessmentStatus.FINALIZED,
            finalized_at=timezone.now(),
        )
        FYPProjectInterimPresentationStudentMark.objects.create(
            assessment=ip,
            proposal_student=self.student,
            student_id_snapshot=self.student.student_id,
            student_name_snapshot=self.student.student_name,
            total_mark=Decimal("8.5"),
        )
        fp = FYPProjectFinalPresentationAssessment.objects.create(
            workspace=self.workspace,
            status=FYPProjectFinalPresentationAssessmentStatus.FINALIZED,
            finalized_at=timezone.now(),
        )
        FYPProjectFinalPresentationStudentMark.objects.create(
            assessment=fp,
            proposal_student=self.student,
            student_id_snapshot=self.student.student_id,
            student_name_snapshot=self.student.student_name,
            total_mark=Decimal("26"),
        )
        report_review, _ = rr_services.get_or_create_report_review(
            self.workspace, user=self.coord
        )
        rr_row = report_review.student_marks.get(proposal_student=self.student)
        rr_row.chapter_section_mark = Decimal("7")
        rr_row.spelling_mark = Decimal("2")
        rr_row.structure_formatting_mark = Decimal("2")
        rr_row.citations_references_mark = Decimal("2")
        rr_row.total_mark = Decimal("13")
        rr_row.save()
        report_review.status = FYPProjectReportReviewStatus.FINALIZED
        report_review.save()
        row = fa_summary.get_student_final_assessment_rows(self.workspace)[0]
        self.assertEqual(row["final_assessment_total_label"], "90 / 100")
        self.assertTrue(fa_summary.calculate_workspace_completion_status(self.workspace)["is_complete"])

    def test_audit_actions_logged_for_coordinator(self):
        self._approve_plan()
        assessment = self._create_assessment()
        la_services.update_logbook_assessment(
            assessment,
            {"score": "4"},
            user=self.coord,
        )
        la_services.finalize_logbook_assessment(assessment, user=self.coord)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_LOGBOOK_ASSESSMENT_FINALIZED",
                entity_id=str(assessment.pk),
            ).exists()
        )
