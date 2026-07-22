"""BS-6C: FYP export/download direct-URL branch isolation regression tests."""

from __future__ import annotations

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
from apps.final_year_projects import document_exports as doc_exports
from apps.final_year_projects import logbook_services as lb_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import supervisor_assessment_services as sa_services
from apps.final_year_projects.models import (
    FYPProjectLogbookMeetingType,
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


def _write_export_templates(media_root: Path) -> None:
    tpl_dir = media_root / "fyp_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    names = (
        doc_exports.SUPERVISOR_MARK_LIST_TEMPLATE,
        doc_exports.INTERIM_PRESENTATION_MARKS_TEMPLATE,
        doc_exports.FINAL_PRESENTATION_POSTER_MARKS_TEMPLATE,
        doc_exports.REPORT_REVIEW_COMMITTEE_MARKS_TEMPLATE,
        doc_exports.PROJECT_GROUP_LOGBOOK_TEMPLATE,
    )
    for name in names:
        doc = Document()
        doc.add_paragraph("{{ group_no }}")
        doc.save(tpl_dir / name)
    approved = tpl_dir / "CE_FYP_Approved_Titles_DOCX_Template.docx"
    doc = Document()
    doc.add_paragraph("{{ department }}")
    doc.save(approved)


def _full_marks_payload(student_pk: int) -> dict:
    prefix = f"student_{student_pk}_"
    payload = {"supervisor_comments": "Draft comments."}
    for task in ("task_1", "task_2", "task_3", "task_4", "final_report"):
        payload[f"{prefix}{task}_mark"] = "8"
    return payload


@override_settings(**FYP_FLAGS)
class FYPExportDirectUrlBranchScopeTests(TestCase):
    """Direct GET to export URLs must not allow cross-branch access by PK guessing."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="fyp_export_branch_media_")
        _write_export_templates(Path(cls._media_dir))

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
        cls.pc = User.objects.create_user("exp_br_pc", "exp_br_pc@test.edu", "pass")
        cls.upc_m = User.objects.create_user("exp_br_upc_m", "exp_br_upc_m@test.edu", "pass")
        cls.coord = User.objects.create_user("exp_br_coord", "exp_br_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("exp_br_sup", "exp_br_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("exp_br_hou", "exp_br_hou@test.edu", "pass")
        cls.upc_n = User.objects.create_user("exp_br_upc_n", "exp_br_upc_n@test.edu", "pass")
        cls.pc_blank = User.objects.create_user("exp_br_pc_blank", "exp_br_pc_blank@test.edu", "pass")
        cls.superuser = User.objects.create_superuser("exp_br_su", "exp_br_su@test.edu", "pass")
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc_m, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.sup, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            _staff(u, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        _staff(
            cls.upc_n,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.NIZWA,
            role=cls.role_upc,
        )
        StaffProfile.objects.create(
            user=cls.pc_blank,
            name="Blank Branch PC",
            email=cls.pc_blank.email,
            unit=EECE_UNIT,
            specialization="Computer Engineering",
            branch="",
            role=cls.role_pc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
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
        cls.proposal.title = "Export Branch Scope Project"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save()

    def setUp(self):
        hou_approve_proposal_for_student_assignment(
            proposal=self.proposal, pc=self.pc, hou=self.hou
        )
        add_student_for_workspace_fixture(
            proposal=self.proposal,
            actor=self.sup,
            student_id="EXP-BR-1",
            student_name="Student One",
        )
        self.workspace = self.proposal.project_workspace
        self.workspace.reference_code = "GRP-EXP-BR"
        self.workspace.save(update_fields=["reference_code", "updated_at"])
        assessment, _ = sa_services.get_or_create_supervisor_assessment(self.workspace, user=self.sup)
        row = assessment.student_marks.get()
        sa_services.update_supervisor_assessment_marks(
            assessment,
            _full_marks_payload(row.proposal_student_id),
            user=self.sup,
        )
        self.logbook_entry = lb_services.create_logbook_entry(
            workspace=self.workspace,
            user=self.sup,
            entry_date=date.today(),
            week_no=1,
            meeting_type=FYPProjectLogbookMeetingType.SUPERVISION_MEETING,
            work_completed="Week 1 notes.",
            issues_or_challenges="",
            next_actions="Continue.",
            supervisor_feedback="Good start.",
        )
        self.client = Client()

    def _workspace_export_urls(self):
        ws = self.workspace.pk
        return {
            "supervisor_mark_list": reverse(
                "final_year_projects:supervisor_mark_list_docx_export", args=[ws]
            ),
            "interim_presentation_marks": reverse(
                "final_year_projects:interim_presentation_marks_docx_export", args=[ws]
            ),
            "final_presentation_poster_marks": reverse(
                "final_year_projects:final_presentation_poster_marks_docx_export", args=[ws]
            ),
            "report_review_committee_marks": reverse(
                "final_year_projects:report_review_committee_marks_docx_export", args=[ws]
            ),
            "bulk_workspace_docx": reverse(
                "final_year_projects:bulk_workspace_fyp_docx_export", args=[ws]
            ),
        }

    def _assert_cross_branch_forbidden(self, user, url, *, msg=""):
        self.client.force_login(user)
        with self.settings(MEDIA_ROOT=self._media_dir):
            response = self.client.get(url)
        self.assertEqual(response.status_code, 403, msg=msg or url)

    def test_cross_branch_nizwa_upc_denied_all_workspace_export_urls(self):
        for label, url in self._workspace_export_urls().items():
            with self.subTest(route=label):
                self._assert_cross_branch_forbidden(self.upc_n, url)

    def test_cross_branch_nizwa_upc_denied_logbook_entry_export_url(self):
        url = reverse(
            "final_year_projects:project_group_logbook_entry_docx_export",
            args=[self.logbook_entry.pk],
        )
        self._assert_cross_branch_forbidden(self.upc_n, url)

    def test_cross_branch_nizwa_upc_denied_template_export_url(self):
        url = reverse("final_year_projects:export_docx", args=[self.tpl.pk])
        self._assert_cross_branch_forbidden(self.upc_n, url)

    def test_blank_branch_user_denied_workspace_export_urls(self):
        for label, url in self._workspace_export_urls().items():
            with self.subTest(route=label):
                self._assert_cross_branch_forbidden(self.pc_blank, url)

    def test_blank_branch_user_denied_template_export_url(self):
        url = reverse("final_year_projects:export_docx", args=[self.tpl.pk])
        self._assert_cross_branch_forbidden(self.pc_blank, url)

    def test_same_branch_level_pc_retains_bulk_export_access(self):
        self.client.force_login(self.coord)
        with self.settings(MEDIA_ROOT=self._media_dir):
            response = self.client.get(self._workspace_export_urls()["bulk_workspace_docx"])
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/zip", response["Content-Type"])

    def test_same_branch_level_pc_retains_supervisor_mark_list_working_copy(self):
        self.client.force_login(self.coord)
        with self.settings(MEDIA_ROOT=self._media_dir):
            response = self.client.get(self._workspace_export_urls()["supervisor_mark_list"])
        self.assertEqual(response.status_code, 200)
        self.assertIn("WORKING_COPY", response["Content-Disposition"])

    def test_same_branch_pc_retains_template_export_access(self):
        self.client.force_login(self.pc)
        with self.settings(
            MEDIA_ROOT=self._media_dir,
            FYP_APPROVED_TITLES_DOCX_TEMPLATE_PATH=str(
                Path(self._media_dir) / "fyp_templates" / "CE_FYP_Approved_Titles_DOCX_Template.docx"
            ),
        ):
            response = self.client.get(reverse("final_year_projects:export_docx", args=[self.tpl.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_superuser_retains_bulk_export_access(self):
        self.client.force_login(self.superuser)
        with self.settings(MEDIA_ROOT=self._media_dir):
            response = self.client.get(self._workspace_export_urls()["bulk_workspace_docx"])
        self.assertEqual(response.status_code, 200)

    def test_superuser_retains_template_export_access(self):
        self.client.force_login(self.superuser)
        with self.settings(
            MEDIA_ROOT=self._media_dir,
            FYP_APPROVED_TITLES_DOCX_TEMPLATE_PATH=str(
                Path(self._media_dir) / "fyp_templates" / "CE_FYP_Approved_Titles_DOCX_Template.docx"
            ),
        ):
            response = self.client.get(reverse("final_year_projects:export_docx", args=[self.tpl.pk]))
        self.assertEqual(response.status_code, 200)
