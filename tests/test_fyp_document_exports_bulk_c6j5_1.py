"""FYP Phase C6J5.1 — working-copy DOCX exports and bulk workspace ZIP."""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import zipfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from docx import Document

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import document_exports as doc_exports
from apps.final_year_projects import logbook_services as lb_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import supervisor_assessment_services as sa_services
from apps.final_year_projects.models import (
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


def _write_all_templates(media_root: Path) -> None:
    tpl_dir = media_root / "fyp_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    templates = (
        doc_exports.SUPERVISOR_MARK_LIST_TEMPLATE,
        doc_exports.INTERIM_PRESENTATION_MARKS_TEMPLATE,
        doc_exports.FINAL_PRESENTATION_POSTER_MARKS_TEMPLATE,
        doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_TEMPLATE,
        doc_exports.PROJECT_GROUP_LOGBOOK_TEMPLATE,
    )
    for name in templates:
        doc = Document()
        doc.add_paragraph(f"{{{{ group_no }}}}")
        doc.save(tpl_dir / name)


def _full_marks_payload(student_pk: int) -> dict:
    prefix = f"student_{student_pk}_"
    payload = {"supervisor_comments": "Draft comments."}
    for task in ("task_1", "task_2", "task_3", "task_4", "final_report"):
        payload[f"{prefix}{task}_mark"] = "8"
    return payload


@override_settings(**FYP_FLAGS)
class FYPDocumentExportsBulkC6J51Tests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="fyp_c6j51_media_")
        _write_all_templates(Path(cls._media_dir))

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
        cls.pc = User.objects.create_user("c6j51_pc", "c6j51_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6j51_upc", "c6j51_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6j51_coord", "c6j51_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6j51_sup", "c6j51_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6j51_hou", "c6j51_hou@test.edu", "pass")
        cls.student_user = User.objects.create_user("c6j51_student", "c6j51_student@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6j51_upc_s", "c6j51_upc_s@test.edu", "pass")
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
        cls.proposal.title = "C6J51 Bulk Export Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        student = add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="C6J51-1",
            student_name="Student One",
        )
        self.workspace = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.workspace.reference_code = "GRP-C6J51"
        self.workspace.save(update_fields=["reference_code", "updated_at"])
        assessment, _ = sa_services.get_or_create_supervisor_assessment(self.workspace, user=self.sup)
        row = assessment.student_marks.get()
        sa_services.update_supervisor_assessment_marks(
            assessment,
            _full_marks_payload(row.proposal_student_id),
            user=self.sup,
        )
        self.draft_entry = lb_services.create_logbook_entry(
            workspace=self.workspace,
            user=self.sup,
            entry_date=date.today(),
            week_no=2,
            meeting_type=FYPProjectLogbookMeetingType.SUPERVISION_MEETING,
            work_completed="Draft meeting notes.",
            issues_or_challenges="",
            next_actions="Continue build.",
            supervisor_feedback="On track.",
        )
        self.final_entry = lb_services.create_logbook_entry(
            workspace=self.workspace,
            user=self.sup,
            entry_date=date.today() + timedelta(days=7),
            week_no=3,
            meeting_type=FYPProjectLogbookMeetingType.SUPERVISION_MEETING,
            work_completed="Finalized meeting notes.",
            issues_or_challenges="",
            next_actions="Next sprint.",
            supervisor_feedback="Good.",
        )
        lb_services.finalize_logbook_entry(entry=self.final_entry, user=self.sup)
        self.client = Client()

    def _bulk_url(self):
        return reverse(
            "final_year_projects:bulk_workspace_fyp_docx_export",
            args=[self.workspace.pk],
        )

    def _supervisor_export_url(self):
        return reverse(
            "final_year_projects:supervisor_mark_list_docx_export",
            args=[self.workspace.pk],
        )

    def test_working_copy_permission_roles(self):
        self.assertTrue(fyp_perm.user_may_export_working_copy_fyp_docx(self.coord, self.workspace))
        self.assertTrue(fyp_perm.user_may_export_working_copy_fyp_docx(self.pc, self.workspace))
        self.assertTrue(fyp_perm.user_may_export_working_copy_fyp_docx(self.upc, self.workspace))
        self.assertTrue(fyp_perm.user_may_export_working_copy_fyp_docx(self.hou, self.workspace))
        self.assertFalse(fyp_perm.user_may_export_working_copy_fyp_docx(self.sup, self.workspace))
        self.assertFalse(fyp_perm.user_may_export_working_copy_fyp_docx(self.student_user, self.workspace))
        self.assertFalse(fyp_perm.user_may_export_working_copy_fyp_docx(self.upc_s, self.workspace))

    def test_level_pc_can_export_supervisor_mark_list_working_copy(self):
        self.client.force_login(self.coord)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = self.client.get(self._supervisor_export_url())
        self.assertEqual(r.status_code, 200)
        self.assertIn("WORKING_COPY", r["Content-Disposition"])

    def test_supervisor_cannot_export_supervisor_mark_list_before_finalize(self):
        self.client.force_login(self.sup)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = self.client.get(self._supervisor_export_url(), follow=True)
        self.assertContains(r, "available only after supervisor assessment is finalized")

    def test_level_pc_can_download_bulk_zip(self):
        self.client.force_login(self.coord)
        with self.settings(MEDIA_ROOT=self._media_dir):
            r = self.client.get(self._bulk_url())
        self.assertEqual(r.status_code, 200)
        self.assertIn("application/zip", r["Content-Type"])
        self.assertIn("FYP_Workspace_Documents_", r["Content-Disposition"])
        with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
            names = archive.namelist()
        self.assertTrue(any("Supervisor_Mark_List" in name for name in names))
        self.assertTrue(any("WORKING_COPY" in name for name in names))
        self.assertTrue(any("Meeting_1_" in name and "WORKING_COPY" in name for name in names))
        self.assertTrue(any("Meeting_2_" in name and "WORKING_COPY" not in name for name in names))

    def test_supervisor_cannot_bulk_export(self):
        self.client.force_login(self.sup)
        r = self.client.get(self._bulk_url())
        self.assertEqual(r.status_code, 403)

    def test_bulk_export_audit_without_raw_content(self):
        self.client.force_login(self.pc)
        with self.settings(MEDIA_ROOT=self._media_dir):
            self.client.get(self._bulk_url())
        log_entry = AuditLog.objects.filter(action="FYP_WORKSPACE_BULK_DOCX_EXPORTED").latest("id")
        self.assertEqual(log_entry.after["workspace_id"], self.workspace.pk)
        self.assertGreaterEqual(log_entry.after["included_count"], 1)
        after_text = json.dumps(log_entry.after)
        self.assertNotIn("work_completed", after_text)
        self.assertNotIn("supervisor_feedback", after_text)

    def test_build_workspace_bulk_docx_zip_bytes_skips_missing_components(self):
        with self.settings(MEDIA_ROOT=self._media_dir):
            result = doc_exports.build_workspace_bulk_docx_zip_bytes(self.workspace, self.coord)
        self.assertGreaterEqual(len(result.included_filenames), 2)
        self.assertTrue(any("Supervisor_Mark_List" in name for name in result.included_filenames))
