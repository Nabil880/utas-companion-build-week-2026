"""FYP Phase C6J3 — Final Presentation / Poster Marks DOCX export."""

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
from apps.final_year_projects import final_presentation_services as fp_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPFinalPresentationPanelMemberRole,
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
from tests.test_fyp_final_presentation_c6e import _complete_plan_for_submit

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
FINAL_MARKS_PLACEHOLDERS = (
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
    "{{ student_1_objective_achievement_mark }}",
    "{{ student_1_poster_mark }}",
    "{{ student_1_final_presentation_total }}",
    "{{ student_2_id }}",
    "{{ student_2_name }}",
    "{{ student_2_technical_skills_mark }}",
    "{{ student_2_questions_answers_mark }}",
    "{{ student_2_communication_skills_mark }}",
    "{{ student_2_time_management_mark }}",
    "{{ student_2_objective_achievement_mark }}",
    "{{ student_2_poster_mark }}",
    "{{ student_2_final_presentation_total }}",
    "{{ student_3_id }}",
    "{{ student_3_name }}",
    "{{ student_3_technical_skills_mark }}",
    "{{ student_3_questions_answers_mark }}",
    "{{ student_3_communication_skills_mark }}",
    "{{ student_3_time_management_mark }}",
    "{{ student_3_objective_achievement_mark }}",
    "{{ student_3_poster_mark }}",
    "{{ student_3_final_presentation_total }}",
    "{{ panel_comments }}",
    "{{ panel_1_name }}",
    "{{ panel_1_signature }}",
    "{{ panel_2_name }}",
    "{{ panel_2_signature }}",
    "{{ external_panel_name }}",
    "{{ external_panel_signature }}",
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


def _marks_payload(student_pk, *, comments="Strong final presentation.", signer="Dr Panel Head"):
    return {
        f"student_{student_pk}_technical_skills_mark": "8",
        f"student_{student_pk}_questions_answers_mark": "10",
        f"student_{student_pk}_communication_skills_mark": "3",
        f"student_{student_pk}_time_management_mark": "1",
        f"student_{student_pk}_objective_achievement_mark": "3",
        f"student_{student_pk}_poster_mark": "5",
        "panel_comments": comments,
        "signature_name": signer,
        "signature_confirm": "1",
    }


def _write_final_marks_template(media_root: Path) -> Path:
    tpl_dir = media_root / "fyp_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    path = tpl_dir / doc_exports.FINAL_PRESENTATION_POSTER_MARKS_TEMPLATE
    doc = Document()
    for placeholder in FINAL_MARKS_PLACEHOLDERS:
        doc.add_paragraph(placeholder)
    doc.save(path)
    return path


def _docx_full_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    return "\n".join(p.text for p in doc.paragraphs)


@override_settings(**FYP_FLAGS)
class FYPDocumentExportsC6J3Tests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="fyp_c6j3_media_")
        _write_final_marks_template(Path(cls._media_dir))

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
        cls.pc = User.objects.create_user("c6j3_pc", "c6j3_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6j3_upc", "c6j3_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6j3_coord", "c6j3_coord@test.edu", "pass")
        cls.head = User.objects.create_user("c6j3_head", "c6j3_head@test.edu", "pass")
        cls.member = User.objects.create_user("c6j3_member", "c6j3_member@test.edu", "pass")
        cls.sup = User.objects.create_user("c6j3_sup", "c6j3_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6j3_hou", "c6j3_hou@test.edu", "pass")
        cls.student_user = User.objects.create_user("c6j3_student", "c6j3_student@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6j3_upc_s", "c6j3_upc_s@test.edu", "pass")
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
        cls.proposal.title = "C6J3 Final Presentation Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        self.student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6J3-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.workspace.reference_code = "GRP-C6J3"
        self.workspace.save(update_fields=["reference_code", "updated_at"])
        self.scheduled_date = date.today() + timedelta(days=7)
        self._approve_plan()

    def _approve_plan(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        plan_services.submit_assessment_plan(plan=plan, user=self.upc)
        plan_services.approve_assessment_plan(plan=plan, user=self.hou)

    def _create_panel(self):
        panel = fp_services.create_final_presentation_panel(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            name="Final Panel C6J3",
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

    def _submit_all(self, assignment, *, include_external=False):
        with patch.object(fp_services.timezone, "localdate", return_value=self.scheduled_date):
            for submission in assignment.submissions.select_related(
                "panel_member__user", "external_member"
            ):
                if submission.external_member_id:
                    if not include_external:
                        continue
                    fp_services.submit_final_panel_submission(
                        submission,
                        _marks_payload(
                            self.student.pk,
                            signer=submission.external_member.name,
                        ),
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

    def _finalize(self, *, include_external=False):
        assignment = self._create_assignment()
        if include_external:
            fp_services.add_external_final_panel_member(
                assignment=assignment,
                name="Eng. External",
                user=self.coord,
            )
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        self._submit_all(assignment, include_external=include_external)
        assessment = fp_services.finalize_final_presentation_assignment(
            assignment=assignment, user=self.head
        )
        return assignment, assessment

    def _export_url(self):
        return reverse(
            "final_year_projects:final_presentation_poster_marks_docx_export",
            args=[self.workspace.pk],
        )

    def test_get_fyp_template_path_finds_final_template(self):
        with self.settings(MEDIA_ROOT=self._media_dir):
            path = doc_exports.get_fyp_template_path(
                doc_exports.FINAL_PRESENTATION_POSTER_MARKS_TEMPLATE
            )
            self.assertTrue(path.is_file())

    def test_missing_template_gives_safe_error(self):
        with tempfile.TemporaryDirectory() as td:
            with self.settings(MEDIA_ROOT=td):
                with self.assertRaises(FileNotFoundError) as ctx:
                    doc_exports.get_fyp_template_path(
                        doc_exports.FINAL_PRESENTATION_POSTER_MARKS_TEMPLATE
                    )
                self.assertIn("final_presentation_poster_marks_template.docx", str(ctx.exception))

    def test_context_header_and_internal_signatures_without_external(self):
        assignment, _assessment = self._finalize(include_external=False)
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_final_presentation_poster_marks_context(self.workspace)
        self.assertEqual(context["group_no"], "GRP-C6J3")
        self.assertEqual(context["assessment_date"], assignment.scheduled_date.isoformat())
        self.assertEqual(context["student_1_id"], "C6J3-1")
        self.assertEqual(context["student_1_final_presentation_total"], "30")
        self.assertEqual(context["student_2_name"], "")
        self.assertIn("Signed c6j3_head", context["panel_1_signature"])
        self.assertIn("Signed c6j3_member", context["panel_2_signature"])
        self.assertEqual(context["external_panel_name"], "")
        self.assertEqual(context["external_panel_signature"], "")

    def test_external_signature_fields_when_present(self):
        self._finalize(include_external=True)
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_final_presentation_poster_marks_context(self.workspace)
        self.assertEqual(context["external_panel_name"], "Eng. External")
        self.assertEqual(context["external_panel_signature"], "Eng. External")

    def test_decimal_formatting(self):
        assignment = self._create_assignment()
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        with patch.object(fp_services.timezone, "localdate", return_value=self.scheduled_date):
            fp_services.submit_final_panel_submission(
                assignment.submissions.get(panel_member__user=self.head),
                {
                    f"student_{self.student.pk}_technical_skills_mark": "7.5",
                    f"student_{self.student.pk}_questions_answers_mark": "10",
                    f"student_{self.student.pk}_communication_skills_mark": "3",
                    f"student_{self.student.pk}_time_management_mark": "1",
                    f"student_{self.student.pk}_objective_achievement_mark": "3",
                    f"student_{self.student.pk}_poster_mark": "5",
                    "panel_comments": "Head comments.",
                    "signature_name": "Signed C6J3 Head",
                    "signature_confirm": "1",
                },
                user=self.head,
            )
            fp_services.submit_final_panel_submission(
                assignment.submissions.get(panel_member__user=self.member),
                _marks_payload(self.student.pk, signer="Signed C6J3 Member"),
                user=self.member,
            )
        fp_services.finalize_final_presentation_assignment(assignment=assignment, user=self.head)
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_final_presentation_poster_marks_context(self.workspace)
        self.assertEqual(context["student_1_technical_skills_mark"], "7.75")

    def test_panel_member_and_head_can_export(self):
        self._finalize()
        self.assertTrue(
            fyp_perm.user_may_export_final_presentation_poster_marks_docx(
                self.member, self.workspace
            )
        )
        self.assertTrue(
            fyp_perm.user_may_export_final_presentation_poster_marks_docx(self.head, self.workspace)
        )

    def test_supervisor_pc_upc_hou_allowed(self):
        self._finalize()
        self.assertTrue(
            fyp_perm.user_may_export_final_presentation_poster_marks_docx(self.sup, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_final_presentation_poster_marks_docx(self.coord, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_final_presentation_poster_marks_docx(self.pc, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_final_presentation_poster_marks_docx(self.upc, self.workspace)
        )
        self.assertTrue(
            fyp_perm.user_may_export_final_presentation_poster_marks_docx(self.hou, self.workspace)
        )

    def test_cross_branch_student_and_unauthenticated_denied(self):
        self._finalize()
        self.assertFalse(
            fyp_perm.user_may_export_final_presentation_poster_marks_docx(self.upc_s, self.workspace)
        )
        self.assertFalse(
            fyp_perm.user_may_export_final_presentation_poster_marks_docx(
                self.student_user, self.workspace
            )
        )
        c = Client()
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url())
        self.assertEqual(r.status_code, 302)

    def test_superuser_allowed(self):
        self._finalize()
        admin = User.objects.create_superuser("c6j3_admin", "admin@test.edu", "pass")
        self.assertTrue(
            fyp_perm.user_may_export_final_presentation_poster_marks_docx(admin, self.workspace)
        )

    def test_export_denied_before_finalize(self):
        assignment = self._create_assignment()
        fp_services.issue_final_presentation_marking_tasks(assignment=assignment, user=self.coord)
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url(), follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "available only after final presentation marks are finalized")

    def test_export_allowed_after_finalize(self):
        self._finalize()
        c = Client()
        c.force_login(self.head)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url())
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r["Content-Disposition"].endswith('.docx"'))

    @override_settings(FYP_ENABLE_DOCX_EXPORT=False, FYP_ENABLE_ADVANCED_WORKFLOW=False)
    def test_export_disabled_flag_respected(self):
        self._finalize()
        c = Client()
        c.force_login(self.head)
        r = c.get(self._export_url())
        self.assertEqual(r.status_code, 404)

    def test_generated_docx_replaces_placeholders(self):
        self._finalize(include_external=True)
        with self.settings(MEDIA_ROOT=self._media_dir):
            data, filename = doc_exports.build_final_presentation_poster_marks_docx_bytes(
                self.workspace
            )
        self.assertTrue(filename.endswith(".docx"))
        text = _docx_full_text(data)
        self.assertIn("Student One", text)
        self.assertIn("C6J3 Final Presentation Project", text)
        self.assertIn("Eng. External", text)
        self.assertNotIn("{{ student_1_name }}", text)
        self.assertNotIn("{{ external_panel_name }}", text)

    def test_workspace_and_detail_ui(self):
        self._finalize()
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
                    "final_year_projects:final_presentation_detail",
                    args=[self.workspace.pk],
                )
            )
        self.assertContains(workspace_r, "Final Presentation / Poster Marks")
        self.assertContains(
            workspace_r,
            reverse(
                "final_year_projects:final_presentation_poster_marks_docx_export",
                args=[self.workspace.pk],
            ),
        )
        self.assertContains(detail_r, "Download Final Presentation / Poster Marks")
        self.assertNotContains(workspace_r, "Report Review DOCX")
        self.assertNotContains(workspace_r, "Download Interim Presentation Marks")

    def test_export_logs_audit_without_raw_marks(self):
        self._finalize()
        c = Client()
        c.force_login(self.head)
        with self.settings(MEDIA_ROOT=self._media_dir):
            c.get(self._export_url())
        entry = AuditLog.objects.filter(
            action="FYP_FINAL_PRESENTATION_POSTER_MARKS_DOCX_EXPORTED"
        ).latest("id")
        self.assertEqual(entry.after["workspace_id"], self.workspace.pk)
        self.assertEqual(
            entry.after["template_name"], doc_exports.FINAL_PRESENTATION_POSTER_MARKS_TEMPLATE
        )
        self.assertNotIn("technical_skills_mark", str(entry.after))
