"""
Moderation Form test DOCX export: access control, gating, response, and template wiring.
"""

import base64
import io
import tempfile
import zipfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.artifacts.models import Artifact
from apps.exam_moderation.moderation_form_docx import build_moderation_form_docx_context
from apps.exam_moderation.models import ExamModerationRequest
from apps.exam_moderation.tos_docx import build_tos_docx_context

User = get_user_model()

MIN_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _write_minimal_moderation_form_template(path: Path) -> None:
    from docx import Document

    doc = Document()
    # One run per paragraph so {{ }} is not split across WordprocessingML runs.
    p1 = doc.add_paragraph()
    p1.add_run("{{ course_code }}")
    p2 = doc.add_paragraph()
    p2.add_run("{{ sig_moderation_form_moderator_step5 }}")
    doc.save(str(path))


def _completed_request(owner, pc, moderator):
    mod_art = Artifact.objects.create(
        artifact_type="MODERATION_FORM_MODERATOR_SIGNATURE",
        uploaded_by=moderator,
        file=SimpleUploadedFile("mod.png", MIN_PNG, content_type="image/png"),
        original_name="mod.png",
    )
    pc_art = Artifact.objects.create(
        artifact_type="MODERATION_FORM_PC_SIGNATURE",
        uploaded_by=pc,
        file=SimpleUploadedFile("pc.png", MIN_PNG, content_type="image/png"),
        original_name="pc.png",
    )
    return ExamModerationRequest.objects.create(
        created_by=owner,
        owner=owner,
        program_coordinator=pc,
        moderator=moderator,
        source_type="MANUAL",
        semester="S1",
        academic_year="2025-26",
        unit="U1",
        course_code="EXP101",
        course_title="Export Test",
        template_used_for="MID",
        mid_sem_exam_marks=20,
        final_exam_marks=40,
        status="MODERATION_APPROVED",
        moderation_form_moderator_signature=mod_art,
        moderation_form_pc_signature=pc_art,
    )


class ModerationFormDocxExportTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("mf_owner", "mf_o@example.com", "pw-mf-o")
        self.pc = User.objects.create_user("mf_pc", "mf_pc@example.com", "pw-mf-pc")
        self.moderator = User.objects.create_user("mf_mod", "mf_m@example.com", "pw-mf-m")
        self.other = User.objects.create_user("mf_other", "mf_x@example.com", "pw-mf-x")
        self.client = Client(enforce_csrf_checks=False)

        self._tmpdir = tempfile.TemporaryDirectory()
        self.template_path = Path(self._tmpdir.name) / "moderation_form_template.docx"
        _write_minimal_moderation_form_template(self.template_path)

    def tearDown(self):
        self._tmpdir.cleanup()

    def _url(self, pk):
        return reverse("exam_moderation_moderation_form_docx_export", kwargs={"pk": pk})

    def test_owner_download_200_docx(self):
        req = _completed_request(self.owner, self.pc, self.moderator)
        with override_settings(
            EXAM_MODERATION_MODERATION_FORM_DOCX_TEMPLATE_PATH=str(self.template_path)
        ):
            self.client.login(username="mf_owner", password="pw-mf-o")
            r = self.client.get(self._url(req.pk))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(
            r["Content-Type"],
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertTrue(r.content.startswith(b"PK"))
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
            xml = zf.read("word/document.xml").decode("utf-8")
        self.assertNotIn("{{ course_code }}", xml)

    def test_pc_download_200_docx(self):
        req = _completed_request(self.owner, self.pc, self.moderator)
        with override_settings(
            EXAM_MODERATION_MODERATION_FORM_DOCX_TEMPLATE_PATH=str(self.template_path)
        ):
            self.client.login(username="mf_pc", password="pw-mf-pc")
            r = self.client.get(self._url(req.pk))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"PK"))

    def test_moderator_forbidden(self):
        req = _completed_request(self.owner, self.pc, self.moderator)
        with override_settings(
            EXAM_MODERATION_MODERATION_FORM_DOCX_TEMPLATE_PATH=str(self.template_path)
        ):
            self.client.login(username="mf_mod", password="pw-mf-m")
            r = self.client.get(self._url(req.pk))
        self.assertEqual(r.status_code, 403)

    def test_unrelated_user_forbidden(self):
        req = _completed_request(self.owner, self.pc, self.moderator)
        with override_settings(
            EXAM_MODERATION_MODERATION_FORM_DOCX_TEMPLATE_PATH=str(self.template_path)
        ):
            self.client.login(username="mf_other", password="pw-mf-x")
            r = self.client.get(self._url(req.pk))
        self.assertEqual(r.status_code, 403)

    def test_blocked_when_not_completed(self):
        req = _completed_request(self.owner, self.pc, self.moderator)
        ExamModerationRequest.objects.filter(pk=req.pk).update(status="MODERATION_COMPLETED")
        with override_settings(
            EXAM_MODERATION_MODERATION_FORM_DOCX_TEMPLATE_PATH=str(self.template_path)
        ):
            self.client.login(username="mf_owner", password="pw-mf-o")
            r = self.client.get(self._url(req.pk))
        self.assertEqual(r.status_code, 403)

    def test_missing_template_404(self):
        req = _completed_request(self.owner, self.pc, self.moderator)
        missing = Path(self._tmpdir.name) / "nonexistent.docx"
        with override_settings(EXAM_MODERATION_MODERATION_FORM_DOCX_TEMPLATE_PATH=str(missing)):
            self.client.login(username="mf_owner", password="pw-mf-o")
            r = self.client.get(self._url(req.pk))
        self.assertEqual(r.status_code, 404)

    def test_list_page_shows_completed_request_for_owner(self):
        req = _completed_request(self.owner, self.pc, self.moderator)
        self.client.login(username="mf_owner", password="pw-mf-o")
        r = self.client.get(reverse("exam_moderation_list"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "EXP101")
        self.assertContains(r, "Moderation approved")
        self.assertContains(r, reverse("exam_moderation_edit", args=[req.pk]))

    def test_review_page_shows_button_for_pc_completed(self):
        req = _completed_request(self.owner, self.pc, self.moderator)
        self.client.login(username="mf_pc", password="pw-mf-pc")
        r = self.client.get(reverse("exam_moderation_review", kwargs={"pk": req.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Download Moderation Form (DOCX)")
        self.assertContains(r, self._url(req.pk))

    def test_moderation_form_context_includes_footer_fields(self):
        req = _completed_request(self.owner, self.pc, self.moderator)
        text, _images = build_moderation_form_docx_context(req)
        for key in (
            "footer_document_code",
            "footer_full_text",
            "footer_report_code",
            "footer_course_code",
        ):
            self.assertIn(key, text)
            self.assertTrue(text[key])
        self.assertEqual(text["footer_report_code"], "EMF")
        self.assertEqual(text["footer_course_code"], "EXP101")

    def test_tos_context_includes_footer_fields(self):
        req = _completed_request(self.owner, self.pc, self.moderator)
        req.tos_snapshot = {"rows": [], "cognitiveSummary": {}}
        req.save(update_fields=["tos_snapshot"])
        text, _images = build_tos_docx_context(req)
        self.assertEqual(text["footer_report_code"], "TOS")
        self.assertEqual(text["footer_course_code"], "EXP101")
        self.assertIn("footer_document_code", text)
        self.assertIn("footer_full_text", text)
