"""FYP Phase C6J5 — Project Group Logbook DOCX export (one entry per meeting)."""

from __future__ import annotations

import io
import json
import shutil
import tempfile
from datetime import date, timedelta
from pathlib import Path

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from docx import Document

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import document_contexts as doc_contexts
from apps.final_year_projects import document_exports as doc_exports
from apps.final_year_projects import logbook_services as lb_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPProjectLogbookEntryAttendanceStatus,
    FYPProjectLogbookEntryStatus,
    FYPProjectLogbookMeetingType,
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
LOGBOOK_PLACEHOLDERS = (
    "{{ department }}",
    "{{ section }}",
    "{{ specialization_name }}",
    "{{ course_code }}",
    "{{ course_name }}",
    "{{ group_no }}",
    "{{ project_title }}",
    "{{ meeting_date }}",
    "{{ student_1_id }}",
    "{{ student_1_name }}",
    "{{ student_1_attendance_status }}",
    "{{ student_2_id }}",
    "{{ student_2_name }}",
    "{{ student_2_attendance_status }}",
    "{{ student_3_id }}",
    "{{ student_3_name }}",
    "{{ student_3_attendance_status }}",
    "{{ student_4_id }}",
    "{{ student_4_name }}",
    "{{ student_4_attendance_status }}",
    "{{ meeting_no }}",
    "{{ week_no }}",
    "{{ task_no }}",
    "{{ task_1_description }}",
    "{{ task_1_status }}",
    "{{ task_1_supervisor_feedback }}",
    "{{ task_2_description }}",
    "{{ task_2_status }}",
    "{{ task_2_supervisor_feedback }}",
    "{{ task_3_description }}",
    "{{ task_3_status }}",
    "{{ task_3_supervisor_feedback }}",
    "{{ task_4_description }}",
    "{{ task_4_status }}",
    "{{ task_4_supervisor_feedback }}",
    "{{ task_5_description }}",
    "{{ task_5_status }}",
    "{{ task_5_supervisor_feedback }}",
    "{{ supervisor_name }}",
    "{{ supervisor_signature }}",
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


def _entry_payload(**overrides):
    data = {
        "entry_date": date.today(),
        "week_no": 3,
        "meeting_type": FYPProjectLogbookMeetingType.SUPERVISION_MEETING,
        "work_completed": "Implemented initial prototype modules.",
        "issues_or_challenges": "Hardware delay.",
        "next_actions": "Complete integration testing next week.",
        "supervisor_feedback": "Good progress on prototype scope.",
    }
    data.update(overrides)
    return data


def _write_logbook_template(media_root: Path) -> Path:
    tpl_dir = media_root / "fyp_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    path = tpl_dir / doc_exports.PROJECT_GROUP_LOGBOOK_TEMPLATE
    doc = Document()
    for placeholder in LOGBOOK_PLACEHOLDERS:
        doc.add_paragraph(placeholder)
    doc.save(path)
    return path


def _docx_full_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    return "\n".join(p.text for p in doc.paragraphs)


@override_settings(**FYP_FLAGS)
class FYPDocumentExportsC6J5Tests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="fyp_c6j5_media_")
        _write_logbook_template(Path(cls._media_dir))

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
        cls.pc = User.objects.create_user("c6j5_pc", "c6j5_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6j5_upc", "c6j5_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6j5_coord", "c6j5_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6j5_sup", "c6j5_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("c6j5_other_sup", "c6j5_other@test.edu", "pass")
        cls.hou = User.objects.create_user("c6j5_hou", "c6j5_hou@test.edu", "pass")
        cls.student_user = User.objects.create_user("c6j5_student", "c6j5_student@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6j5_upc_s", "c6j5_upc_s@test.edu", "pass")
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
        cls.proposal.title = "C6J5 Logbook Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6J5-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.workspace.reference_code = "GRP-C6J5"
        self.workspace.save(update_fields=["reference_code", "updated_at"])
        self.client = Client()

    def _create_entry(self, *, finalize=False, user=None):
        user = user or self.sup
        entry = lb_services.create_logbook_entry(
            workspace=self.workspace,
            user=user,
            **_entry_payload(),
        )
        if finalize:
            lb_services.finalize_logbook_entry(entry=entry, user=user)
            entry.refresh_from_db()
        return entry

    def _export_url(self, entry):
        return reverse(
            "final_year_projects:project_group_logbook_entry_docx_export",
            args=[entry.pk],
        )

    def test_get_fyp_template_path_finds_logbook_template(self):
        with self.settings(MEDIA_ROOT=self._media_dir):
            path = doc_exports.get_fyp_template_path(doc_exports.PROJECT_GROUP_LOGBOOK_TEMPLATE)
            self.assertTrue(path.is_file())

    def test_missing_template_gives_safe_error(self):
        with tempfile.TemporaryDirectory() as td:
            with self.settings(MEDIA_ROOT=td):
                with self.assertRaises(FileNotFoundError) as ctx:
                    doc_exports.get_fyp_template_path(doc_exports.PROJECT_GROUP_LOGBOOK_TEMPLATE)
                self.assertIn("fyp_project_group_logbook_template.docx", str(ctx.exception))

    def test_context_maps_one_entry_to_one_document(self):
        entry = self._create_entry(finalize=True)
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_project_group_logbook_entry_context(entry)
        self.assertEqual(context["group_no"], "GRP-C6J5")
        self.assertEqual(context["project_title"], "C6J5 Logbook Project")
        self.assertEqual(context["section"], EECE_UNIT)
        self.assertEqual(context["meeting_date"], entry.entry_date.isoformat())
        self.assertEqual(context["meeting_no"], str(entry.entry_no))
        self.assertEqual(context["week_no"], "3")
        self.assertEqual(context["task_no"], str(entry.entry_no))
        self.assertEqual(context["task_1_description"], "Implemented initial prototype modules.")
        self.assertEqual(context["task_2_description"], "Complete integration testing next week.")
        self.assertEqual(context["task_3_description"], "Hardware delay.")
        self.assertEqual(context["task_4_description"], "")
        self.assertEqual(context["task_5_description"], "")
        self.assertEqual(context["task_1_supervisor_feedback"], "Good progress on prototype scope.")
        self.assertEqual(context["task_2_supervisor_feedback"], "")
        self.assertEqual(context["student_1_id"], "C6J5-1")
        self.assertEqual(context["student_1_name"], "Student One")
        self.assertEqual(context["student_1_attendance_status"], "")
        self.assertEqual(context["student_2_name"], "")
        self.assertIn("C6J5 Sup", context["supervisor_signature"])
        self.assertNotIn("logbook_score", context)
        self.assertNotIn("score", context)

    def test_supervisor_can_export_own_reviewed_entry(self):
        entry = self._create_entry(finalize=True)
        self.assertTrue(
            fyp_perm.user_may_export_project_group_logbook_entry_docx(self.sup, entry)
        )

    def test_supervisor_cannot_export_other_workspace_entry(self):
        entry = self._create_entry(finalize=True)
        self.assertFalse(
            fyp_perm.user_may_export_project_group_logbook_entry_docx(self.other_sup, entry)
        )

    def test_level_pc_pc_upc_hou_allowed(self):
        entry = self._create_entry(finalize=True)
        self.assertTrue(
            fyp_perm.user_may_export_project_group_logbook_entry_docx(self.coord, entry)
        )
        self.assertTrue(
            fyp_perm.user_may_export_project_group_logbook_entry_docx(self.pc, entry)
        )
        self.assertTrue(
            fyp_perm.user_may_export_project_group_logbook_entry_docx(self.upc, entry)
        )
        self.assertTrue(
            fyp_perm.user_may_export_project_group_logbook_entry_docx(self.hou, entry)
        )

    def test_cross_branch_student_and_unauthenticated_denied(self):
        entry = self._create_entry(finalize=True)
        self.assertFalse(
            fyp_perm.user_may_export_project_group_logbook_entry_docx(self.upc_s, entry)
        )
        self.assertFalse(
            fyp_perm.user_may_export_project_group_logbook_entry_docx(self.student_user, entry)
        )
        c = Client()
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url(entry))
        self.assertEqual(r.status_code, 302)

    def test_superuser_allowed(self):
        entry = self._create_entry(finalize=True)
        admin = User.objects.create_superuser("c6j5_admin", "admin@test.edu", "pass")
        self.assertTrue(
            fyp_perm.user_may_export_project_group_logbook_entry_docx(admin, entry)
        )

    def test_export_denied_for_draft_entry(self):
        entry = self._create_entry(finalize=False)
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url(entry), follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "available after this logbook entry is finalized")

    def test_export_allowed_for_reviewed_entry(self):
        entry = self._create_entry(finalize=True)
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url(entry))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r["Content-Disposition"].endswith('.docx"'))

    @override_settings(FYP_ENABLE_DOCX_EXPORT=False, FYP_ENABLE_ADVANCED_WORKFLOW=False)
    def test_export_disabled_flag_respected(self):
        entry = self._create_entry(finalize=True)
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._export_url(entry))
        self.assertEqual(r.status_code, 404)

    def test_generated_docx_replaces_placeholders(self):
        entry = self._create_entry(finalize=True)
        with self.settings(MEDIA_ROOT=self._media_dir):
            data, filename = doc_exports.build_project_group_logbook_entry_docx_bytes(entry)
        self.assertTrue(filename.endswith(".docx"))
        self.assertIn("Meeting_1_", filename)
        text = _docx_full_text(data)
        self.assertIn("C6J5 Logbook Project", text)
        self.assertIn(entry.entry_date.isoformat(), text)
        self.assertIn("Implemented initial prototype modules.", text)
        self.assertIn("Student One", text)
        self.assertNotIn("{{ task_1_description }}", text)
        self.assertNotIn("{{ meeting_date }}", text)
        self.assertNotIn("/ 5", text)

    def test_two_entries_produce_two_exports(self):
        entry_one = self._create_entry(finalize=True)
        entry_two = lb_services.create_logbook_entry(
            workspace=self.workspace,
            user=self.sup,
            **_entry_payload(
                entry_date=date.today() + timedelta(days=7),
                week_no=4,
                work_completed="Second meeting work.",
            ),
        )
        lb_services.finalize_logbook_entry(entry=entry_two, user=self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            _, filename_one = doc_exports.build_project_group_logbook_entry_docx_bytes(entry_one)
            _, filename_two = doc_exports.build_project_group_logbook_entry_docx_bytes(entry_two)
        self.assertIn("Meeting_1_", filename_one)
        self.assertIn("Meeting_2_", filename_two)
        self.assertNotEqual(filename_one, filename_two)

    def test_workspace_and_detail_ui(self):
        entry = self._create_entry(finalize=True)
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            workspace_r = c.get(
                reverse("final_year_projects:project_workspace_detail", args=[self.workspace.pk])
            )
            detail_r = c.get(
                reverse("final_year_projects:logbook_entry_detail", args=[entry.pk])
            )
        self.assertContains(workspace_r, "Project Group Logbook")
        self.assertContains(workspace_r, "1 meeting")
        self.assertContains(detail_r, "Download Project Group Logbook")
        self.assertNotContains(workspace_r, "Download all logbooks")
        self.assertNotContains(detail_r, "Download all logbooks")

    def test_export_logs_audit_without_raw_text(self):
        entry = self._create_entry(finalize=True)
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            c.get(self._export_url(entry))
        log_entry = AuditLog.objects.filter(
            action="FYP_PROJECT_GROUP_LOGBOOK_DOCX_EXPORTED"
        ).latest("id")
        self.assertEqual(log_entry.after["workspace_id"], self.workspace.pk)
        self.assertEqual(log_entry.after["logbook_entry_id"], entry.pk)
        self.assertEqual(log_entry.after["entry_no"], entry.entry_no)
        self.assertEqual(log_entry.after["template_name"], doc_exports.PROJECT_GROUP_LOGBOOK_TEMPLATE)
        after_text = json.dumps(log_entry.after)
        self.assertNotIn("work_completed", after_text)
        self.assertNotIn("supervisor_feedback", after_text)
        self.assertNotIn("score", after_text)

    def test_attendance_rows_created_for_students(self):
        entry = self._create_entry(finalize=False)
        rows = lb_services.get_logbook_entry_attendance_rows(entry)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].attendance_status, FYPProjectLogbookEntryAttendanceStatus.NOT_SET)

    def test_attendance_maps_to_docx_context(self):
        entry = self._create_entry(finalize=True)
        row = entry.student_attendance.get()
        row.attendance_status = FYPProjectLogbookEntryAttendanceStatus.PRESENT
        row.save(update_fields=["attendance_status", "updated_at"])
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_project_group_logbook_entry_context(entry)
        self.assertEqual(context["student_1_attendance_status"], "Present")

    def test_not_set_attendance_maps_blank(self):
        entry = self._create_entry(finalize=True)
        with self.settings(MEDIA_ROOT=self._media_dir):
            context = doc_contexts.build_project_group_logbook_entry_context(entry)
        self.assertEqual(context["student_1_attendance_status"], "")

    def test_level_pc_can_export_working_copy_before_finalize(self):
        entry = self._create_entry(finalize=False)
        c = Client()
        c.force_login(self.coord)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url(entry))
        self.assertEqual(r.status_code, 200)
        self.assertIn("WORKING_COPY", r["Content-Disposition"])

    def test_supervisor_cannot_export_draft_working_copy(self):
        entry = self._create_entry(finalize=False)
        c = Client()
        c.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = c.get(self._export_url(entry), follow=True)
        self.assertContains(r, "available after this logbook entry is finalized")

    def test_finalized_filename_omits_working_copy(self):
        entry = self._create_entry(finalize=True)
        with self.settings(MEDIA_ROOT=self._media_dir):
            _, filename = doc_exports.build_project_group_logbook_entry_docx_bytes(entry)
        self.assertNotIn("WORKING_COPY", filename)
