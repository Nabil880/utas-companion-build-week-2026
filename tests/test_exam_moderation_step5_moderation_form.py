"""
Exam moderation Step 5: Moderation Form foundation (derived header, date of examination).
"""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.artifacts.models import Artifact
from apps.exam_moderation.moderation_form_header import (
    build_moderation_form_header_context,
    date_for_moderation_value,
    section_numbers_display,
    section_numbers_header_display,
    semester_display_for_step5,
    step5_semester_calendar_digit,
)
from apps.exam_moderation.models import (
    ExamModerationCLO,
    ExamModerationMappingRow,
    ExamModerationRequest,
)
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class ModerationFormHeaderUnitTests(TestCase):
    def test_step5_semester_calendar_digit_month_ranges(self):
        self.assertEqual(step5_semester_calendar_digit(date(2026, 1, 15)), "1")
        self.assertEqual(step5_semester_calendar_digit(date(2026, 9, 1)), "1")
        self.assertEqual(step5_semester_calendar_digit(date(2026, 12, 31)), "1")
        self.assertEqual(step5_semester_calendar_digit(date(2026, 2, 1)), "2")
        self.assertEqual(step5_semester_calendar_digit(date(2026, 6, 30)), "2")
        self.assertEqual(step5_semester_calendar_digit(date(2026, 7, 1)), "3")
        self.assertEqual(step5_semester_calendar_digit(date(2026, 8, 31)), "3")

    def test_semester_display_jul_aug_falls_back_to_request(self):
        owner = User.objects.create_user(username="semfb", email="semfb@example.com", password="x")
        req = ExamModerationRequest.objects.create(
            created_by=owner,
            owner=owner,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="X",
            course_title="T",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
        )
        with patch(
            "apps.exam_moderation.moderation_form_header.timezone.localdate",
            return_value=date(2026, 7, 10),
        ):
            self.assertEqual(semester_display_for_step5(req), "3")

    def test_section_numbers_from_mapping_rows(self):
        owner = User.objects.create_user(username="hdr1", email="hdr1@example.com", password="x")
        req = ExamModerationRequest.objects.create(
            created_by=owner,
            owner=owner,
            source_type="MANUAL",
            semester="S2",
            academic_year="2026-27",
            unit="Eng",
            course_code="ZZZ100",
            course_title="Test",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
        )
        ExamModerationMappingRow.objects.create(
            request=req,
            sort_order=0,
            question_type="MCQ_TF_MATCHING",
            section_label="Section A",
            question_no="1",
            clo_no="CLO1",
            cognitive_level="REMEMBER",
            marks=5,
        )
        ExamModerationMappingRow.objects.create(
            request=req,
            sort_order=1,
            question_type="SHORT_ANSWER",
            section_label="Section B",
            question_no="2a",
            clo_no="CLO1",
            cognitive_level="APPLY",
            marks=10,
        )
        self.assertIn("Section A: 1", section_numbers_display(req))
        self.assertIn("Section B: 2a", section_numbers_display(req))

    def test_section_numbers_manual_text_overrides_mapping_derivation(self):
        owner = User.objects.create_user(username="hdr_sn", email="hdr_sn@example.com", password="x")
        req = ExamModerationRequest.objects.create(
            created_by=owner,
            owner=owner,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="SN1",
            course_title="T",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
            section_numbers_text="1, 2, 3",
        )
        ExamModerationMappingRow.objects.create(
            request=req,
            sort_order=0,
            question_type="MCQ_TF_MATCHING",
            section_label="Section A",
            question_no="99",
            clo_no="CLO1",
            cognitive_level="REMEMBER",
            marks=5,
        )
        self.assertEqual(section_numbers_header_display(req), "1, 2, 3")
        ctx = build_moderation_form_header_context(req)
        self.assertEqual(ctx["section_numbers"], "1, 2, 3")

    def test_date_for_moderation_prefers_moderator_assigned(self):
        owner = User.objects.create_user(username="hdr2", email="hdr2@example.com", password="x")
        from django.utils import timezone

        t0 = timezone.now()
        req = ExamModerationRequest.objects.create(
            created_by=owner,
            owner=owner,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="A",
            course_title="T",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
            submitted_at=t0,
            moderator_assigned_at=t0,
        )
        d = date_for_moderation_value(req)
        self.assertEqual(d, timezone.localtime(req.moderator_assigned_at).date())

    def test_build_header_includes_branch_and_teacher(self):
        owner = User.objects.create_user(username="hdr3", email="hdr3@example.com", password="x")
        StaffProfile.objects.create(
            user=owner,
            name="Lecturer Display",
            email=owner.email,
            branch=UtasBranch.SOHAR,
        )
        req = ExamModerationRequest.objects.create(
            created_by=owner,
            owner=owner,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="Unit-X",
            course_code="CO123",
            course_title="Course Title",
            specialization="CE",
            level="L4",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
        )
        ctx = build_moderation_form_header_context(req)
        self.assertEqual(ctx["course_code"], "CO123")
        self.assertEqual(ctx["course_teacher_coordinator"], "Lecturer Display")
        self.assertIn("Sohar", ctx["branch"])


class ExamModerationStep5IntegrationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="s5_owner",
            email="s5_owner@example.com",
            password="pw-s5",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="S5 Owner",
            email=self.owner.email,
            branch=UtasBranch.MUSCAT,
        )
        self.pc = User.objects.create_user(
            username="s5_pc",
            email="s5_pc@example.com",
            password="pw-s5-pc",
        )
        StaffProfile.objects.create(
            user=self.pc,
            name="S5 PC",
            email=self.pc.email,
            branch=UtasBranch.MUSCAT,
        )
        self.client = Client(enforce_csrf_checks=False)

    def _draft_request(self):
        return ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U-S5",
            course_code="S5100",
            course_title="Step Five Course",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
        )

    def test_edit_renders_step5_and_prior_steps(self):
        self._draft_request()
        req = ExamModerationRequest.objects.get(course_code="S5100")
        self.client.login(username="s5_owner", password="pw-s5")
        r = self.client.get(reverse("exam_moderation_edit", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        c = r.content.decode()
        self.assertIn("Step 1 · Course Outcomes", c)
        self.assertIn("Step 2 · Mapping Matrix", c)
        self.assertIn("Step 3 · Review Mapping Matrix", c)
        self.assertIn("Step 4 · ToS Preview", c)
        self.assertIn("Step 5 · Moderation Form", c)
        self.assertIn("id_date_of_examination", c)
        self.assertIn("id_section_numbers_text", c)

    def test_save_date_of_examination(self):
        req = self._draft_request()
        ExamModerationCLO.objects.create(
            request=req,
            clo_no="1",
            clo_text="Outcome",
            contact_hours=1.0,
            included_for="MID_AND_FINAL",
            sort_order=0,
        )
        ExamModerationMappingRow.objects.create(
            request=req,
            sort_order=0,
            question_type="MCQ_TF_MATCHING",
            section_label="Section A",
            question_no="1",
            clo_no="CLO1",
            cognitive_level="REMEMBER",
            marks=5,
        )
        self.client.login(username="s5_owner", password="pw-s5")
        post_data = {
            "semester": "S1",
            "academic_year": "2026-27",
            "unit": "U-S5",
            "course_code": "S5100",
            "course_title": "Step Five Course",
            "nature_of_course": "Theory with Lab",
            "level": "",
            "specialization": "",
            "template_used_for": "MID",
            "mid_sem_exam_marks": "20",
            "final_exam_marks": "40",
            "date_of_examination": "2026-11-15",
            "section_numbers_text": "1, 2, 3",
            "clos-0-clo_no": "1",
            "clos-0-clo_text": "Outcome",
            "clos-0-contact_hours": "1",
            "clos-0-included_for": "MID_AND_FINAL",
            "mm-mcq-0-question_no": "1",
            "mm-mcq-0-clo_no": "CLO1",
            "mm-mcq-0-cognitive_level": "REMEMBER",
            "mm-mcq-0-marks": "5",
        }
        for i in range(1, 10):
            post_data[f"clos-{i}-clo_no"] = ""
            post_data[f"clos-{i}-clo_text"] = ""
            post_data[f"clos-{i}-contact_hours"] = ""
            post_data[f"clos-{i}-included_for"] = "MID_AND_FINAL"
        for group in ("short", "long"):
            post_data[f"mm-{group}-0-question_no"] = ""
            post_data[f"mm-{group}-0-clo_no"] = ""
            post_data[f"mm-{group}-0-cognitive_level"] = ""
            post_data[f"mm-{group}-0-marks"] = ""
        r = self.client.post(reverse("exam_moderation_edit", args=[req.pk]), post_data)
        self.assertEqual(r.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.date_of_examination, date(2026, 11, 15))
        self.assertEqual(req.section_numbers_text, "1, 2, 3")

    def test_step5_header_shows_derived_course_code_on_edit(self):
        req = self._draft_request()
        self.client.login(username="s5_owner", password="pw-s5")
        r = self.client.get(reverse("exam_moderation_edit", args=[req.pk]))
        self.assertContains(r, "S5100", status_code=200)
        self.assertContains(r, "Step Five Course", status_code=200)

    def test_pc_review_step5_readonly_no_date_input(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="PCS5",
            course_title="PC Step5",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="SUBMITTED_TO_PROGRAM_COORDINATOR",
            workflow=wf,
            date_of_examination=date(2026, 12, 1),
        )
        self.client.login(username="s5_pc", password="pw-s5-pc")
        r = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        c = r.content.decode()
        self.assertIn("Step 5 · Moderation Form", c)
        self.assertNotIn("id_date_of_examination", c)
        self.assertIn("1 Dec 2026", c)

    def test_moderator_layout_and_submission_files_labels_present(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        mod = User.objects.create_user(username="s5_modx", email="s5_modx@example.com", password="pw-modx")
        StaffProfile.objects.create(user=mod, name="S5 Mod", email=mod.email, branch=UtasBranch.MUSCAT)
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            moderator=mod,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="S5LBL",
            course_title="Labels",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATOR_ASSIGNED",
            workflow=wf,
            course_outcomes_complete=True,
            mapping_matrix_complete=True,
            tos_generated_ok=True,
        )
        req.supporting_documents_artifact = Artifact.objects.create(
            artifact_type="SUPPORTING_DOCUMENTS",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(b"k", name="key.pdf"),
            original_name="key.pdf",
        )
        req.exam_paper_artifact = Artifact.objects.create(
            artifact_type="EXAM_PAPER",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(b"v1", name="v1.pdf"),
            original_name="v1.pdf",
        )
        req.exam_paper_version_2_artifact = Artifact.objects.create(
            artifact_type="EXAM_PAPER_VERSION_2",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(b"v2", name="v2.pdf"),
            original_name="v2.pdf",
        )
        req.save(
            update_fields=[
                "supporting_documents_artifact",
                "exam_paper_artifact",
                "exam_paper_version_2_artifact",
            ]
        )

        self.client.login(username="s5_modx", password="pw-modx")
        r = self.client.get(reverse("exam_moderation_moderator_view", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        c = r.content.decode()
        self.assertIn("Submission files", c)
        self.assertIn("Key answers / marking scheme", c)
        self.assertIn("Exam paper — Version 1", c)
        self.assertIn("Exam paper — Version 2", c)
        self.assertIn("Return to lecturer", c)
        self.assertIn("Sign and submit to PC", c)

    def _submitted_request_with_files(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        mod = User.objects.create_user(username="s5_modvf", email="s5_modvf@example.com", password="pw-modvf")
        StaffProfile.objects.create(user=mod, name="S5 Mod VF", email=mod.email, branch=UtasBranch.MUSCAT)
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            moderator=mod,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="S5VIEW",
            course_title="Viewer",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="SUBMITTED_TO_PROGRAM_COORDINATOR",
            workflow=wf,
            course_outcomes_complete=True,
            mapping_matrix_complete=True,
            tos_generated_ok=True,
        )
        req.supporting_documents_artifact = Artifact.objects.create(
            artifact_type="SUPPORTING_DOCUMENTS",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(b"%PDF-1.4\nx", name="key.pdf"),
            original_name="key.pdf",
        )
        req.exam_paper_artifact = Artifact.objects.create(
            artifact_type="EXAM_PAPER",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(b"%PDF-1.4\ny", name="v1.pdf"),
            original_name="v1.pdf",
        )
        req.save(update_fields=["supporting_documents_artifact", "exam_paper_artifact"])
        return req, mod

    def test_pc_submission_files_show_view_not_download(self):
        req, _ = self._submitted_request_with_files()
        self.client.login(username="s5_pc", password="pw-s5-pc")
        r = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Submission files")
        self.assertContains(r, ">View</a>", html=False)
        self.assertNotContains(r, ">Download</a>", html=False)
        self.assertContains(r, "Not uploaded")

    def test_pc_and_moderator_can_open_protected_submission_file_view(self):
        req, mod = self._submitted_request_with_files()
        self.client.login(username="s5_pc", password="pw-s5-pc")
        r_pc = self.client.get(reverse("exam_moderation_submission_file_view", args=[req.pk, "key_answers"]))
        self.assertEqual(r_pc.status_code, 200)
        self.assertIn("inline;", r_pc.headers.get("Content-Disposition", ""))

        self.client.login(username="s5_modvf", password="pw-modvf")
        r_mod = self.client.get(reverse("exam_moderation_submission_file_view", args=[req.pk, "exam_paper_v1"]))
        self.assertEqual(r_mod.status_code, 200)
        self.assertIn("inline;", r_mod.headers.get("Content-Disposition", ""))

    def test_unauthorized_user_cannot_open_protected_submission_file_view(self):
        req, _ = self._submitted_request_with_files()
        outsider = User.objects.create_user(username="s5_out", email="s5_out@example.com", password="pw-out")
        StaffProfile.objects.create(user=outsider, name="Out", email=outsider.email, branch=UtasBranch.MUSCAT)
        self.client.login(username="s5_out", password="pw-out")
        r = self.client.get(reverse("exam_moderation_submission_file_view", args=[req.pk, "key_answers"]))
        self.assertEqual(r.status_code, 403)

    def test_invalid_file_kind_is_rejected(self):
        req, _ = self._submitted_request_with_files()
        self.client.login(username="s5_pc", password="pw-s5-pc")
        r = self.client.get(reverse("exam_moderation_submission_file_view", args=[req.pk, "other_kind"]))
        self.assertEqual(r.status_code, 404)

    def test_non_previewable_legacy_file_shows_safe_message(self):
        req, _ = self._submitted_request_with_files()
        req.exam_paper_version_2_artifact = Artifact.objects.create(
            artifact_type="EXAM_PAPER_VERSION_2",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(b"legacy", name="legacy.docx"),
            original_name="legacy.docx",
        )
        req.save(update_fields=["exam_paper_version_2_artifact"])
        self.client.login(username="s5_pc", password="pw-s5-pc")
        r = self.client.get(reverse("exam_moderation_submission_file_view", args=[req.pk, "exam_paper_v2"]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "This file cannot be previewed in the browser.")
