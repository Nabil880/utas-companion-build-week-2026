"""FYP Phase C6G — Final Assessment Summary / Rollup Preview."""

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
from apps.final_year_projects import final_assessment_summary as fa_summary
from apps.final_year_projects import logbook_assessment_services as la_services
from apps.final_year_projects import logbook_services as lb_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import report_review_services as rr_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import supervisor_assessment_services as sa_services
from apps.final_year_projects.models import (
    FYPProjectFinalPresentationAssessment,
    FYPProjectFinalPresentationAssessmentStatus,
    FYPProjectFinalPresentationStudentMark,
    FYPProjectInterimPresentationAssessment,
    FYPProjectInterimPresentationAssessmentStatus,
    FYPProjectInterimPresentationStudentMark,
    FYPProjectLogbookAssessmentStatus,
    FYPProjectReportReviewStatus,
    FYPProjectSupervisorAssessmentStatus,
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


def _sample_docx_file(name="report.docx"):
    return SimpleUploadedFile(name, b"PK fake docx bytes", content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@override_settings(**FYP_FLAGS)
class FYPFinalAssessmentSummaryC6GTests(TestCase):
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
        cls.pc = User.objects.create_user("c6g_pc", "c6g_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6g_upc", "c6g_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6g_coord", "c6g_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6g_sup", "c6g_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("c6g_other_sup", "c6g_other_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6g_hou", "c6g_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6g_upc_s", "c6g_upc_s@test.edu", "pass")
        cls.superuser = User.objects.create_superuser("c6g_admin", "c6g_admin@test.edu", "pass")
        cls.outsider = User.objects.create_user("c6g_outsider", "c6g_out@test.edu", "pass")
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
        cls.proposal.title = "C6G Assessment Summary Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6G-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.client = Client()

    def _summary_url(self, workspace=None):
        workspace = workspace or self.workspace
        return reverse("final_year_projects:final_assessment_summary", args=[workspace.pk])

    def _workspace_url(self):
        return reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])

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

    def _approve_plan(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        items = list(plan.items.order_by("sort_order", "pk"))
        for idx, item in enumerate(items):
            plan_services.update_assessment_plan_item(
                item=item,
                user=self.upc,
                description=(item.description or "").strip() or "Configured task description.",
                due_date=date.today() + timedelta(days=20 + idx),
            )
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
            assessment,
            {"score": score, "comments": "Consistent weekly entries."},
            user=self.coord,
        )
        la_services.finalize_logbook_assessment(assessment, user=self.coord)

    def _finalize_all_scored_components(self):
        self._finalize_supervisor()
        self._finalize_interim()
        self._finalize_final_presentation()
        self._finalize_report_review()

    def _finalize_all_components(self):
        self._finalize_logbook()
        self._finalize_all_scored_components()

    def test_summary_loads_for_active_workspace(self):
        summary = fa_summary.get_project_final_assessment_summary(self.workspace)
        self.assertEqual(summary["workspace_status_label"], "Incomplete")
        self.assertEqual(len(summary["components"]), 5)
        self.assertEqual(len(summary["student_rows"]), 1)

    def test_logbook_pending_and_evidence_count(self):
        lb_services.create_logbook_entry(
            workspace=self.workspace,
            user=self.sup,
            entry_date=date.today(),
            week_no=1,
            work_completed="Built prototype module.",
            issues_or_challenges="",
            next_actions="Continue testing.",
            supervisor_feedback="",
        )
        summary = fa_summary.get_project_final_assessment_summary(self.workspace)
        logbook = next(c for c in summary["components"] if c["key"] == "logbook")
        self.assertFalse(logbook["is_finalized"])
        self.assertEqual(logbook["entries_count"], 1)
        row = summary["student_rows"][0]
        self.assertEqual(row["components"]["logbook"]["display"], "Pending")
        self.assertIn("1 entries recorded", row["components"]["logbook"]["evidence_note"])

    def test_finalized_component_marks_appear_in_rollup(self):
        self._finalize_all_scored_components()
        summary = fa_summary.get_project_final_assessment_summary(self.workspace)
        row = summary["student_rows"][0]
        self.assertEqual(row["components"]["supervisor"]["display"], "38")
        self.assertEqual(row["components"]["interim"]["display"], "8.5")
        self.assertEqual(row["components"]["final_presentation"]["display"], "26")
        self.assertEqual(row["components"]["report_review"]["display"], "13")

    def test_available_total_sums_finalized_components_only(self):
        self._finalize_supervisor(Decimal("38"))
        self._finalize_interim(Decimal("8.5"))
        self._finalize_final_presentation(Decimal("26"))
        self._finalize_report_review(Decimal("13"))
        row = fa_summary.get_student_final_assessment_rows(self.workspace)[0]
        self.assertEqual(row["available_total"], Decimal("85.5"))
        self.assertEqual(row["available_max"], Decimal("95"))
        self.assertEqual(row["available_total_label"], "85.5 / 95")

    def test_logbook_finalized_score_appears_in_rollup(self):
        self._finalize_logbook(Decimal("4.5"))
        row = fa_summary.get_student_final_assessment_rows(self.workspace)[0]
        self.assertEqual(row["components"]["logbook"]["display"], "4.5")
        self.assertEqual(row["available_total"], Decimal("4.5"))
        self.assertEqual(row["available_max"], Decimal("5"))

    def test_full_assessment_remains_incomplete_without_logbook_score(self):
        self._finalize_all_scored_components()
        completion = fa_summary.calculate_workspace_completion_status(self.workspace)
        self.assertFalse(completion["is_complete"])
        self.assertEqual(completion["status_label"], "Incomplete")
        self.assertIn("Project Logbook mark is not finalized.", completion["notes"][0])

    def test_no_fake_100_total_without_logbook(self):
        self._finalize_all_scored_components()
        summary = fa_summary.get_project_final_assessment_summary(self.workspace)
        row = summary["student_rows"][0]
        self.assertNotEqual(row["available_max"], fa_summary.FULL_ASSESSMENT_MAX)
        self.assertNotIn("/ 100", row["available_total_label"])

    def test_full_100_total_when_all_five_finalized(self):
        self._finalize_all_components()
        row = fa_summary.get_student_final_assessment_rows(self.workspace)[0]
        self.assertTrue(row["is_full_assessment"])
        self.assertEqual(row["available_total"], Decimal("90"))
        self.assertEqual(row["final_assessment_total_label"], "90 / 100")
        completion = fa_summary.calculate_workspace_completion_status(self.workspace)
        self.assertTrue(completion["is_complete"])
        self.assertEqual(completion["status_label"], "Complete")

    def test_missing_components_show_pending(self):
        summary = fa_summary.get_project_final_assessment_summary(self.workspace)
        row = summary["student_rows"][0]
        self.assertEqual(row["components"]["supervisor"]["display"], "Pending")
        self.assertEqual(row["components"]["interim"]["display"], "Pending")
        self.assertEqual(row["components"]["final_presentation"]["display"], "Pending")
        self.assertEqual(row["components"]["report_review"]["display"], "Pending")

    def test_supervisor_can_view_own_workspace_summary(self):
        self.client.force_login(self.sup)
        response = self.client.get(self._summary_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Final assessment summary")

    def test_supervisor_cannot_view_other_workspace(self):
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
            student_id="C6G-2",
            student_name="Student Two",
        )
        other_workspace = FYPProjectWorkspace.objects.get(proposal=other_proposal)
        self.assertFalse(
            fyp_perm.user_may_view_final_assessment_summary(self.sup, other_workspace)
        )
        self.client.force_login(self.sup)
        response = self.client.get(self._summary_url(other_workspace))
        self.assertEqual(response.status_code, 403)

    def test_level_pc_and_pc_upc_permissions(self):
        self.assertTrue(fyp_perm.user_may_view_final_assessment_summary(self.coord, self.workspace))
        self.assertTrue(fyp_perm.user_may_view_final_assessment_summary(self.pc, self.workspace))
        self.assertTrue(fyp_perm.user_may_view_final_assessment_summary(self.upc, self.workspace))
        self.assertFalse(fyp_perm.user_may_view_final_assessment_summary(self.upc_s, self.workspace))

    def test_hou_read_only_and_outsider_denied(self):
        self.assertTrue(fyp_perm.user_may_view_final_assessment_summary(self.hou, self.workspace))
        self.client.force_login(self.hou)
        self.assertEqual(self.client.get(self._summary_url()).status_code, 200)
        self.assertFalse(fyp_perm.user_may_view_final_assessment_summary(self.outsider, self.workspace))

    def test_superuser_can_view(self):
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(self._summary_url()).status_code, 200)

    def test_workspace_detail_shows_summary_card(self):
        self.client.force_login(self.coord)
        response = self.client.get(self._workspace_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Final assessment summary")
        self.assertContains(response, "Open assessment summary")
        self.assertContains(
            response,
            reverse("final_year_projects:final_assessment_summary", args=[self.workspace.pk]),
        )

    def test_summary_page_ui_contract(self):
        self._finalize_all_scored_components()
        self.client.force_login(self.pc)
        response = self.client.get(self._summary_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Student assessment rollup")
        self.assertContains(response, "Project Logbook")
        self.assertContains(response, "No final grade, GPA")
        self.assertNotContains(response, "DOCX")
        self.assertNotContains(response, "AuditLog")
        self._finalize_logbook()
        response = self.client.get(self._summary_url())
        self.assertContains(response, "/ 100")
