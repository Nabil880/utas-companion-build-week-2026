"""FYP Phase C6I — Final Assessment Record lock / readiness."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import assessment_plan_services as plan_services
from apps.final_year_projects import final_assessment_record_services as record_services
from apps.final_year_projects import final_assessment_summary as fa_summary
from apps.final_year_projects import logbook_assessment_services as la_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import report_review_services as rr_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import supervisor_assessment_services as sa_services
from apps.final_year_projects.models import (
    FYPAssessmentTaskType,
    FYPProjectFinalPresentationAssessment,
    FYPProjectFinalPresentationAssessmentStatus,
    FYPProjectFinalPresentationStudentMark,
    FYPProjectFinalAssessmentRecordStatus,
    FYPProjectFinalAssessmentStudentTotal,
    FYPProjectInterimPresentationAssessment,
    FYPProjectInterimPresentationAssessmentStatus,
    FYPProjectInterimPresentationStudentMark,
    FYPProjectReportReviewStatus,
    FYPProjectSupervisorAssessmentStatus,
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
class FYPFinalAssessmentRecordC6ITests(TestCase):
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
        cls.pc = User.objects.create_user("c6i_pc", "c6i_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6i_upc", "c6i_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6i_coord", "c6i_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6i_sup", "c6i_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6i_hou", "c6i_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6i_upc_s", "c6i_upc_s@test.edu", "pass")
        cls.superuser = User.objects.create_superuser("c6i_admin", "c6i_admin@test.edu", "pass")
        cls.student_user = User.objects.create_user("c6i_student", "c6i_student@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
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
        cls.proposal.title = "C6I Final Assessment Record Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6I-1",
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

    def _finalize_logbook(self, score=Decimal("4.5")):
        self._approve_plan()
        assessment, _ = la_services.get_or_create_logbook_assessment(
            self.workspace, user=self.coord
        )
        la_services.update_logbook_assessment(
            assessment, {"score": score}, user=self.coord
        )
        la_services.finalize_logbook_assessment(assessment, user=self.coord)

    def _finalize_supervisor(self, total=Decimal("38")):
        assessment, _ = sa_services.get_or_create_supervisor_assessment(
            self.workspace, user=self.sup
        )
        row = assessment.student_marks.get(proposal_student=self.student)
        row.task_1_mark = row.task_2_mark = row.task_3_mark = row.task_4_mark = Decimal("8")
        row.final_report_mark = Decimal("6")
        row.total_mark = total
        row.save()
        assessment.status = FYPProjectSupervisorAssessmentStatus.FINALIZED
        assessment.finalized_at = timezone.now()
        assessment.save()

    def _finalize_interim(self, total=Decimal("8.5")):
        assessment = FYPProjectInterimPresentationAssessment.objects.create(
            workspace=self.workspace,
            status=FYPProjectInterimPresentationAssessmentStatus.FINALIZED,
            finalized_at=timezone.now(),
        )
        FYPProjectInterimPresentationStudentMark.objects.create(
            assessment=assessment,
            proposal_student=self.student,
            student_id_snapshot=self.student.student_id,
            student_name_snapshot=self.student.student_name,
            total_mark=total,
        )

    def _finalize_final_presentation(self, total=Decimal("26")):
        assessment = FYPProjectFinalPresentationAssessment.objects.create(
            workspace=self.workspace,
            status=FYPProjectFinalPresentationAssessmentStatus.FINALIZED,
            finalized_at=timezone.now(),
        )
        FYPProjectFinalPresentationStudentMark.objects.create(
            assessment=assessment,
            proposal_student=self.student,
            student_id_snapshot=self.student.student_id,
            student_name_snapshot=self.student.student_name,
            total_mark=total,
        )

    def _finalize_report_review(self, total=Decimal("13")):
        report_review, _ = rr_services.get_or_create_report_review(
            self.workspace, user=self.coord
        )
        row = report_review.student_marks.get(proposal_student=self.student)
        row.chapter_section_mark = Decimal("7")
        row.spelling_mark = Decimal("2")
        row.structure_formatting_mark = Decimal("2")
        row.citations_references_mark = Decimal("2")
        row.total_mark = total
        row.save()
        report_review.status = FYPProjectReportReviewStatus.FINALIZED
        report_review.reviewer_2_finalized_at = timezone.now()
        report_review.save()

    def _finalize_all_components(self):
        self._finalize_logbook()
        self._finalize_supervisor()
        self._finalize_interim()
        self._finalize_final_presentation()
        self._finalize_report_review()

    def _summary_url(self):
        return reverse("final_year_projects:final_assessment_summary", args=[self.workspace.pk])

    def _refresh_url(self):
        return reverse(
            "final_year_projects:final_assessment_record_refresh",
            args=[self.workspace.pk],
        )

    def _lock_url(self):
        return reverse(
            "final_year_projects:final_assessment_record_lock",
            args=[self.workspace.pk],
        )

    def _workspace_url(self):
        return reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])

    def test_record_created_on_refresh(self):
        self.client.force_login(self.pc)
        response = self.client.post(self._refresh_url())
        self.assertEqual(response.status_code, 302)
        self.assertTrue(hasattr(self.workspace, "final_assessment_record"))

    def test_not_ready_when_logbook_missing(self):
        readiness = record_services.evaluate_final_assessment_readiness(self.workspace)
        self.assertFalse(readiness["is_ready_to_lock"])
        self.assertIn("Project Logbook score is not finalized.", readiness["missing_items"])

    def test_not_ready_when_supervisor_missing(self):
        self._finalize_logbook()
        readiness = record_services.evaluate_final_assessment_readiness(self.workspace)
        self.assertIn("Supervisor Assessment is not finalized.", readiness["missing_items"])

    def test_not_ready_when_interim_missing(self):
        self._finalize_logbook()
        self._finalize_supervisor()
        readiness = record_services.evaluate_final_assessment_readiness(self.workspace)
        self.assertIn("Interim Presentation is not finalized.", readiness["missing_items"])

    def test_not_ready_when_final_presentation_missing(self):
        self._finalize_logbook()
        self._finalize_supervisor()
        self._finalize_interim()
        readiness = record_services.evaluate_final_assessment_readiness(self.workspace)
        self.assertIn("Final Presentation / Poster is not finalized.", readiness["missing_items"])

    def test_not_ready_when_report_review_missing(self):
        self._finalize_logbook()
        self._finalize_supervisor()
        self._finalize_interim()
        self._finalize_final_presentation()
        readiness = record_services.evaluate_final_assessment_readiness(self.workspace)
        self.assertIn("Report Review is not finalized.", readiness["missing_items"])

    def test_not_ready_when_assessment_plan_pending(self):
        plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        la_assessment, _ = la_services.get_or_create_logbook_assessment(
            self.workspace, user=self.superuser
        )
        la_services.update_logbook_assessment(
            la_assessment, {"score": "4"}, user=self.superuser
        )
        la_services.finalize_logbook_assessment(la_assessment, user=self.superuser)
        self._finalize_supervisor()
        self._finalize_interim()
        self._finalize_final_presentation()
        self._finalize_report_review()
        readiness = record_services.evaluate_final_assessment_readiness(self.workspace)
        self.assertIn("Assessment task plan is not approved.", readiness["missing_items"])

    def test_not_ready_when_plan_excludes_required_component(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        plan.items.filter(task_type=FYPAssessmentTaskType.LOGBOOK).delete()
        _complete_plan_for_submit(plan, self.upc)
        plan_services.submit_assessment_plan(plan=plan, user=self.upc)
        plan_services.approve_assessment_plan(plan=plan, user=self.hou)
        self._finalize_supervisor()
        self._finalize_interim()
        self._finalize_final_presentation()
        self._finalize_report_review()
        readiness = record_services.evaluate_final_assessment_readiness(self.workspace)
        self.assertTrue(
            any("Assessment task plan does not include" in item for item in readiness["missing_items"])
        )
        self.assertIn("Project Logbook score is not finalized.", readiness["missing_items"])

    def test_ready_when_all_components_finalized_and_plan_approved(self):
        self._finalize_all_components()
        readiness = record_services.evaluate_final_assessment_readiness(self.workspace)
        self.assertTrue(readiness["is_ready_to_lock"])
        self.assertEqual(readiness["missing_items"], [])

    def test_preview_sync_creates_student_total_rows(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.pc
        )
        record_services.sync_final_assessment_record_preview(record, user=self.pc)
        row = record.student_totals.get()
        self.assertEqual(row.total_mark, Decimal("90"))
        self.assertEqual(row.total_max, Decimal("100"))

    def test_totals_equal_component_sum(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.pc
        )
        record_services.sync_final_assessment_record_preview(record, user=self.pc)
        row = record.student_totals.get()
        expected = (
            row.logbook_mark
            + row.supervisor_mark
            + row.interim_mark
            + row.final_presentation_mark
            + row.report_review_mark
        )
        self.assertEqual(row.total_mark, expected)

    def test_locked_record_snapshot_stable_after_component_change(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.pc
        )
        record_services.sync_final_assessment_record_preview(record, user=self.pc)
        record_services.lock_final_assessment_record(
            record,
            user=self.pc,
            notes="Ready for future official output.",
        )
        locked_total = record.student_totals.get().total_mark
        sa = self.workspace.supervisor_assessment
        row = sa.student_marks.get()
        row.total_mark = Decimal("30")
        row.save()
        live_row = fa_summary.get_student_final_assessment_rows(self.workspace)[0]
        self.assertNotEqual(live_row["available_total"], locked_total)
        record.refresh_from_db()
        self.assertEqual(record.student_totals.get().total_mark, locked_total)

    def test_supervisor_view_only(self):
        self.client.force_login(self.sup)
        self.assertEqual(self.client.get(self._summary_url()).status_code, 200)
        self.assertFalse(
            fyp_perm.user_may_prepare_final_assessment_record(self.sup, self.workspace)
        )
        self.assertEqual(self.client.post(self._refresh_url()).status_code, 403)

    def test_level_pc_can_refresh_not_lock(self):
        self._finalize_all_components()
        self.assertTrue(
            fyp_perm.user_may_prepare_final_assessment_record(self.coord, self.workspace)
        )
        self.assertFalse(
            fyp_perm.user_may_lock_final_assessment_record(
                self.coord,
                record_services.get_or_create_final_assessment_record(
                    self.workspace, user=self.coord
                )[0],
            )
        )
        self.client.force_login(self.coord)
        self.assertEqual(self.client.post(self._refresh_url()).status_code, 302)

    def test_pc_can_refresh_and_lock(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.pc
        )
        record_services.sync_final_assessment_record_preview(record, user=self.pc)
        self.assertTrue(fyp_perm.user_may_lock_final_assessment_record(self.pc, record))

    def test_upc_can_refresh_and_lock(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.upc
        )
        record_services.sync_final_assessment_record_preview(record, user=self.upc)
        self.assertTrue(fyp_perm.user_may_lock_final_assessment_record(self.upc, record))

    def test_hou_read_only(self):
        self.client.force_login(self.hou)
        self.assertEqual(self.client.get(self._summary_url()).status_code, 200)
        self.assertEqual(self.client.post(self._refresh_url()).status_code, 403)

    def test_cross_branch_denied(self):
        self.client.force_login(self.upc_s)
        self.assertEqual(self.client.get(self._summary_url()).status_code, 403)

    def test_students_denied(self):
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(self._summary_url()).status_code, 403)

    def test_superuser_full_support(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.superuser
        )
        record_services.sync_final_assessment_record_preview(record, user=self.superuser)
        record_services.lock_final_assessment_record(record, user=self.superuser)

    def test_lock_blocked_when_not_ready(self):
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.pc
        )
        with self.assertRaises(ValueError):
            record_services.lock_final_assessment_record(record, user=self.pc)

    def test_lock_requires_confirmation_phrase(self):
        self._finalize_all_components()
        self.client.force_login(self.pc)
        self.client.post(self._refresh_url())
        response = self.client.post(
            self._lock_url(),
            {"confirmation_phrase": "WRONG", "notes": ""},
        )
        self.assertEqual(response.status_code, 200)
        record = self.workspace.final_assessment_record
        self.assertNotEqual(record.status, FYPProjectFinalAssessmentRecordStatus.LOCKED)

    def test_lock_succeeds_when_ready(self):
        self._finalize_all_components()
        self.client.force_login(self.pc)
        self.client.post(self._refresh_url())
        response = self.client.post(
            self._lock_url(),
            {
                "confirmation_phrase": record_services.LOCK_CONFIRMATION_PHRASE,
                "notes": "Locked after review.",
            },
        )
        self.assertEqual(response.status_code, 302)
        record = self.workspace.final_assessment_record
        self.assertEqual(record.status, FYPProjectFinalAssessmentRecordStatus.LOCKED)
        self.assertEqual(record.student_totals.count(), 1)

    def test_locked_record_read_only(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.pc
        )
        record_services.sync_final_assessment_record_preview(record, user=self.pc)
        record_services.lock_final_assessment_record(record, user=self.pc)
        with self.assertRaises(ValueError):
            record_services.sync_final_assessment_record_preview(record, user=self.pc)
        with self.assertRaises(ValueError):
            record_services.lock_final_assessment_record(record, user=self.pc)

    def test_second_lock_does_not_duplicate_rows(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.pc
        )
        record_services.sync_final_assessment_record_preview(record, user=self.pc)
        record_services.lock_final_assessment_record(record, user=self.pc)
        count = FYPProjectFinalAssessmentStudentTotal.objects.filter(record=record).count()
        with self.assertRaises(ValueError):
            record_services.lock_final_assessment_record(record, user=self.pc)
        self.assertEqual(
            FYPProjectFinalAssessmentStudentTotal.objects.filter(record=record).count(),
            count,
        )

    def test_summary_page_shows_record_card(self):
        self._finalize_all_components()
        self.client.force_login(self.pc)
        response = self.client.get(self._summary_url())
        self.assertContains(response, "Final Assessment Record")
        self.assertContains(response, "Readiness checklist")

    def test_ready_state_shows_lock_action_for_pc(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.pc
        )
        record_services.sync_final_assessment_record_preview(record, user=self.pc)
        self.client.force_login(self.pc)
        response = self.client.get(self._summary_url())
        self.assertContains(response, "Lock final assessment record")

    def test_locked_state_shows_metadata(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.pc
        )
        record_services.sync_final_assessment_record_preview(record, user=self.pc)
        record_services.lock_final_assessment_record(record, user=self.pc)
        self.client.force_login(self.pc)
        response = self.client.get(self._summary_url())
        self.assertContains(response, "Locked")
        self.assertContains(response, "locked for future official output")
        self.assertNotContains(response, "Export")
        self.assertNotContains(response, "AuditLog")

    def test_workspace_detail_shows_record_status(self):
        self.client.force_login(self.pc)
        response = self.client.get(self._workspace_url())
        self.assertContains(response, "Final assessment summary")
        self.assertContains(response, "Final record:")
        self.assertContains(response, "Not prepared")

    def test_audit_actions_logged(self):
        self._finalize_all_components()
        record, _ = record_services.get_or_create_final_assessment_record(
            self.workspace, user=self.pc
        )
        record_services.sync_final_assessment_record_preview(record, user=self.pc)
        record_services.lock_final_assessment_record(record, user=self.pc)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_FINAL_ASSESSMENT_RECORD_CREATED",
                entity_id=str(record.pk),
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_FINAL_ASSESSMENT_RECORD_LOCKED",
                entity_id=str(record.pk),
            ).exists()
        )

    def test_full_100_total_in_summary_when_all_finalized(self):
        self._finalize_all_components()
        row = fa_summary.get_student_final_assessment_rows(self.workspace)[0]
        self.assertEqual(row["final_assessment_total_label"], "90 / 100")
