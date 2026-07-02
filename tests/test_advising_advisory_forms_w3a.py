from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.advisory_form_registry import (
    FORM_KEY_ADVISING_SESSION,
    FORM_KEY_LEVEL_MIXING_UNDERTAKING,
    FORM_KEY_PROBATION_UNDERTAKING,
    get_form_definition,
)
from apps.advising.advisory_form_services import (
    build_initial_payload,
    create_draft_form_action,
    payload_from_form_cleaned_data,
    record_advisor_form_signature,
)
from apps.advising.models import AdvisingAction, AdvisingActionGeneratedDocument, AdvisingStudentProfile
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


class AdvisingAdvisoryFormsW3ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_W3A", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(
            username="w3a_advisor",
            password="w3a-pass",
            first_name="W3A",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="W3A Advisor",
            email="w3a@example.com",
            role=role,
            branch="MUSCAT",
            unit="EECE",
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        "Student No : 12J8001 Department : Engineering",
                        "Student Name : W3A Student Specialization : Computer Engineering",
                        "Semester : 2026 Spring",
                        "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                    ]
                ),
                name="12J8001.pdf",
            ),
            original_name="12J8001.pdf",
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12J8001",
            student_name="W3A Student",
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

    def _login(self):
        self.client.login(username="w3a_advisor", password="w3a-pass")

    def test_create_advising_session_draft_prefills_profile_fields(self):
        payload = build_initial_payload(student=self.student, actor=self.advisor, form_key=FORM_KEY_ADVISING_SESSION)
        self.assertEqual(payload["student_id"], "12J8001")
        self.assertEqual(payload["student_name"], "W3A Student")
        self.assertEqual(payload["specialization"], "Computer Engineering")
        self.assertEqual(payload["previous_semester_sgpa"], "2.45")
        self.assertEqual(payload["level_cgpa"], "2.50")
        self.assertEqual(payload["schema_version"], 1)

    def test_checkbox_payload_stored_as_booleans(self):
        payload = payload_from_form_cleaned_data({"cae": True, "eece": False, "fall": True})
        self.assertIs(payload["cae"], True)
        self.assertIs(payload["eece"], False)
        self.assertIs(payload["fall"], True)
        self.assertNotIn("☑", str(payload.values()))

    def test_advisor_sign_freezes_payload_and_sets_advisor_signed(self):
        action = create_draft_form_action(
            student=self.student,
            actor=self.advisor,
            form_key=FORM_KEY_ADVISING_SESSION,
        )
        cleaned = {
            "form_date": "2026-06-07",
            "advisor_name": "W3A Advisor",
            "student_name": "W3A Student",
            "student_id": "12J8001",
            "academic_level": "Diploma",
            "specialization": "Computer Engineering",
            "advising_date": "2026-06-07",
            "cae": True,
        }
        record_advisor_form_signature(
            action=action,
            actor=self.advisor,
            form_key=FORM_KEY_ADVISING_SESSION,
            cleaned_data=cleaned,
            signature_file=ContentFile(_tiny_png(), name="signature.png"),
        )
        action.refresh_from_db()
        self.assertEqual(action.status, AdvisingAction.STATUS_ADVISOR_SIGNED)
        self.assertIsNotNone(action.payload_frozen_at)
        self.assertIsNotNone(action.advisor_signed_at)
        self.assertEqual(action.structured_payload_json["cae"], True)

    def test_advisor_signature_stored_as_artifact(self):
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
                "advisor_name": "W3A Advisor",
                "student_name": "W3A Student",
                "student_id": "12J8001",
                "academic_level": "Diploma",
                "specialization": "Computer Engineering",
                "advising_date": "2026-06-07",
            },
            signature_file=ContentFile(_tiny_png(), name="signature.png"),
        )
        action.refresh_from_db()
        self.assertTrue(action.advisor_signature_artifact_id)
        self.assertEqual(action.advisor_signature_artifact.artifact_type, "ADVISING_ACTION_ADVISOR_SIGNATURE")

    def test_signing_emits_central_audit_log(self):
        action = create_draft_form_action(
            student=self.student,
            actor=self.advisor,
            form_key=FORM_KEY_ADVISING_SESSION,
        )
        before = AuditLog.objects.filter(action="ADVISING_ACTION_ADVISOR_SIGNED", entity_id=str(action.pk)).count()
        record_advisor_form_signature(
            action=action,
            actor=self.advisor,
            form_key=FORM_KEY_ADVISING_SESSION,
            cleaned_data={
                "form_date": "2026-06-07",
                "advisor_name": "W3A Advisor",
                "student_name": "W3A Student",
                "student_id": "12J8001",
                "academic_level": "Diploma",
                "specialization": "Computer Engineering",
                "advising_date": "2026-06-07",
            },
            signature_file=ContentFile(_tiny_png(), name="signature.png"),
        )
        after = AuditLog.objects.filter(action="ADVISING_ACTION_ADVISOR_SIGNED", entity_id=str(action.pk)).count()
        self.assertEqual(after, before + 1)
        row = AuditLog.objects.filter(action="ADVISING_ACTION_ADVISOR_SIGNED", entity_id=str(action.pk)).latest("id")
        self.assertEqual(row.after["student_id"], "12J8001")
        self.assertEqual(row.after["form_template_key"], get_form_definition(FORM_KEY_ADVISING_SESSION)["form_template_key"])

    def test_probation_undertaking_form_creates_with_correct_form_template_key(self):
        action = create_draft_form_action(
            student=self.student,
            actor=self.advisor,
            form_key=FORM_KEY_PROBATION_UNDERTAKING,
        )
        self.assertEqual(action.action_type, AdvisingAction.TYPE_FORM_PROBATION_UNDERTAKING)
        self.assertEqual(
            action.form_template_key,
            get_form_definition(FORM_KEY_PROBATION_UNDERTAKING)["form_template_key"],
        )

    def test_level_mixing_undertaking_form_creates_with_correct_form_template_key(self):
        action = create_draft_form_action(
            student=self.student,
            actor=self.advisor,
            form_key=FORM_KEY_LEVEL_MIXING_UNDERTAKING,
        )
        self.assertEqual(action.action_type, AdvisingAction.TYPE_FORM_LEVEL_MIXING_UNDERTAKING)
        self.assertEqual(
            action.form_template_key,
            get_form_definition(FORM_KEY_LEVEL_MIXING_UNDERTAKING)["form_template_key"],
        )

    def test_workspace_shows_active_action_links_and_official_form_action_list(self):
        create_draft_form_action(student=self.student, actor=self.advisor, form_key=FORM_KEY_ADVISING_SESSION)
        self._login()
        response = self.client.get(reverse("advising_workspace", args=[self.student.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("advising_official_form_start", args=[self.student.pk, FORM_KEY_ADVISING_SESSION]))
        self.assertContains(response, "Academic Advising Session")
        self.assertContains(response, "Probation Student Undertaking")
        self.assertNotContains(response, 'disabled title="Coming soon"')

    def test_legacy_advising_action_behavior_still_works(self):
        from apps.advising.action_services import create_or_update_action

        action = create_or_update_action(
            student=self.student,
            actor=self.advisor,
            cleaned_data={
                "action_type": AdvisingAction.TYPE_MEETING,
                "title": "Legacy meeting",
                "summary": "Still works",
                "meeting_date": None,
                "meeting_mode": "",
                "courses": [],
            },
        )
        self.assertEqual(action.action_type, AdvisingAction.TYPE_MEETING)
        self.assertFalse(action.is_official_form)

    def test_no_docx_generated_on_w3a_sign(self):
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
                "advisor_name": "W3A Advisor",
                "student_name": "W3A Student",
                "student_id": "12J8001",
                "academic_level": "Diploma",
                "specialization": "Computer Engineering",
                "advising_date": "2026-06-07",
            },
            signature_file=ContentFile(_tiny_png(), name="signature.png"),
        )
        self.assertEqual(AdvisingActionGeneratedDocument.objects.filter(action=action).count(), 0)

    def test_workspace_post_sign_via_form_view(self):
        action = create_draft_form_action(
            student=self.student,
            actor=self.advisor,
            form_key=FORM_KEY_ADVISING_SESSION,
        )
        self._login()
        response = self.client.post(
            reverse("advising_official_form_edit", args=[self.student.pk, FORM_KEY_ADVISING_SESSION, action.pk]),
            {
                "submit_action": "sign",
                "form_date": "2026-06-07",
                "advisor_name": "W3A Advisor",
                "student_name": "W3A Student",
                "student_id": "12J8001",
                "academic_level": "Diploma",
                "specialization": "Computer Engineering",
                "advising_date": "2026-06-07",
                "department": "Engineering",
                "academic_year": "2026",
                "semester": "2026 Spring",
                "previous_semester_sgpa": "2.45",
                "level_cgpa": "2.50",
                "signature": SimpleUploadedFile("sig.png", _tiny_png(), content_type="image/png"),
            },
        )
        self.assertEqual(response.status_code, 302)
        action.refresh_from_db()
        self.assertEqual(action.status, AdvisingAction.STATUS_ADVISOR_SIGNED)
