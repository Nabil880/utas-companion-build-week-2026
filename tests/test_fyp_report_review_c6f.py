"""FYP Phase C6F — AI-assisted Final Report Review (Reviewer 1 / Reviewer 2)."""

from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import assessment_plan_services as plan_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import report_review_services as rr_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    DEFAULT_REPORT_REVIEW_CHAPTER_CRITERIA,
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPProjectReportReview,
    FYPProjectReportReviewAIResultStatus,
    FYPProjectReportReviewStatus,
    FYPProjectWorkspace,
    FYPProposal,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
    REPORT_REVIEW_CHAPTER_SECTION_MAX,
    REPORT_REVIEW_TOTAL_MAX,
)

from tests.fyp_workspace_test_helpers import (
    add_student_for_workspace_fixture,
    hou_approve_proposal_for_student_assignment,
)
from apps.final_year_projects.report_review_extraction import EXTRACTION_FAILED_MESSAGE, ReportTextExtractionError
from apps.final_year_projects.tasks import TASK_REPORT_REVIEW_R1, TASK_REPORT_REVIEW_R2
from apps.workflows.models import AuditLog, Task

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
FYP_FLAGS = {
    "FYP_ENABLE_SUPERVISOR_PROPOSALS": True,
    "FYP_ENABLE_PANEL_REVIEW": False,
    "FYP_ENABLE_AI_PROPOSAL_REVIEW": True,
    "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW": True,
    "FYP_ENABLE_HOU_APPROVAL": True,
    "FYP_ENABLE_STUDENT_ASSIGNMENT": True,
    "FYP_REPORT_REVIEW_AI_PROVIDER": "mock",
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


def _reviewer_1_payload(student_pk, *, chapter="6", spelling="1", structure="2", citations="1"):
    return {
        f"student_{student_pk}_chapter_section_mark": chapter,
        f"student_{student_pk}_spelling_mark": spelling,
        f"student_{student_pk}_structure_formatting_mark": structure,
        f"student_{student_pk}_citations_references_mark": citations,
        "reviewer_1_comments": "Reviewer 1 confirmed AI suggestions with minor edits.",
    }


def _reviewer_2_payload(student_pk, *, chapter="7", spelling="2", structure="3", citations="2"):
    return {
        f"student_{student_pk}_chapter_section_mark": chapter,
        f"student_{student_pk}_spelling_mark": spelling,
        f"student_{student_pk}_structure_formatting_mark": structure,
        f"student_{student_pk}_citations_references_mark": citations,
        "reviewer_2_comments": "Reviewer 2 finalized report review marks.",
    }


def _sample_docx_file(name="report.docx"):
    return SimpleUploadedFile(name, b"PK fake docx bytes", content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@override_settings(**FYP_FLAGS)
class FYPReportReviewC6FTests(TestCase):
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
        cls.pc = User.objects.create_user("c6f_pc", "c6f_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6f_upc", "c6f_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6f_coord", "c6f_coord@test.edu", "pass")
        cls.other_coord = User.objects.create_user("c6f_other_coord", "c6f_other@test.edu", "pass")
        cls.sup = User.objects.create_user("c6f_sup", "c6f_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6f_hou", "c6f_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6f_upc_s", "c6f_upc_s@test.edu", "pass")
        cls.superuser = User.objects.create_superuser("c6f_admin", "c6f_admin@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.other_coord, cls.role_lec),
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
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_A,
            user=cls.other_coord,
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
        cls.proposal.title = "C6F Report Review Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6F-1",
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

    def _upload_and_ai(self, *, user=None):
        user = user or self.coord
        report_review, _ = rr_services.get_or_create_report_review(self.workspace, user=user)
        with patch(
            "apps.final_year_projects.report_review_services.extract_report_text_for_ai",
            return_value="Sample final report text for AI review.",
        ):
            rr_services.upload_report_file(
                report_review,
                _sample_docx_file(),
                user=user,
            )
            rr_services.request_ai_report_review(report_review, user=user)
        report_review.refresh_from_db()
        return report_review

    def test_default_criteria_set_created(self):
        criteria_set = rr_services.get_or_create_default_report_review_criteria_set(
            self.workspace, user=self.pc
        )
        self.assertEqual(criteria_set.chapter_section_max, Decimal("8"))
        self.assertEqual(criteria_set.total_max, Decimal(str(REPORT_REVIEW_TOTAL_MAX)))
        self.assertEqual(
            criteria_set.chapter_criteria.filter(is_active=True).count(),
            len(DEFAULT_REPORT_REVIEW_CHAPTER_CRITERIA),
        )

    def test_criteria_editable_by_pc_in_scope(self):
        criteria_set = rr_services.get_or_create_default_report_review_criteria_set(
            self.workspace, user=self.pc
        )
        criterion = criteria_set.chapter_criteria.first()
        rr_services.update_report_review_chapter_criterion(
            criterion,
            user=self.pc,
            title="Updated criterion title",
        )
        criterion.refresh_from_db()
        self.assertEqual(criterion.title, "Updated criterion title")

    def test_criteria_denied_cross_branch(self):
        criteria_set = rr_services.get_or_create_default_report_review_criteria_set(
            self.workspace, user=self.pc
        )
        criterion = criteria_set.chapter_criteria.first()
        self.assertFalse(
            fyp_perm.user_may_manage_report_review_criteria(self.upc_s, self.workspace)
        )
        with self.assertRaises(ValueError):
            rr_services.update_report_review_chapter_criterion(
                criterion,
                user=self.upc_s,
                title="Blocked",
            )

    def test_report_review_created_per_workspace(self):
        report_review, created = rr_services.get_or_create_report_review(
            self.workspace, user=self.coord
        )
        self.assertTrue(created)
        again, created_again = rr_services.get_or_create_report_review(self.workspace)
        self.assertFalse(created_again)
        self.assertEqual(report_review.pk, again.pk)
        self.assertEqual(FYPProjectReportReview.objects.filter(workspace=self.workspace).count(), 1)

    def test_report_upload_by_permitted_role(self):
        report_review, _ = rr_services.get_or_create_report_review(self.workspace, user=self.coord)
        rr_services.upload_report_file(report_review, _sample_docx_file(), user=self.coord)
        report_review.refresh_from_db()
        self.assertTrue(report_review.report_file)
        self.assertEqual(report_review.status, FYPProjectReportReviewStatus.REPORT_UPLOADED)

    @patch(
        "apps.final_year_projects.report_review_services.extract_report_text_for_ai",
        return_value="Extracted report text.",
    )
    def test_ai_request_after_successful_extraction(self, _mock_extract):
        report_review = self._upload_and_ai()
        self.assertEqual(report_review.status, FYPProjectReportReviewStatus.AI_REVIEW_COMPLETED)
        ai_result = report_review.ai_results.first()
        self.assertEqual(ai_result.status, FYPProjectReportReviewAIResultStatus.COMPLETED)
        self.assertTrue(ai_result.summary)
        self.assertFalse(ai_result.summary.lower().startswith("{"))
        mark_row = report_review.student_marks.get(proposal_student=self.student)
        self.assertIsNotNone(mark_row.ai_suggested_chapter_section_mark)
        self.assertIsNotNone(mark_row.ai_suggested_total_mark)

    def test_extraction_failure_safe_error(self):
        report_review, _ = rr_services.get_or_create_report_review(self.workspace, user=self.coord)
        rr_services.upload_report_file(report_review, _sample_docx_file(), user=self.coord)
        with patch(
            "apps.final_year_projects.report_review_services.extract_report_text_for_ai",
            side_effect=ReportTextExtractionError(EXTRACTION_FAILED_MESSAGE),
        ):
            rr_services.request_ai_report_review(report_review, user=self.coord)
        report_review.refresh_from_db()
        self.assertEqual(report_review.status, FYPProjectReportReviewStatus.AI_REVIEW_FAILED)
        self.assertEqual(report_review.ai_user_message, EXTRACTION_FAILED_MESSAGE)

    def test_ai_does_not_finalize_or_sign(self):
        report_review = self._upload_and_ai()
        self.assertNotEqual(report_review.status, FYPProjectReportReviewStatus.FINALIZED)
        self.assertFalse(report_review.reviewer_1_signature_name)
        self.assertFalse(report_review.reviewer_2_signature_name)

    def test_reviewer_1_task_after_ai_and_submit_creates_reviewer_2_task(self):
        report_review = self._upload_and_ai()
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_REPORT_REVIEW_R1,
                assigned_to=self.coord,
                status="TODO",
                payload__fyp_report_review_id=report_review.pk,
            ).exists()
        )
        rr_services.save_reviewer_1_draft(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
        )
        rr_services.submit_reviewer_1_review(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
            signature_name="Level PC One",
        )
        report_review.refresh_from_db()
        self.assertEqual(report_review.status, FYPProjectReportReviewStatus.REVIEWER_1_SUBMITTED)
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_REPORT_REVIEW_R1,
                payload__fyp_report_review_id=report_review.pk,
                status="TODO",
            ).exists()
        )
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_REPORT_REVIEW_R2,
                assigned_to=self.pc,
                status="TODO",
                payload__fyp_report_review_id=report_review.pk,
            ).exists()
        )

    def test_level_pc_cannot_review_other_level(self):
        other_sup = User.objects.create_user("c6f_other_sup", "c6f_other_sup@test.edu", "pass")
        _staff(
            other_sup,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=self.role_lec,
        )
        other_assign = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_A,
            supervisor=other_sup,
            assigned_by=self.pc,
            required_proposal_count=1,
        )
        fyp_services.ensure_proposal_slots_for_assignment(other_assign)
        other_proposal = other_assign.proposals.get(slot=1)
        other_proposal.title = "Other level project"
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
            actor=other_sup,
            student_id="C6F-2",
            student_name="Student Two",
        )
        other_workspace = FYPProjectWorkspace.objects.get(proposal=other_proposal)
        other_review, _ = rr_services.get_or_create_report_review(other_workspace, user=self.other_coord)
        other_review.status = FYPProjectReportReviewStatus.AI_REVIEW_COMPLETED
        other_review.save(update_fields=["status"])
        self.assertFalse(fyp_perm.user_may_perform_report_reviewer_1(self.coord, other_review))

    def test_reviewer_1_submit_requires_signature(self):
        report_review = self._upload_and_ai()
        rr_services.save_reviewer_1_draft(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
        )
        with self.assertRaises(ValueError):
            rr_services.submit_reviewer_1_review(
                report_review,
                _reviewer_1_payload(self.student.pk),
                user=self.coord,
                signature_name="",
            )

    def test_mark_validation_limits(self):
        report_review = self._upload_and_ai()
        report_review.status = FYPProjectReportReviewStatus.REVIEWER_1_SUBMITTED
        report_review.save(update_fields=["status"])
        with self.assertRaises(ValueError):
            rr_services.save_reviewer_2_draft(
                report_review,
                _reviewer_2_payload(self.student.pk, chapter="9"),
                user=self.pc,
            )
        with self.assertRaises(ValueError):
            rr_services.save_reviewer_2_draft(
                report_review,
                _reviewer_2_payload(self.student.pk, spelling="-1"),
                user=self.pc,
            )

    def test_finalization_requires_all_marks_and_locks_review(self):
        self._approve_plan()
        report_review = self._upload_and_ai()
        rr_services.save_reviewer_1_draft(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
        )
        rr_services.submit_reviewer_1_review(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
            signature_name="Level PC One",
        )
        rr_services.save_reviewer_2_draft(
            report_review,
            _reviewer_2_payload(self.student.pk),
            user=self.pc,
        )
        rr_services.finalize_report_review(
            report_review,
            _reviewer_2_payload(self.student.pk),
            user=self.pc,
            signature_name="Program Coordinator",
        )
        report_review.refresh_from_db()
        self.assertEqual(report_review.status, FYPProjectReportReviewStatus.FINALIZED)
        mark_row = report_review.student_marks.get(proposal_student=self.student)
        self.assertEqual(mark_row.total_mark, Decimal("14"))
        with self.assertRaises(ValueError):
            rr_services.save_reviewer_2_draft(
                report_review,
                _reviewer_2_payload(self.student.pk, chapter="1"),
                user=self.pc,
            )

    def test_supervisor_cannot_review_or_finalize(self):
        report_review = self._upload_and_ai()
        self.assertFalse(fyp_perm.user_may_perform_report_reviewer_1(self.sup, report_review))
        self.assertFalse(fyp_perm.user_may_finalize_report_review(self.sup, report_review))
        self.assertTrue(fyp_perm.user_may_view_report_review(self.sup, report_review))

    def test_upc_support_in_scope(self):
        self._approve_plan()
        report_review = self._upload_and_ai(user=self.upc)
        rr_services.save_reviewer_1_draft(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.upc,
        )
        rr_services.submit_reviewer_1_review(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.upc,
            signature_name="UPC Support",
        )
        rr_services.save_reviewer_2_draft(
            report_review,
            _reviewer_2_payload(self.student.pk),
            user=self.upc,
        )
        rr_services.finalize_report_review(
            report_review,
            _reviewer_2_payload(self.student.pk),
            user=self.upc,
            signature_name="UPC Support",
        )
        report_review.refresh_from_db()
        self.assertEqual(report_review.status, FYPProjectReportReviewStatus.FINALIZED)

    def test_pending_plan_allows_prep_blocks_finalize(self):
        report_review = self._upload_and_ai()
        rr_services.save_reviewer_1_draft(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
        )
        rr_services.submit_reviewer_1_review(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
            signature_name="Level PC One",
        )
        rr_services.save_reviewer_2_draft(
            report_review,
            _reviewer_2_payload(self.student.pk),
            user=self.pc,
        )
        with self.assertRaises(ValueError) as ctx:
            rr_services.finalize_report_review(
                report_review,
                _reviewer_2_payload(self.student.pk),
                user=self.pc,
                signature_name="Program Coordinator",
            )
        self.assertIn("not approved yet", str(ctx.exception))

    def test_approved_plan_excluding_report_review_blocks_normal_users(self):
        self._approve_plan()
        plan = plan_services.get_assessment_plan_for_template(self.tpl)
        plan.items.filter(task_type=FYPAssessmentTaskType.REPORT_REVIEW).delete()
        self.tpl.refresh_from_db()
        report_review, _ = rr_services.get_or_create_report_review(self.workspace, user=self.coord)
        with self.assertRaises(ValueError):
            rr_services.upload_report_file(report_review, _sample_docx_file(), user=self.coord)

    def test_reviewer_2_task_completes_on_finalization(self):
        self._approve_plan()
        report_review = self._upload_and_ai()
        rr_services.save_reviewer_1_draft(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
        )
        rr_services.submit_reviewer_1_review(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
            signature_name="Level PC One",
        )
        rr_services.save_reviewer_2_draft(
            report_review,
            _reviewer_2_payload(self.student.pk),
            user=self.pc,
        )
        rr_services.finalize_report_review(
            report_review,
            _reviewer_2_payload(self.student.pk),
            user=self.pc,
            signature_name="Program Coordinator",
        )
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_REPORT_REVIEW_R2,
                payload__fyp_report_review_id=report_review.pk,
                status="TODO",
            ).exists()
        )

    def test_audit_actions_created_without_raw_report_text(self):
        report_review = self._upload_and_ai()
        logs = AuditLog.objects.filter(
            action__startswith="FYP_REPORT_REVIEW_",
            entity_id=str(report_review.pk),
        )
        self.assertTrue(logs.filter(action="FYP_REPORT_REVIEW_AI_COMPLETED").exists())
        for entry in logs:
            self.assertNotIn("Sample final report text", str(entry.after or ""))

    def test_workspace_detail_shows_report_review_section(self):
        self.client.force_login(self.coord)
        response = self.client.get(
            reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Report Review")
        self.assertContains(response, "Open report review")
        self.assertNotContains(response, "Report Review: Coming later")

    def test_detail_page_shows_statuses_not_raw_json(self):
        report_review = self._upload_and_ai()
        self.client.force_login(self.coord)
        response = self.client.get(
            reverse("final_year_projects:report_review_detail", args=[self.workspace.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "AI advisory summary")
        self.assertContains(response, "Reviewer 1")
        self.assertNotContains(response, "human_review_required")
        self.assertNotContains(response, "AuditLog")

    def test_reviewer_pages_show_expected_guidance(self):
        report_review = self._upload_and_ai()
        self.client.force_login(self.coord)
        r1 = self.client.get(
            reverse("final_year_projects:report_review_reviewer_1", args=[self.workspace.pk])
        )
        self.assertEqual(r1.status_code, 200)
        self.assertContains(r1, "Chapter section criteria")
        self.assertContains(r1, "AI:")
        rr_services.save_reviewer_1_draft(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
        )
        rr_services.submit_reviewer_1_review(
            report_review,
            _reviewer_1_payload(self.student.pk),
            user=self.coord,
            signature_name="Level PC One",
        )
        self.client.force_login(self.pc)
        r2 = self.client.get(
            reverse("final_year_projects:report_review_reviewer_2", args=[self.workspace.pk])
        )
        self.assertEqual(r2.status_code, 200)
        self.assertContains(r2, "Reviewer 1 input")
        self.assertNotContains(r2, "DOCX export")
        self.assertNotContains(r2, "final grade")

    def test_chapter_section_max_constant(self):
        self.assertEqual(REPORT_REVIEW_CHAPTER_SECTION_MAX, 8)
        self.assertEqual(REPORT_REVIEW_TOTAL_MAX, 15)
