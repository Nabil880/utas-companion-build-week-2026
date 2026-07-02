from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.advisory_form_docx import (
    AdvisoryFormDocxError,
    CHECKBOX_CHECKED,
    CHECKBOX_UNCHECKED,
    build_advisory_form_docx_context,
    build_advisory_form_docx_images,
    ensure_advisory_form_template_ready,
    generate_advisory_form_docx,
    get_advisory_form_template_path,
    get_existing_official_form_docx,
)
from apps.advising.advisory_form_registry import (
    FORM_KEY_ADVISING_SESSION,
    FORM_KEY_LEVEL_MIXING_UNDERTAKING,
    FORM_KEY_PROBATION_UNDERTAKING,
)
from apps.advising.advisory_form_services import create_draft_form_action, record_advisor_form_signature
from apps.advising.models import AdvisingActionGeneratedDocument, AdvisingStudentProfile
from apps.artifacts.models import Artifact
from apps.workflows.models import AuditLog


User = get_user_model()


def _pdf_bytes(lines):
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    y = 800
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 18
    pdf.save()
    return buffer.getvalue()


def _tiny_png():
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82"
    )


class AdvisingAdvisoryFormsW3BTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_W3B", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(
            username="w3b_advisor",
            password="w3b-pass",
            first_name="W3B",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="W3B Advisor",
            email="w3b@example.com",
            role=role,
            branch="MUSCAT",
            unit="EECE",
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(_pdf_bytes(["Student No : 12J8002"]), name="12J8002.pdf"),
            original_name="12J8002.pdf",
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12J8002",
            student_name="W3B Student",
            specialization="Computer Engineering",
            academic_level="Diploma",
            level="Diploma",
            department="Engineering",
            current_semester_label="2026 Spring",
            semester_gpa="2.45",
            level_gpa="2.50",
            cumulative_gpa="2.55",
            latest_transcript_artifact=artifact,
        )

    def _sign_action(self, *, form_key=FORM_KEY_ADVISING_SESSION, extra_cleaned=None):
        action = create_draft_form_action(student=self.student, actor=self.advisor, form_key=form_key)
        cleaned = {
            "form_date": "2026-06-07",
            "advisor_name": "W3B Advisor",
            "student_name": "W3B Student",
            "student_id": "12J8002",
            "academic_level": "Diploma",
            "specialization": "Computer Engineering",
            "advising_date": "2026-06-07",
            "cae": True,
            "eece": False,
            "fall": True,
            "department": "Engineering",
        }
        if form_key == FORM_KEY_LEVEL_MIXING_UNDERTAKING:
            cleaned.update(
                {
                    "current_level": "Diploma",
                    "target_level": "Advanced Diploma",
                    "mixed_courses": "EGCO3120",
                }
            )
            cleaned.pop("advising_date", None)
        if extra_cleaned:
            cleaned.update(extra_cleaned)
        record_advisor_form_signature(
            action=action,
            actor=self.advisor,
            form_key=form_key,
            cleaned_data=cleaned,
            signature_file=ContentFile(_tiny_png(), name="signature.png"),
        )
        action.refresh_from_db()
        return action

    def test_docx_context_contains_shared_fields(self):
        action = self._sign_action()
        ctx = build_advisory_form_docx_context(action)
        for field in ("department", "student_name", "student_id", "advisor_name", "specialization"):
            self.assertIn(field, ctx)
            self.assertTrue(ctx[field])
        self.assertIn("advisor_signature_date", ctx)
        self.assertIn("student_signature_date", ctx)
        self.assertEqual(ctx["student_signature_date"], "")

    def test_checkbox_booleans_convert_to_symbols(self):
        action = self._sign_action()
        ctx = build_advisory_form_docx_context(action)
        self.assertEqual(ctx["cae"], CHECKBOX_CHECKED)
        self.assertEqual(ctx["eece"], CHECKBOX_UNCHECKED)
        self.assertEqual(ctx["fall"], CHECKBOX_CHECKED)

    def test_advisor_signature_image_bytes_passed_to_fill_docx_template(self):
        action = self._sign_action()
        images = build_advisory_form_docx_images(action)
        self.assertIn("advisor_signature", images)
        self.assertEqual(images["advisor_signature"], _tiny_png())
        self.assertNotIn("student_signature", images)

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"docx-bytes")
    def test_fill_docx_template_receives_advisor_signature_image(self, mock_fill):
        action = self._sign_action()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            generate_advisory_form_docx(action=action, actor=self.advisor)
        mock_fill.assert_called_once()
        images = mock_fill.call_args.kwargs["images"]
        self.assertIn("advisor_signature", images)
        self.assertNotIn("student_signature", images)

    def test_cannot_generate_docx_before_advisor_signed(self):
        action = create_draft_form_action(
            student=self.student,
            actor=self.advisor,
            form_key=FORM_KEY_ADVISING_SESSION,
        )
        with self.assertRaises(AdvisoryFormDocxError):
            generate_advisory_form_docx(action=action, actor=self.advisor)

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"docx-bytes")
    def test_generated_docx_document_record_created(self, _mock_fill):
        action = self._sign_action()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            document = generate_advisory_form_docx(action=action, actor=self.advisor)
        self.assertEqual(document.kind, AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX)
        self.assertEqual(document.template_key, action.form_template_key)
        self.assertEqual(document.artifact.artifact_type, "ADVISING_ACTION_OFFICIAL_FORM_DOCX")

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"docx-bytes")
    def test_repeated_download_does_not_create_duplicate_document_records(self, mock_fill):
        action = self._sign_action()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            first = generate_advisory_form_docx(action=action, actor=self.advisor)
            second = generate_advisory_form_docx(action=action, actor=self.advisor)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(
            AdvisingActionGeneratedDocument.objects.filter(
                action=action,
                kind=AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX,
            ).count(),
            1,
        )
        mock_fill.assert_called_once()

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"docx-bytes")
    def test_document_generated_audit_event_created_once(self, _mock_fill):
        action = self._sign_action()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            generate_advisory_form_docx(action=action, actor=self.advisor)
            generate_advisory_form_docx(action=action, actor=self.advisor)
        rows = AuditLog.objects.filter(action="ADVISING_ACTION_DOCUMENT_GENERATED", entity_id=str(action.pk))
        self.assertEqual(rows.count(), 1)
        row = rows.get()
        self.assertEqual(row.after["action_id"], action.pk)
        self.assertEqual(row.after["action_type"], action.action_type)
        self.assertEqual(row.after["form_template_key"], action.form_template_key)
        self.assertTrue(row.after.get("artifact_id"))

    def test_each_form_type_resolves_correct_template(self):
        cases = (
            (FORM_KEY_ADVISING_SESSION, "utas_academic_advising_session_template.docx"),
            (FORM_KEY_PROBATION_UNDERTAKING, "utas_academic_probation_student_undertaking_template.docx"),
            (FORM_KEY_LEVEL_MIXING_UNDERTAKING, "utas_mixing_higher_level_courses_undertaking_template.docx"),
        )
        for form_key, filename in cases:
            action = self._sign_action(form_key=form_key)
            path = get_advisory_form_template_path(action)
            self.assertTrue(str(path).replace("\\", "/").endswith(f"media/advising_templates/{filename}"))

    def test_missing_template_fails_gracefully(self):
        action = self._sign_action()
        missing = Path("media/advising_templates/does_not_exist.docx")
        with patch("apps.advising.advisory_form_docx.get_advisory_form_template_path", return_value=missing):
            with self.assertRaises(AdvisoryFormDocxError) as cm:
                ensure_advisory_form_template_ready(action)
            self.assertIn("not available", cm.exception.user_message.lower())

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"docx-bytes")
    def test_download_view_returns_docx_for_signed_action(self, _mock_fill):
        action = self._sign_action()
        self.client.login(username="w3b_advisor", password="w3b-pass")
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            url = reverse("advising_official_form_docx_download", args=[action.pk])
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("wordprocessingml", response["Content-Type"])
        self.assertTrue(get_existing_official_form_docx(action))

    def test_download_view_denied_before_advisor_signed(self):
        action = create_draft_form_action(
            student=self.student,
            actor=self.advisor,
            form_key=FORM_KEY_ADVISING_SESSION,
        )
        self.client.login(username="w3b_advisor", password="w3b-pass")
        url = reverse("advising_official_form_docx_download", args=[action.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)
