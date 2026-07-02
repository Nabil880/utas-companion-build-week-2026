"""
Exam moderation: exam paper uploads are PDF-only (form + server validation).
"""

import base64

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.artifacts.models import Artifact
from apps.exam_moderation.forms import ExamPaperUploadForm
from apps.exam_moderation.models import ExamModerationCLO, ExamModerationMappingRow, ExamModerationRequest, SecureExamPaper
from apps.exam_moderation.paper_access import has_exam_paper_v1
from apps.exam_moderation.services import CloInput, MappingRowInput, build_tos_preview
from apps.exam_moderation.validators import validate_exam_paper_is_pdf

User = get_user_model()

MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _valid_pdf_upload(name="exam.pdf"):
    return SimpleUploadedFile(
        name,
        b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF",
        content_type="application/pdf",
    )


def _fake_pdf_png_bytes():
    """PNG content with .pdf filename (invalid magic)."""
    png = base64.b64decode(MIN_PNG_B64)
    return SimpleUploadedFile("exam.pdf", png, content_type="application/pdf")


class ExamPaperPdfValidatorTests(TestCase):
    def test_accepts_valid_pdf_magic(self):
        f = _valid_pdf_upload()
        validate_exam_paper_is_pdf(f)  # no exception

    def test_rejects_wrong_extension(self):
        f = _valid_pdf_upload("exam.docx")
        with self.assertRaises(ValidationError) as ctx:
            validate_exam_paper_is_pdf(f)
        self.assertIn("pdf", str(ctx.exception).lower())

    def test_rejects_non_pdf_bytes_with_pdf_name(self):
        f = _fake_pdf_png_bytes()
        with self.assertRaises(ValidationError) as ctx:
            validate_exam_paper_is_pdf(f)
        self.assertIn("valid pdf", str(ctx.exception).lower())


class ExamPaperUploadFormTests(TestCase):
    def test_pdf_passes_form(self):
        form = ExamPaperUploadForm(
            {},
            {"file": _valid_pdf_upload()},
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_non_pdf_rejected_clear_message(self):
        form = ExamPaperUploadForm(
            {},
            {"file": _fake_pdf_png_bytes()},
        )
        self.assertFalse(form.is_valid())
        err = form.errors["file"][0]
        self.assertIn("valid PDF", err)


class ExamModerationExamPaperUploadViewTests(TestCase):
    """Integration: exam_moderation_edit accepts PDF and rejects non-PDF."""

    def setUp(self):
        self.owner = User.objects.create_user(
            username="pdf_owner",
            email="pdf_owner@example.com",
            password="pw-pdf-owner",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Owner",
            email=self.owner.email,
            branch=UtasBranch.SOHAR,
        )
        self.client = Client(enforce_csrf_checks=False)

    def _draft_with_tos(self):
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            source_type="MANUAL",
            semester="S1",
            academic_year="2025-26",
            unit="U",
            course_code="PDF101",
            course_title="Paper",
            nature_of_course="Theory with Lab",
            level="Bachelor",
            specialization="CE",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
            course_outcomes_complete=True,
            mapping_matrix_complete=True,
            tos_generated_ok=True,
        )
        ExamModerationCLO.objects.create(
            request=req,
            clo_no="1",
            clo_text="O1",
            contact_hours=30.0,
            included_for="MID",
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
            marks=20,
        )
        clos = list(req.clos.all())
        mapping_inputs = [
            MappingRowInput(
                question_type=r.question_type,
                section_label=r.section_label,
                question_no=r.question_no,
                clo_no=r.clo_no,
                cognitive_level=r.cognitive_level,
                marks=float(r.marks),
            )
            for r in req.mapping_rows.all()
        ]
        req.tos_snapshot = build_tos_preview(
            template_used_for=req.template_used_for,
            level=req.level or "",
            clos=clos,
            rows=mapping_inputs,
            mid_marks_total=req.mid_sem_exam_marks,
            final_marks_total=req.final_exam_marks,
        )
        req.save(update_fields=["tos_snapshot"])
        return req

    def _edit_post_data(self, req):
        req.refresh_from_db()
        c = req.clos.first()
        m = req.mapping_rows.first()
        data = {
            "semester": req.semester,
            "academic_year": req.academic_year,
            "unit": req.unit,
            "course_code": req.course_code,
            "course_title": req.course_title,
            "nature_of_course": req.nature_of_course,
            "level": req.level,
            "specialization": req.specialization,
            "template_used_for": req.template_used_for,
            "mid_sem_exam_marks": req.mid_sem_exam_marks,
            "final_exam_marks": req.final_exam_marks,
            "clos-0-clo_no": c.clo_no,
            "clos-0-clo_text": c.clo_text,
            "clos-0-contact_hours": str(c.contact_hours),
            "clos-0-included_for": c.included_for,
            "mm-mcq-0-question_no": m.question_no,
            "mm-mcq-0-clo_no": m.clo_no,
            "mm-mcq-0-cognitive_level": m.cognitive_level,
            "mm-mcq-0-marks": str(m.marks),
            "section_numbers_text": (req.section_numbers_text or "").strip(),
            "date_of_examination": req.date_of_examination.isoformat() if req.date_of_examination else "",
        }
        for i in range(1, 10):
            data[f"clos-{i}-clo_no"] = ""
            data[f"clos-{i}-clo_text"] = ""
            data[f"clos-{i}-contact_hours"] = ""
            data[f"clos-{i}-included_for"] = "MID_AND_FINAL"
        for group in ("short", "long"):
            data[f"mm-{group}-0-question_no"] = ""
            data[f"mm-{group}-0-clo_no"] = ""
            data[f"mm-{group}-0-cognitive_level"] = ""
            data[f"mm-{group}-0-marks"] = ""
        return data

    def test_edit_page_shows_pdf_only_copy(self):
        req = self._draft_with_tos()
        self.client.login(username="pdf_owner", password="pw-pdf-owner")
        r = self.client.get(reverse("exam_moderation_edit", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("PDF only", html)
        self.assertIn('accept="application/pdf,.pdf"', html)

    def test_post_pdf_upload_creates_artifact(self):
        req = self._draft_with_tos()
        self.client.login(username="pdf_owner", password="pw-pdf-owner")
        data = self._edit_post_data(req)
        data["file"] = _valid_pdf_upload()
        r = self.client.post(reverse("exam_moderation_edit", args=[req.pk]), data)
        self.assertEqual(r.status_code, 200)
        req.refresh_from_db()
        self.assertTrue(has_exam_paper_v1(req))
        paper = SecureExamPaper.objects.filter(
            moderation_request=req,
            version=SecureExamPaper.VERSION_EXAM_1,
            is_active=True,
        ).first()
        self.assertIsNotNone(paper)
        self.assertIsNone(req.exam_paper_artifact_id)

    def test_post_non_pdf_rejected(self):
        req = self._draft_with_tos()
        self.client.login(username="pdf_owner", password="pw-pdf-owner")
        data = self._edit_post_data(req)
        data["file"] = _fake_pdf_png_bytes()
        r = self.client.post(reverse("exam_moderation_edit", args=[req.pk]), data)
        self.assertEqual(r.status_code, 200)
        req.refresh_from_db()
        self.assertFalse(has_exam_paper_v1(req))
        self.assertIsNone(req.exam_paper_artifact_id)
        self.assertContains(r, "valid PDF")
