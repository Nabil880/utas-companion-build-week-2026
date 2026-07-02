from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.advisory_form_docx import (
    build_advisory_form_docx_context,
    build_advisory_form_docx_images,
    generate_advisory_form_docx,
    generate_final_advisory_form_docx,
    get_existing_final_official_form_docx,
    get_existing_official_form_docx,
)
from apps.advising.advisory_form_public_sign import (
    PUBLIC_SIGN_INVALID_MESSAGE,
    PublicSignTokenError,
    create_public_sign_token,
    get_public_sign_token_by_raw,
    get_valid_public_sign_token,
    hash_public_sign_token,
    record_student_public_form_signature,
)
from apps.advising.advisory_form_registry import FORM_KEY_ADVISING_SESSION
from apps.advising.advisory_form_services import create_draft_form_action, record_advisor_form_signature
from apps.advising.models import AdvisingAction, AdvisingActionGeneratedDocument, AdvisingActionPublicSignToken, AdvisingStudentProfile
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


class AdvisingAdvisoryFormsW3CTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_W3C", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(
            username="w3c_advisor",
            password="w3c-pass",
            first_name="W3C",
            last_name="Advisor",
        )
        cls.other_advisor = User.objects.create_user(
            username="w3c_other",
            password="w3c-pass",
            first_name="Other",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="W3C Advisor",
            email="w3c@example.com",
            role=role,
            branch="MUSCAT",
            unit="EECE",
        )
        StaffProfile.objects.create(
            user=cls.other_advisor,
            name="Other Advisor",
            email="other@example.com",
            role=role,
            branch="MUSCAT",
            unit="EECE",
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(_pdf_bytes(["Student No : 12J8003"]), name="12J8003.pdf"),
            original_name="12J8003.pdf",
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12J8003",
            student_name="W3C Student",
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

    def _sign_action(self):
        action = create_draft_form_action(
            student=self.student,
            actor=self.advisor,
            form_key=FORM_KEY_ADVISING_SESSION,
        )
        record_advisor_form_signature(
            action=action,
            actor=self.advisor,
            form_key=FORM_KEY_ADVISING_SESSION,
            cleaned_data={
                "form_date": "2026-06-07",
                "advisor_name": "W3C Advisor",
                "student_name": "W3C Student",
                "student_id": "12J8003",
                "academic_level": "Diploma",
                "specialization": "Computer Engineering",
                "advising_date": "2026-06-07",
                "department": "Engineering",
            },
            signature_file=ContentFile(_tiny_png(), name="signature.png"),
        )
        action.refresh_from_db()
        return action

    def _create_token(self, action=None):
        action = action or self._sign_action()
        result = create_public_sign_token(action=action, actor=self.advisor)
        return action, result

    def test_token_creation_stores_hash_not_raw_token(self):
        action, result = self._create_token()
        stored = AdvisingActionPublicSignToken.objects.get(pk=result.token.pk)
        self.assertEqual(stored.token_hash, hash_public_sign_token(result.raw_token))
        self.assertNotEqual(stored.token_hash, result.raw_token)
        self.assertFalse(AdvisingActionPublicSignToken.objects.filter(token_hash=result.raw_token).exists())

    def test_public_url_resolves_action_via_hash(self):
        action, result = self._create_token()
        token = get_public_sign_token_by_raw(result.raw_token)
        self.assertIsNotNone(token)
        self.assertEqual(token.action_id, action.pk)

    def test_invalid_token_returns_generic_error(self):
        url = reverse("advising_public_student_sign", args=["not-a-valid-token-value"])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, PUBLIC_SIGN_INVALID_MESSAGE, status_code=404)

    def test_expired_token_returns_generic_error(self):
        action, result = self._create_token()
        token = result.token
        token.expires_at = timezone.now() - timezone.timedelta(minutes=1)
        token.save(update_fields=["expires_at"])
        with self.assertRaises(PublicSignTokenError):
            get_valid_public_sign_token(result.raw_token)
        url = reverse("advising_public_student_sign", args=[result.raw_token])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, PUBLIC_SIGN_INVALID_MESSAGE, status_code=404)

    def test_revoked_token_returns_generic_error(self):
        action, result = self._create_token()
        token = result.token
        token.revoked_at = timezone.now()
        token.save(update_fields=["revoked_at"])
        url = reverse("advising_public_student_sign", args=[result.raw_token])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_cannot_create_link_before_advisor_signed(self):
        action = create_draft_form_action(
            student=self.student,
            actor=self.advisor,
            form_key=FORM_KEY_ADVISING_SESSION,
        )
        self.client.login(username="w3c_advisor", password="w3c-pass")
        response = self.client.post(reverse("advising_public_sign_link_create", args=[action.pk]))
        self.assertEqual(response.status_code, 403)

    def test_cannot_create_link_for_cancelled_action(self):
        action = self._sign_action()
        action.status = AdvisingAction.STATUS_CANCELLED
        action.save(update_fields=["status"])
        self.client.login(username="w3c_advisor", password="w3c-pass")
        response = self.client.post(reverse("advising_public_sign_link_create", args=[action.pk]))
        self.assertEqual(response.status_code, 403)

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"final-docx")
    def test_public_post_records_student_signature_and_status(self, _mock_fill):
        action, result = self._create_token()
        payload_before = dict(action.structured_payload_json or {})
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            url = reverse("advising_public_student_sign", args=[result.raw_token])
            response = self.client.post(
                url,
                {"signature_data": "data:image/png;base64," + __import__("base64").b64encode(_tiny_png()).decode()},
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Form signed successfully")
        action.refresh_from_db()
        self.assertEqual(action.status, AdvisingAction.STATUS_COMPLETED)
        self.assertIsNotNone(action.student_signed_at)
        self.assertTrue(action.student_signature_artifact_id)
        self.assertEqual(action.student_signature_artifact.artifact_type, "ADVISING_ACTION_STUDENT_SIGNATURE")
        self.assertEqual(action.structured_payload_json, payload_before)

    def test_token_used_at_is_set(self):
        action, result = self._create_token()
        with patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"final-docx"):
            with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
                record_student_public_form_signature(
                    token=result.token,
                    signature_file=ContentFile(_tiny_png(), name="signature.png"),
                )
        result.token.refresh_from_db()
        self.assertIsNotNone(result.token.used_at)

    def test_second_post_is_rejected(self):
        action, result = self._create_token()
        with patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"final-docx"):
            with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
                url = reverse("advising_public_student_sign", args=[result.raw_token])
                sig = {"signature_data": "data:image/png;base64," + __import__("base64").b64encode(_tiny_png()).decode()}
                first = self.client.post(url, sig)
                second = self.client.post(url, sig)
        self.assertEqual(first.status_code, 200)
        self.assertContains(second, "Already signed")

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"final-docx")
    def test_final_docx_context_includes_student_signature_date(self, _mock_fill):
        action, result = self._create_token()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            record_student_public_form_signature(
                token=result.token,
                signature_file=ContentFile(_tiny_png(), name="signature.png"),
            )
        action.refresh_from_db()
        ctx = build_advisory_form_docx_context(action)
        self.assertTrue(ctx["student_signature_date"])

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"final-docx")
    def test_final_docx_images_include_both_signatures(self, _mock_fill):
        action, result = self._create_token()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            record_student_public_form_signature(
                token=result.token,
                signature_file=ContentFile(_tiny_png(), name="signature.png"),
            )
        action.refresh_from_db()
        images = build_advisory_form_docx_images(action)
        self.assertIn("advisor_signature", images)
        self.assertIn("student_signature", images)

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"final-docx")
    def test_final_docx_creates_final_kind(self, _mock_fill):
        action, result = self._create_token()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            record_student_public_form_signature(
                token=result.token,
                signature_file=ContentFile(_tiny_png(), name="signature.png"),
            )
        final = get_existing_final_official_form_docx(action)
        self.assertIsNotNone(final)
        self.assertEqual(final.kind, AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX_FINAL)
        self.assertEqual(final.artifact.artifact_type, "ADVISING_ACTION_OFFICIAL_FORM_DOCX_FINAL")

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"docx-bytes")
    def test_advisor_only_docx_remains_untouched(self, mock_fill):
        action = self._sign_action()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            advisor_doc = generate_advisory_form_docx(action=action, actor=self.advisor)
            _, result = self._create_token(action=action)
            record_student_public_form_signature(
                token=result.token,
                signature_file=ContentFile(_tiny_png(), name="signature.png"),
            )
        advisor_doc.refresh_from_db()
        self.assertEqual(get_existing_official_form_docx(action).pk, advisor_doc.pk)
        self.assertEqual(
            AdvisingActionGeneratedDocument.objects.filter(
                action=action,
                kind=AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX,
            ).count(),
            1,
        )

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"final-docx")
    def test_final_docx_generation_is_idempotent(self, mock_fill):
        action, result = self._create_token()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            record_student_public_form_signature(
                token=result.token,
                signature_file=ContentFile(_tiny_png(), name="signature.png"),
            )
            action.refresh_from_db()
            first = generate_final_advisory_form_docx(action=action, actor=self.advisor)
            second = generate_final_advisory_form_docx(action=action, actor=self.advisor)
        self.assertEqual(first.pk, second.pk)
        mock_fill.assert_called_once()

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"final-docx")
    def test_central_audit_events_created_once(self, _mock_fill):
        action, result = self._create_token()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            record_student_public_form_signature(
                token=result.token,
                signature_file=ContentFile(_tiny_png(), name="signature.png"),
            )
            action.refresh_from_db()
            generate_final_advisory_form_docx(action=action, actor=self.advisor)
        self.assertEqual(
            AuditLog.objects.filter(action="ADVISING_ACTION_PUBLIC_LINK_CREATED", entity_id=str(action.pk)).count(),
            1,
        )
        self.assertEqual(
            AuditLog.objects.filter(action="ADVISING_ACTION_STUDENT_SIGNED", entity_id=str(action.pk)).count(),
            1,
        )
        doc_rows = AuditLog.objects.filter(action="ADVISING_ACTION_DOCUMENT_GENERATED", entity_id=str(action.pk))
        final_rows = [row for row in doc_rows if row.after.get("student_signed")]
        self.assertEqual(len(final_rows), 1)
        self.assertEqual(final_rows[0].after.get("document_kind"), AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX_FINAL)

    @patch("apps.advising.advisory_form_docx.fill_docx_template", return_value=b"final-docx")
    def test_repeated_public_get_and_final_download_do_not_duplicate(self, _mock_fill):
        action, result = self._create_token()
        with patch("apps.advising.advisory_form_docx.ensure_advisory_form_template_ready", return_value=Path("tpl.docx")):
            record_student_public_form_signature(
                token=result.token,
                signature_file=ContentFile(_tiny_png(), name="signature.png"),
            )
        url = reverse("advising_public_student_sign", args=[result.raw_token])
        self.client.get(url)
        self.client.get(url)
        self.client.login(username="w3c_advisor", password="w3c-pass")
        download_url = reverse("advising_official_form_docx_final_download", args=[action.pk])
        self.client.get(download_url)
        self.client.get(download_url)
        self.assertEqual(
            AdvisingActionGeneratedDocument.objects.filter(
                action=action,
                kind=AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX_FINAL,
            ).count(),
            1,
        )
        self.assertEqual(
            AuditLog.objects.filter(action="ADVISING_ACTION_DOCUMENT_GENERATED", entity_id=str(action.pk)).count(),
            1,
        )

    def test_non_owner_advisor_denied_create_link(self):
        action = self._sign_action()
        self.client.login(username="w3c_other", password="w3c-pass")
        response = self.client.post(reverse("advising_public_sign_link_create", args=[action.pk]))
        self.assertEqual(response.status_code, 403)
