"""FYP Phase C6J2 — Interim Presentation Marks DOCX export."""

from __future__ import annotations

import io
import shutil
import tempfile
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from docx import Document

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import assessment_plan_services as plan_services
from apps.final_year_projects import document_contexts as doc_contexts
from apps.final_year_projects import document_exports as doc_exports
from apps.final_year_projects import interim_presentation_services as ip_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPInterimPresentationPanelMemberRole,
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
}
INTERIM_MARKS_PLACEHOLDERS = (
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
    "{{ student_1_technical_skills_mark }}",
    "{{ student_1_questions_answers_mark }}",
    "{{ student_1_communication_skills_mark }}",
    "{{ student_1_time_management_mark }}",
    "{{ student_1_progress_mark }}",
    "{{ student_1_interim_total }}",
    "{{ student_2_id }}",
    "{{ student_2_name }}",
    "{{ student_2_technical_skills_mark }}",
    "{{ student_2_questions_answers_mark }}",
    "{{ student_2_communication_skills_mark }}",
    "{{ student_2_time_management_mark }}",
    "{{ student_2_progress_mark }}",
    "{{ student_2_interim_total }}",
    "{{ student_3_id }}",
    "{{ student_3_name }}",
    "{{ student_3_technical_skills_mark }}",
    "{{ student_3_questions_answers_mark }}",
    "{{ student_3_communication_skills_mark }}",
    "{{ student_3_time_management_mark }}",
    "{{ student_3_progress_mark }}",
    "{{ student_3_interim_total }}",
    "{{ panel_comments }}",
    "{{ panel_1_name }}",
    "{{ panel_1_signature }}",
    "{{ panel_2_name }}",
    "{{ panel_2_signature }}",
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


def _marks_payload(student_pk, *, comments="Strong interim presentation.", signer="Dr Panel Head"):
    return {
        f"student_{student_pk}_technical_skills_mark": "3",
        f"student_{student_pk}_questions_answers_mark": "3",
        f"student_{student_pk}_communication_skills_mark": "2",
        f"student_{student_pk}_time_management_mark": "1",
        f"student_{student_pk}_progress_mark": "1",
        "panel_comments": comments,
        "signature_name": signer,
        "signature_confirm": "1",
    }


def _write_interim_marks_template(media_root: Path) -> Path:
    tpl_dir = media_root / "fyp_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    path = tpl_dir / doc_exports.INTERIM_PRESENTATION_MARKS_TEMPLATE
    doc = Document()
    for placeholder in INTERIM_MARKS_PLACEHOLDERS:
        doc.add_paragraph(placeholder)
    doc.save(path)
    return path


def _docx_full_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    return "\n".join(p.text for p in doc.paragraphs)


@override_settings(**FYP_FLAGS)
class FYPDocumentExportsC6J2Tests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="fyp_c6j2_media_")
        _write_interim_marks_template(Path(cls._media_dir))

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
        cls.pc = User.objects.create_user("c6j2_pc", "c6j2_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6j2_upc", "c6j2_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6j2_coord", "c6j2_coord@test.edu", "pass")
        cls.head = User.objects.create_user("c6j2_head", "c6j2_head@test.edu", "pass")
        cls.member = User.objects.create_user("c6j2_member", "c6j2_member@test.edu", "pass")
        cls.sup = User.objects.create_user("c6j2_sup", "c6j2_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6j2_hou", "c6j2_hou@test.edu", "pass")
        cls.student_user = User.objects.create_user("c6j2_student", "c6j2_student@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6j2_upc_s", "c6j2_upc_s@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.head, cls.role_lec),
            (cls.member, cls.role_lec),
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
        cls.proposal.title = "C6J2 Interim Presentation Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6J2-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.workspace.reference_code = "GRP-C6J2"
        self.workspace.save(update_fields=["reference_code", "updated_at"])
        self.scheduled_date = date.today() + timedelta(days=7)
        self._approve_plan()

    def _approve_plan(self):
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

    def _create_panel(self):
        panel = ip_services.create_interim_panel(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            name="Interim Panel C6J2",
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

    def _create_assignment(self):
        panel = self._create_panel()
        return ip_services.assign_interim_panel_to_workspace(
            workspace=self.workspace,
            panel=panel,
            scheduled_date=self.scheduled_date,
            start_time=time(10, 0),
            end_time=time(11, 0),
            venue="Lab 1",
            user=self.coord,
        )

    def _submit_all_members(self, assignment):
        with patch.object(ip_services.timezone, "localdate", return_value=self.scheduled_date):
            ip_services.submit_interim_panel_submission(
                assignment.submissions.get(panel_member__user=self.head),
                _marks_payload(
                    self.student.pk,
                    comments="Head comments on interim work.",
                    signer="Signed C6J2 Head",
                ),
                user=self.head,
            )
            ip_services.submit_interim_panel_submission(
                assignment.submissions.get(panel_member__user=self.member),
                _marks_payload(
                    self.student.pk,
                    comments="Member comments on interim work.",
                    signer="Signed C6J2 Member",
                ),
                user=self.member,
            )

    def _finalize_interim(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        self._submit_all_members(assignment)
        assessment = ip_services.finalize_interim_assignment(assignment=assignment, user=self.head)
        assignment.refresh_from_db()
        return assignment, assessment

    def _export_url(self):
        return reverse(
            "final_year_projects:interim_presentation_marks_docx_export",
            args=[self.workspace.pk],
        )

    def test_get_fyp_template_path_finds_interim_template(self):
        with self.settings(MEDIA_ROOT=self._media_dir):
            path = doc_exports.get_fyp_template_path(doc_exports.INTERIM_PRESENTATION_MARKS_TEMPLATE)
            self.assertTrue(path.is_file())

    def test_missing_template_gives_safe_error(self):
        with tempfile.TemporaryDirectory() as td:
            with self.settings(MEDIA_ROOT=td):
                with self.assertRaises(FileNotFoundError) as ctx:
                    doc_exports.get_fyp_template_path(doc_exports.INTERIM_PRESENTATION_MARKS_TEMPLATE)
                self.assertIn("interim_presentation_marks_template.docx", str(ctx.exception))

    def test_context_header_fields_and_assessment_date(self):
        assignment, assessment = self._finalize_interim()
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_interim_presentation_marks_context(self.workspace)
        self.assertEqual(context["department"], EECE_UNIT)
        self.assertEqual(context["group_no"], "GRP-C6J2")
        self.assertEqual(context["assessment_date"], assignment.scheduled_date.isoformat())
        self.assertIn("C6J2 Interim Presentation Project", context["project_title"])
        self.assertEqual(context["student_1_id"], "C6J2-1")
        self.assertEqual(context["student_1_name"], "Student One")
        self.assertEqual(context["student_1_interim_total"], "10")
        self.assertEqual(context["student_2_name"], "")
        self.assertIn("Head comments", context["panel_comments"])
        self.assertEqual(context["panel_1_signature"], "Signed C6J2 Head")
        self.assertEqual(context["panel_2_signature"], "Signed C6J2 Member")

    def test_decimal_formatting(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        with patch.object(ip_services.timezone, "localdate", return_value=self.scheduled_date):
            ip_services.submit_interim_panel_submission(
                assignment.submissions.get(panel_member__user=self.head),
                {
                    f"student_{self.student.pk}_technical_skills_mark": "2.5",
                    f"student_{self.student.pk}_questions_answers_mark": "3",
                    f"student_{self.student.pk}_communication_skills_mark": "2",
                    f"student_{self.student.pk}_time_management_mark": "1",
                    f"student_{self.student.pk}_progress_mark": "1",
                    "panel_comments": "Head comments.",
                    "signature_name": "Signed C6J2 Head",
                    "signature_confirm": "1",
                },
                user=self.head,
            )
            ip_services.submit_interim_panel_submission(
                assignment.submissions.get(panel_member__user=self.member),
                _marks_payload(self.student.pk, signer="Signed C6J2 Member"),
                user=self.member,
            )
        ip_services.finalize_interim_assignment(assignment=assignment, user=self.head)
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_interim_presentation_marks_context(self.workspace)
        self.assertEqual(context["student_1_technical_skills_mark"], "2.75")

    def test_panel_member_can_export(self):
        self._finalize_interim()
        self.assertTrue(
            fyp_perm.user_may_export_interim_presentation_marks_docx(self.member, self.workspace)
        )

    def test_supervisor_pc_upc_hou_allowed(self):
        self._finalize_interim()
        self.assertTrue(
            fyp_perm.user_may_export_interim_presentation_marks_docx(self.sup, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_interim_presentation_marks_docx(self.coord, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_interim_presentation_marks_docx(self.pc, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_interim_presentation_marks_docx(self.upc, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_interim_presentation_marks_docx(self.hou, self.workspace)
        )

    def test_cross_branch_and_student_denied(self):
        self._finalize_interim()
        self.assertFalse(
            fyp_perm.user_may_export_interim_presentation_marks_docx(self.upc_s, self.workspace)
        )
        self.assertFalse(
            fyp_perm.user_may_export_interim_presentation_marks_docx(self.student_user, self.workspace)
        )

    def test_superuser_allowed(self):
        self._finalize_interim()
        admin = User.objects.create_superuser("c6j2_admin", "admin@test.edu", "pass")
        self.assertTrue(
            fyp_perm.user_may_export_interim_presentation_marks_docx(admin, self.workspace)
        )

    def test_export_denied_before_finalize(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url(), follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "available only after interim marks are finalized")

    def test_export_allowed_after_finalize(self):
        self._finalize_interim()
        c = Client()
        c.force_login(self.head)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url())
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r["Content-Disposition"].endswith('.docx"'))

    @override_settings(FYP_ENABLE_DOCX_EXPORT=False, FYP_ENABLE_ADVANCED_WORKFLOW=False)
    def test_export_disabled_flag_respected(self):
        self._finalize_interim()
        c = Client()
        c.force_login(self.head)
        r = c.get(self._export_url())
        self.assertEqual(r.status_code, 404)

    def test_generated_docx_replaces_placeholders(self):
        self._finalize_interim()
        with self.settings(MEDIA_ROOT=self._media_dir):
            data, filename = doc_exports.build_interim_presentation_marks_docx_bytes(self.workspace)
        self.assertTrue(filename.endswith(".docx"))
        text = _docx_full_text(data)
        self.assertIn("Student One", text)
        self.assertIn("C6J2 Interim Presentation Project", text)
        self.assertIn("Signed C6J2 Head", text)
        self.assertNotIn("{{ student_1_name }}", text)
        self.assertNotIn("{{ panel_comments }}", text)

    def test_workspace_and_detail_ui(self):
        self._finalize_interim()
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            workspace_r = c.get(
                reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])
            )
        c.force_login(self.coord)
        with self.settings(MEDIA_ROOT=self._media_dir):
            detail_r = c.get(
                reverse(
                    "final_year_projects:interim_presentation_detail",
                    args=[self.workspace.pk],
                )
            )
        self.assertContains(workspace_r, "Interim Presentation Marks")
        self.assertContains(
            workspace_r,
            reverse(
                "final_year_projects:interim_presentation_marks_docx_export",
                args=[self.workspace.pk],
            ),
        )
        self.assertContains(detail_r, "Download Interim Presentation Marks")
        self.assertNotContains(workspace_r, "Download Final Presentation")
        self.assertNotContains(workspace_r, "Report Review DOCX")

    def test_ui_hidden_before_finalize(self):
        assignment = self._create_assignment()
        ip_services.issue_interim_marking_tasks(assignment=assignment, user=self.coord)
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(
                reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])
            )
        self.assertContains(r, "Interim Presentation Marks")
        self.assertContains(r, "Available after finalization")
        self.assertNotContains(
            r,
            reverse(
                "final_year_projects:interim_presentation_marks_docx_export",
                args=[self.workspace.pk],
            ),
        )

    def test_export_logs_audit_without_raw_marks(self):
        self._finalize_interim()
        c = Client()
        c.force_login(self.head)
        with self.settings(MEDIA_ROOT=self._media_dir):
            c.get(self._export_url())
        entry = AuditLog.objects.filter(
            action="FYP_INTERIM_PRESENTATION_MARKS_DOCX_EXPORTED"
        ).latest("id")
        self.assertEqual(entry.after["workspace_id"], self.workspace.pk)
        self.assertEqual(entry.after["template_name"], doc_exports.INTERIM_PRESENTATION_MARKS_TEMPLATE)
        self.assertNotIn("technical_skills_mark", str(entry.after))
