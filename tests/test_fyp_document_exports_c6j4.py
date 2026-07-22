"""FYP Phase C6J4 — Report Review Committee Final Report Marks DOCX export."""

from __future__ import annotations

import io
import json
import shutil
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from docx import Document

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import assessment_plan_services as plan_services
from apps.final_year_projects import document_contexts as doc_contexts
from apps.final_year_projects import document_exports as doc_exports
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import report_review_services as rr_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPProjectReportReviewStatus,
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
    "FYP_ENABLE_DOCX_EXPORT": True,
    "FYP_REPORT_REVIEW_AI_PROVIDER": "mock",
}
REPORT_REVIEW_MARKS_PLACEHOLDERS = (
    "{{ department }}",
    "{{ unit_name }}",
    "{{ specialization_name }}",
    "{{ course_code }}",
    "{{ course_name }}",
    "{{ semester }}",
    "{{ academic_year }}",
    "{{ group_no }}",
    "{{ supervisor_name }}",
    "{{ project_title }}",
    "{{ assessment_date }}",
    "{{ chapter_1_4_name }}",
    "{{ chapter_2_5_name }}",
    "{{ chapter_3_6_name }}",
    "{{ student_1_id }}",
    "{{ student_1_name }}",
    "{{ student_1_chapter_1_4_mark }}",
    "{{ student_1_chapter_2_5_mark }}",
    "{{ student_1_chapter_3_6_mark }}",
    "{{ student_1_spelling_mark }}",
    "{{ student_1_structure_formatting_mark }}",
    "{{ student_1_citations_references_mark }}",
    "{{ student_1_report_review_total }}",
    "{{ student_2_id }}",
    "{{ student_2_name }}",
    "{{ student_2_chapter_1_4_mark }}",
    "{{ student_2_chapter_2_5_mark }}",
    "{{ student_2_chapter_3_6_mark }}",
    "{{ student_2_spelling_mark }}",
    "{{ student_2_structure_formatting_mark }}",
    "{{ student_2_citations_references_mark }}",
    "{{ student_2_report_review_total }}",
    "{{ student_3_id }}",
    "{{ student_3_name }}",
    "{{ student_3_chapter_1_4_mark }}",
    "{{ student_3_chapter_2_5_mark }}",
    "{{ student_3_chapter_3_6_mark }}",
    "{{ student_3_spelling_mark }}",
    "{{ student_3_structure_formatting_mark }}",
    "{{ student_3_citations_references_mark }}",
    "{{ student_3_report_review_total }}",
    "{{ reviewer_1_name }}",
    "{{ reviewer_1_signature }}",
    "{{ reviewer_2_name }}",
    "{{ reviewer_2_signature }}",
    "{{ reviewer_comments }}",
)
AI_RAW_JSON_MARKER = '{"ai_suggested_chapter_section_mark": 6.5, "raw_advisory": true}'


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
    return SimpleUploadedFile(
        name,
        b"PK fake docx bytes",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


def _write_report_review_marks_template(media_root: Path) -> Path:
    tpl_dir = media_root / "fyp_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    path = tpl_dir / doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_TEMPLATE
    doc = Document()
    for placeholder in REPORT_REVIEW_MARKS_PLACEHOLDERS:
        doc.add_paragraph(placeholder)
    doc.save(path)
    return path


def _docx_full_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    return "\n".join(p.text for p in doc.paragraphs)


@override_settings(**FYP_FLAGS)
class FYPDocumentExportsC6J4Tests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="fyp_c6j4_media_")
        _write_report_review_marks_template(Path(cls._media_dir))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._media_dir, ignore_errors=True)
        super().tearDownClass()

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
        cls.role_student, _ = Role.objects.get_or_create(key="STUDENT", defaults={"name": "Student"})
        cls.pc = User.objects.create_user("c6j4_pc", "c6j4_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6j4_upc", "c6j4_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6j4_coord", "c6j4_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6j4_sup", "c6j4_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6j4_hou", "c6j4_hou@test.edu", "pass")
        cls.student_user = User.objects.create_user("c6j4_student", "c6j4_student@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6j4_upc_s", "c6j4_upc_s@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.sup, cls.role_lec),
            (cls.hou, cls.role_hou),
            (cls.student_user, cls.role_student),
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
        cls.proposal.title = "C6J4 Report Review Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6J4-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.workspace.reference_code = "GRP-C6J4"
        self.workspace.save(update_fields=["reference_code", "updated_at"])
        self.client = Client()

    def _approve_plan(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        plan_services.submit_assessment_plan(plan=plan, user=self.upc)
        plan_services.approve_assessment_plan(plan=plan, user=self.hou)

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

    def _finalize_report_review(self, *, chapter="7", spelling="2", structure="3", citations="2"):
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
            _reviewer_2_payload(
                self.student.pk,
                chapter=chapter,
                spelling=spelling,
                structure=structure,
                citations=citations,
            ),
            user=self.pc,
        )
        finalized_at = timezone.make_aware(datetime(2026, 6, 10, 14, 30))
        with patch.object(timezone, "now", return_value=finalized_at):
            rr_services.finalize_report_review(
                report_review,
                _reviewer_2_payload(
                    self.student.pk,
                    chapter=chapter,
                    spelling=spelling,
                    structure=structure,
                    citations=citations,
                ),
                user=self.pc,
                signature_name="Program Coordinator",
            )
        report_review.refresh_from_db()
        return report_review

    def _export_url(self):
        return reverse(
            "final_year_projects:report_review_committee_marks_docx_export",
            args=[self.workspace.pk],
        )

    def test_get_fyp_template_path_finds_report_review_template(self):
        with self.settings(MEDIA_ROOT=self._media_dir):
            path = doc_exports.get_fyp_template_path(
                doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_TEMPLATE
            )
            self.assertTrue(path.is_file())

    def test_missing_template_gives_safe_error(self):
        with tempfile.TemporaryDirectory() as td:
            with self.settings(MEDIA_ROOT=td):
                with self.assertRaises(FileNotFoundError) as ctx:
                    doc_exports.get_fyp_template_path(
                        doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_TEMPLATE
                    )
                self.assertIn("report_review_committee_marks_template.docx", str(ctx.exception))

    def test_context_header_and_student_mapping(self):
        self._finalize_report_review()
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_report_review_committee_marks_context(self.workspace)
        self.assertEqual(context["group_no"], "GRP-C6J4")
        self.assertEqual(context["project_title"], "C6J4 Report Review Project")
        self.assertEqual(context["chapter_1_4_name"], "Chapter Section")
        self.assertEqual(context["chapter_2_5_name"], "")
        self.assertEqual(context["chapter_3_6_name"], "")
        self.assertEqual(context["student_1_id"], "C6J4-1")
        self.assertEqual(context["student_1_name"], "Student One")
        self.assertEqual(context["student_1_chapter_1_4_mark"], "7")
        self.assertEqual(context["student_1_chapter_2_5_mark"], "")
        self.assertEqual(context["student_1_chapter_3_6_mark"], "")
        self.assertEqual(context["student_1_spelling_mark"], "2")
        self.assertEqual(context["student_1_structure_formatting_mark"], "3")
        self.assertEqual(context["student_1_citations_references_mark"], "2")
        self.assertEqual(context["student_1_report_review_total"], "14")
        self.assertEqual(context["student_2_name"], "")
        self.assertEqual(context["student_3_name"], "")

    def test_reviewer_mapping_and_comments(self):
        report_review = self._finalize_report_review()
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_report_review_committee_marks_context(self.workspace)
        self.assertIn("C6J4 Coord", context["reviewer_1_name"])
        self.assertEqual(context["reviewer_1_signature"], "Level PC One")
        self.assertIn("C6J4 Pc", context["reviewer_2_name"])
        self.assertEqual(context["reviewer_2_signature"], "Program Coordinator")
        self.assertIn("Reviewer 1 — Level PC One:", context["reviewer_comments"])
        self.assertIn("Reviewer 2 finalized report review marks.", context["reviewer_comments"])
        self.assertNotIn(AI_RAW_JSON_MARKER, context["reviewer_comments"])
        self.assertNotIn("ai_suggested_chapter_section_mark", context["reviewer_comments"])
        self.assertEqual(
            context["assessment_date"],
            report_review.reviewer_2_finalized_at.date().isoformat(),
        )

    def test_decimal_formatting(self):
        self._finalize_report_review(chapter="7.5")
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_report_review_committee_marks_context(self.workspace)
        self.assertEqual(context["student_1_chapter_1_4_mark"], "7.5")

    def test_level_pc_and_pc_can_export(self):
        self._finalize_report_review()
        self.assertTrue(
            fyp_perm.user_may_export_report_review_committee_marks_docx(self.coord, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_report_review_committee_marks_docx(self.pc, self.workspace)
        )

    def test_supervisor_upc_hou_allowed(self):
        self._finalize_report_review()
        self.assertTrue(
            fyp_perm.user_may_export_report_review_committee_marks_docx(self.sup, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_report_review_committee_marks_docx(self.upc, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_report_review_committee_marks_docx(self.hou, self.workspace)
        )

    def test_cross_branch_student_and_unauthenticated_denied(self):
        self._finalize_report_review()
        self.assertFalse(
            fyp_perm.user_may_export_report_review_committee_marks_docx(self.upc_s, self.workspace)
        )
        self.assertFalse(
            fyp_perm.user_may_export_report_review_committee_marks_docx(
                self.student_user, self.workspace
            )
        )
        c = Client()
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url())
        self.assertEqual(r.status_code, 302)

    def test_superuser_allowed(self):
        self._finalize_report_review()
        admin = User.objects.create_superuser("c6j4_admin", "admin@test.edu", "pass")
        self.assertTrue(
            fyp_perm.user_may_export_report_review_committee_marks_docx(admin, self.workspace)
        )

    def test_export_denied_before_finalize(self):
        self._upload_and_ai()
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url(), follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "available only after Reviewer 2 finalizes the report review")

    def test_export_allowed_after_finalize(self):
        self._finalize_report_review()
        c = Client()
        c.force_login(self.pc)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url())
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r["Content-Disposition"].endswith('.docx"'))

    @override_settings(FYP_ENABLE_DOCX_EXPORT=False, FYP_ENABLE_ADVANCED_WORKFLOW=False)
    def test_export_disabled_flag_respected(self):
        self._finalize_report_review()
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._export_url())
        self.assertEqual(r.status_code, 404)

    def test_generated_docx_replaces_placeholders(self):
        self._finalize_report_review()
        with self.settings(MEDIA_ROOT=self._media_dir):
            data, filename = doc_exports.build_report_review_committee_marks_docx_bytes(
                self.workspace
            )
        self.assertTrue(filename.endswith(".docx"))
        text = _docx_full_text(data)
        self.assertIn("Student One", text)
        self.assertIn("C6J4 Report Review Project", text)
        self.assertIn("Level PC One", text)
        self.assertIn("Program Coordinator", text)
        self.assertIn("Reviewer 2 finalized report review marks.", text)
        self.assertNotIn("{{ student_1_name }}", text)
        self.assertNotIn("{{ reviewer_1_signature }}", text)
        self.assertNotIn(AI_RAW_JSON_MARKER, text)
        self.assertNotIn("Sample final report text for AI review.", text)

    def test_workspace_and_detail_ui(self):
        self._finalize_report_review()
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            workspace_r = c.get(
                reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])
            )
        c.force_login(self.coord)
        with self.settings(MEDIA_ROOT=self._media_dir):
            detail_r = c.get(
                reverse("final_year_projects:report_review_detail", args=[self.workspace.pk])
            )
        self.assertContains(workspace_r, "Report Review Marks")
        self.assertContains(
            workspace_r,
            reverse(
                "final_year_projects:report_review_committee_marks_docx_export",
                args=[self.workspace.pk],
            ),
        )
        self.assertContains(detail_r, "Download Report Review Marks")
        self.assertNotContains(workspace_r, "Download Logbook")
        self.assertNotContains(workspace_r, "Final Assessment Record export")

    def test_export_logs_audit_without_raw_marks(self):
        self._finalize_report_review()
        c = Client()
        c.force_login(self.pc)
        with self.settings(MEDIA_ROOT=self._media_dir):
            c.get(self._export_url())
        entry = AuditLog.objects.filter(
            action="FYP_REPORT_REVIEW_MARKS_DOCX_EXPORTED"
        ).latest("id")
        self.assertEqual(entry.after["workspace_id"], self.workspace.pk)
        self.assertEqual(
            entry.after["template_name"], doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_TEMPLATE
        )
        self.assertEqual(entry.after["export_type"], doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_EXPORT_TYPE)
        after_text = json.dumps(entry.after)
        self.assertNotIn("chapter_section_mark", after_text)
        self.assertNotIn("reviewer_comments", after_text)
        self.assertNotIn("ai_suggested", after_text)
