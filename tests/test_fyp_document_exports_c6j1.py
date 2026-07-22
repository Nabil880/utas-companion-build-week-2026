"""FYP Phase C6J1 — workspace DOCX export infrastructure + Supervisor Mark List."""

from __future__ import annotations

import io
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from docx import Document

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import document_contexts as doc_contexts
from apps.final_year_projects import document_exports as doc_exports
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import supervisor_assessment_services as sa_services
from apps.final_year_projects.models import (
    FYPProjectWorkspace,
    FYPProposal,
    FYPProposalStudent,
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
}
SUPERVISOR_MARK_LIST_PLACEHOLDERS = (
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
    "{{ student_1_id }}",
    "{{ student_1_name }}",
    "{{ student_1_task_1_mark }}",
    "{{ student_1_task_2_mark }}",
    "{{ student_1_task_3_mark }}",
    "{{ student_1_task_4_mark }}",
    "{{ student_1_final_report_mark }}",
    "{{ student_1_supervisor_total }}",
    "{{ student_2_id }}",
    "{{ student_2_name }}",
    "{{ student_2_task_1_mark }}",
    "{{ student_2_task_2_mark }}",
    "{{ student_2_task_3_mark }}",
    "{{ student_2_task_4_mark }}",
    "{{ student_2_final_report_mark }}",
    "{{ student_2_supervisor_total }}",
    "{{ student_3_id }}",
    "{{ student_3_name }}",
    "{{ student_3_task_1_mark }}",
    "{{ student_3_task_2_mark }}",
    "{{ student_3_task_3_mark }}",
    "{{ student_3_task_4_mark }}",
    "{{ student_3_final_report_mark }}",
    "{{ student_3_supervisor_total }}",
    "{{ supervisor_comments }}",
    "{{ supervisor_signature }}",
    "{{ signature_date }}",
)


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


def _write_supervisor_mark_list_template(media_root: Path) -> Path:
    tpl_dir = media_root / "fyp_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    path = tpl_dir / doc_exports.SUPERVISOR_MARK_LIST_TEMPLATE
    doc = Document()
    for placeholder in SUPERVISOR_MARK_LIST_PLACEHOLDERS:
        doc.add_paragraph(placeholder)
    doc.save(path)
    return path


def _docx_full_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    return "\n".join(p.text for p in doc.paragraphs)


@override_settings(**FYP_FLAGS)
class FYPDocumentExportsC6J1Tests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="fyp_c6j1_media_")
        _write_supervisor_mark_list_template(Path(cls._media_dir))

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
        cls.pc = User.objects.create_user("c6j1_pc", "c6j1_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6j1_upc", "c6j1_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6j1_coord", "c6j1_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6j1_sup", "c6j1_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("c6j1_other_sup", "c6j1_other@test.edu", "pass")
        cls.hou = User.objects.create_user("c6j1_hou", "c6j1_hou@test.edu", "pass")
        cls.student_user = User.objects.create_user("c6j1_student", "c6j1_student@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6j1_upc_s", "c6j1_upc_s@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.sup, cls.role_lec),
            (cls.other_sup, cls.role_lec),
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
        cls.proposal.title = "C6J1 Supervisor Mark List Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6J1-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.workspace.reference_code = "GRP-C6J1"
        self.workspace.save(update_fields=["reference_code", "updated_at"])

    def _create_assessment(self, user=None):
        return sa_services.get_or_create_supervisor_assessment(
            self.workspace, user=user or self.sup
        )[0]

    def _finalize_assessment(self, assessment=None, user=None):
        assessment = assessment or self._create_assessment()
        row = assessment.student_marks.get()
        sa_services.update_supervisor_assessment_marks(
            assessment,
            _full_marks_payload(row.proposal_student_id),
            user=user or self.sup,
        )
        sa_services.finalize_supervisor_assessment(assessment=assessment, user=user or self.sup)
        return assessment

    def _export_url(self):
        return reverse(
            "final_year_projects:supervisor_mark_list_docx_export",
            args=[self.workspace.pk],
        )

    def test_get_fyp_template_path_finds_supervisor_mark_list_template(self):
        with self.settings(MEDIA_ROOT=self._media_dir):
            path = doc_exports.get_fyp_template_path(doc_exports.SUPERVISOR_MARK_LIST_TEMPLATE)
            self.assertTrue(path.is_file())
            self.assertEqual(path.name, doc_exports.SUPERVISOR_MARK_LIST_TEMPLATE)

    def test_missing_template_gives_safe_error(self):
        with tempfile.TemporaryDirectory() as td:
            with self.settings(MEDIA_ROOT=td):
                with self.assertRaises(FileNotFoundError) as ctx:
                    doc_exports.get_fyp_template_path(doc_exports.SUPERVISOR_MARK_LIST_TEMPLATE)
                self.assertIn("supervisor_mark_list_template.docx", str(ctx.exception))

    def test_build_supervisor_mark_list_context_header_fields(self):
        assessment = self._finalize_assessment()
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_supervisor_mark_list_context(self.workspace)
        self.assertEqual(context["department"], EECE_UNIT)
        self.assertEqual(context["unit_name"], EECE_UNIT)
        self.assertEqual(context["specialization_name"], "Computer Engineering")
        self.assertEqual(context["semester"], "S1")
        self.assertEqual(context["academic_year"], "2026-27")
        self.assertEqual(context["group_no"], "GRP-C6J1")
        self.assertIn("C6J1 Supervisor Mark List Project", context["project_title"])
        self.assertEqual(context["assessment_date"], assessment.finalized_at.date().isoformat())

    def test_student_1_placeholders_and_blank_student_2_3(self):
        self._finalize_assessment()
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_supervisor_mark_list_context(self.workspace)
        self.assertEqual(context["student_1_id"], "C6J1-1")
        self.assertEqual(context["student_1_name"], "Student One")
        self.assertEqual(context["student_1_task_1_mark"], "8")
        self.assertEqual(context["student_1_supervisor_total"], "40")
        self.assertEqual(context["student_2_name"], "")
        self.assertEqual(context["student_3_name"], "")

    def test_comments_signature_and_mark_formatting(self):
        assessment = self._finalize_assessment()
        row = assessment.student_marks.get()
        row.task_1_mark = Decimal("7.50")
        row.save(update_fields=["task_1_mark", "updated_at"])
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_supervisor_mark_list_context(self.workspace)
        self.assertEqual(context["supervisor_comments"], "Strong progress across all tasks.")
        self.assertIn("Sup", context["supervisor_signature"])
        self.assertEqual(context["signature_date"], assessment.finalized_at.date().isoformat())
        self.assertEqual(context["student_1_task_1_mark"], "7.5")

    def test_format_decimal_mark_strips_trailing_zeros(self):
        self.assertEqual(doc_contexts.format_decimal_mark(Decimal("8.00")), "8")
        self.assertEqual(doc_contexts.format_decimal_mark(Decimal("7.50")), "7.5")

    def test_more_than_three_students_raises_safe_error(self):
        assessment = self._create_assessment()
        # Export limit test only — seed extra students after workspace exists (bypass draft gate).
        for idx, name in ((2, "Student Two"), (3, "Student Three"), (4, "Student Four")):
            FYPProposalStudent.objects.create(
                proposal=self.proposal,
                student_id=f"C6J1-{idx}",
                student_name=name,
            )
        sa_services.sync_supervisor_assessment_student_rows(assessment)
        self.assertEqual(assessment.student_marks.count(), 4)
        for row in assessment.student_marks.all():
            row.task_1_mark = Decimal("8")
            row.task_2_mark = Decimal("8")
            row.task_3_mark = Decimal("8")
            row.task_4_mark = Decimal("8")
            row.final_report_mark = Decimal("8")
            row.total_mark = Decimal("40")
            row.save()
        assessment.comments = "Four-student group."
        assessment.save(update_fields=["comments", "updated_at"])
        sa_services.finalize_supervisor_assessment(assessment=assessment, user=self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            with self.assertRaises(ValueError) as ctx:
                doc_contexts.build_supervisor_mark_list_context(self.workspace)
            self.assertIn("3 students", str(ctx.exception))

    def test_assigned_supervisor_may_export(self):
        self._finalize_assessment()
        self.assertTrue(
            fyp_perm.user_may_export_supervisor_mark_list_docx(self.sup, self.workspace)
        )

    def test_other_supervisor_denied(self):
        self._finalize_assessment()
        self.assertFalse(
            fyp_perm.user_may_export_supervisor_mark_list_docx(self.other_sup, self.workspace)
        )

    def test_level_pc_pc_upc_hou_allowed(self):
        self._finalize_assessment()
        self.assertTrue(
            fyp_perm.user_may_export_supervisor_mark_list_docx(self.coord, self.workspace)
        )
        self.assertTrue(fyp_perm.user_may_export_supervisor_mark_list_docx(self.pc, self.workspace))
        self.assertTrue(fyp_perm.user_may_export_supervisor_mark_list_docx(self.upc, self.workspace))
        self.assertTrue(fyp_perm.user_may_export_supervisor_mark_list_docx(self.hou, self.workspace))

    def test_cross_branch_denied(self):
        self._finalize_assessment()
        self.assertFalse(
            fyp_perm.user_may_export_supervisor_mark_list_docx(self.upc_s, self.workspace)
        )

    def test_student_denied(self):
        self._finalize_assessment()
        self.assertFalse(
            fyp_perm.user_may_export_supervisor_mark_list_docx(self.student_user, self.workspace)
        )

    def test_superuser_allowed(self):
        self._finalize_assessment()
        admin = User.objects.create_superuser("c6j1_admin", "admin@test.edu", "pass")
        self.assertTrue(
            fyp_perm.user_may_export_supervisor_mark_list_docx(admin, self.workspace)
        )

    def test_export_denied_before_finalize(self):
        self._create_assessment()
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url(), follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "available only after supervisor assessment is finalized")

    def test_export_allowed_after_finalize(self):
        self._finalize_assessment()
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url())
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r["Content-Disposition"].endswith('.docx"'))
        self.assertEqual(
            r["Content-Type"],
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    @override_settings(FYP_ENABLE_DOCX_EXPORT=False, FYP_ENABLE_ADVANCED_WORKFLOW=False)
    def test_export_disabled_flag_respected(self):
        self._finalize_assessment()
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._export_url())
        self.assertEqual(r.status_code, 404)

    def test_generated_docx_replaces_placeholders(self):
        self._finalize_assessment()
        with self.settings(MEDIA_ROOT=self._media_dir):
            data, filename = doc_exports.build_supervisor_mark_list_docx_bytes(self.workspace)
        self.assertTrue(filename.endswith(".docx"))
        text = _docx_full_text(data)
        self.assertIn("Student One", text)
        self.assertIn("C6J1 Supervisor Mark List Project", text)
        self.assertNotIn("{{ student_1_name }}", text)
        self.assertNotIn("{{ supervisor_comments }}", text)
        self.assertNotIn("{{ project_title }}", text)

    def test_export_route_unauthorized_forbidden(self):
        self._finalize_assessment()
        c = Client()
        c.force_login(self.other_sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url())
        self.assertEqual(r.status_code, 403)

    def test_workspace_detail_shows_download_when_finalized(self):
        self._finalize_assessment()
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(
                reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])
            )
        export_url = reverse(
            "final_year_projects:supervisor_mark_list_docx_export",
            args=[self.workspace.pk],
        )
        self.assertContains(r, "Supervisor Mark List")
        self.assertContains(r, export_url)

    def test_workspace_detail_hides_download_before_finalize(self):
        self._create_assessment()
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(
                reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])
            )
        export_url = reverse(
            "final_year_projects:supervisor_mark_list_docx_export",
            args=[self.workspace.pk],
        )
        self.assertContains(r, "Supervisor Mark List")
        self.assertContains(r, "Available after finalization")
        self.assertNotContains(r, f'href="{export_url}"')
        self.assertNotContains(r, "Download Supervisor Mark List")

    def test_supervisor_assessment_detail_shows_download_when_finalized(self):
        self._finalize_assessment()
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(
                reverse(
                    "final_year_projects:supervisor_assessment_detail",
                    args=[self.workspace.pk],
                )
            )
        self.assertContains(r, "Download Supervisor Mark List")

    def test_export_logs_audit_without_raw_marks(self):
        self._finalize_assessment()
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            c.get(self._export_url())
        entry = AuditLog.objects.filter(action="FYP_SUPERVISOR_MARK_LIST_DOCX_EXPORTED").latest(
            "id"
        )
        self.assertEqual(entry.entity_id, str(self.workspace.pk))
        self.assertEqual(entry.after["workspace_id"], self.workspace.pk)
        self.assertEqual(entry.after["template_name"], doc_exports.SUPERVISOR_MARK_LIST_TEMPLATE)
        self.assertEqual(entry.after["export_type"], doc_exports.SUPERVISOR_MARK_LIST_EXPORT_TYPE)
        self.assertNotIn("task_1_mark", str(entry.after))
        self.assertNotIn("40", str(entry.after.get("marks", "")))

    def test_no_gpa_or_other_export_links_on_workspace(self):
        self._finalize_assessment()
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(
                reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])
            )
        self.assertNotContains(r, "final grade")
        self.assertNotContains(r, "GPA")
        self.assertNotContains(r, "Final Assessment Record export")
