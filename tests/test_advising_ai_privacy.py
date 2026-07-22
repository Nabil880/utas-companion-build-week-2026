"""Advising AI privacy hardening and OpenAI migration (Phase AI-7B)."""

from __future__ import annotations

import json
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.ai_privacy import (
    build_advising_ai_privacy_summary,
    build_deidentified_advising_ai_packet,
    build_identifier_context,
    packet_contains_leaked_identifiers,
    redact_student_identifiers,
    sanitize_ai_output_text,
    sanitize_transcript_text_for_ai,
)
from apps.advising.ai_services import generate_student_ai_bundle
from apps.advising.models import AdvisingAIOutput, AdvisingStudentProfile
from apps.advising.tasks import analyze_advising_profile_task
from apps.artifacts.models import Artifact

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


def mock_advising_openai_json(*, messages=None, purpose=None, **kwargs):
    p = (purpose or "").lower()
    if "student_insight" in p:
        return (
            {
                "insight_summary": "The advisee shows mixed performance with pressure in network-related courses.",
                "strengths": ["Recovery in technical courses."],
                "focus_areas": ["Networks"],
                "trend_notes": ["Recent semesters are mixed."],
            },
            "gpt-test",
        )
    if "rule_explanation" in p:
        return (
            {
                "intro": "These explanations follow deterministic rule results.",
                "items": [
                    {
                        "rule_code": "progression_eligibility",
                        "rule_label": "Progression",
                        "explanation": "Progression is blocked by the rule engine threshold.",
                        "communication_note": "Explain the blocker clearly.",
                    }
                ],
            },
            "gpt-test",
        )
    if "talking_points" in p:
        return (
            {
                "talking_points": [
                    "Review recovery options for network-related courses with the student.",
                ],
                "meeting_priority": "Monitor",
            },
            "gpt-test",
        )
    if "student_draft" in p:
        return (
            {
                "student_friendly_explanation": "The current plan shows a progression block; the next step is to recover the missing requirement.",
                "tone_note": "Supportive",
            },
            "gpt-test",
        )
    if "projection" in p:
        return (
            {
                "projection_commentary": "This projected semester is exam-heavy.",
                "load_shape_note": "Exam caution",
                "caution_points": ["Multiple assessed theory courses overlap."],
            },
            "gpt-test",
        )
    if "action_draft" in p:
        return (
            {
                "draft_summary": "Discussed recovery steps.",
                "draft_advisor_remarks": "Keep the case open until recovery completes.",
                "draft_follow_up": "Follow up after the next assessment.",
            },
            "gpt-test",
        )
    raise AssertionError(f"Unexpected advising AI purpose: {purpose}")


class AdvisingAIPrivacyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_PRIV", name="Lecturer")
        cls.advisor = User.objects.create_user(
            username="advising_privacy_advisor",
            email="privacy@example.com",
            password="privacy-pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Privacy Advisor",
            email=cls.advisor.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )

    def test_sanitize_transcript_preserves_academic_rows(self):
        parsed = {
            "student_id": "99J90018",
            "student_name": "Aisha Ahmed",
            "birth_date": "01-01-2000",
        }
        transcript = "\n".join(
            [
                "Student No : 99J90018",
                "Student Name : Aisha Ahmed",
                "Semester : 2025 Fall",
                "EGCO2210 COMPUTER NETWORKS 3 F 0 F",
            ]
        )
        ctx = build_identifier_context(profile_id=42, student_id="99J90018", student_name="Aisha Ahmed", parsed_summary=parsed)
        redacted = sanitize_transcript_text_for_ai(transcript, ctx=ctx)
        self.assertNotIn("99J90018", redacted)
        self.assertNotIn("Aisha Ahmed", redacted)
        self.assertIn("EGCO2210", redacted)
        self.assertIn("COMPUTER NETWORKS", redacted)

    def test_privacy_summary_no_leaked_identifiers(self):
        ctx = build_identifier_context(
            profile_id=3,
            student_id="32J9901",
            student_name="Test Student",
            parsed_summary={"student_id": "32J9901", "email": "test@example.com"},
        )
        packet = build_deidentified_advising_ai_packet(
            profile_id=3,
            student_id="32J9901",
            student_name="Test Student",
            parsed_summary={"student_id": "32J9901"},
            academic_bundle={},
            transcript_text="Student Name : Test Student\nEGCO1130 PROGRAMMING 3 B 3.0 P",
        )
        summary = build_advising_ai_privacy_summary(
            ctx=ctx,
            transcript_text="Student Name : Test Student\nStudent No : 32J9901",
            deidentified_packet=packet,
            source_student_id="32J9901",
            source_student_name="Test Student",
            source_email="test@example.com",
        )
        self.assertFalse(packet_contains_leaked_identifiers(packet, ctx))
        blob = json.dumps(summary)
        self.assertNotIn("32J9901", blob)
        self.assertNotIn("Test Student", blob)
        self.assertNotIn("test@example.com", blob)
        self.assertTrue(summary["student_id_removed"])
        self.assertTrue(summary["email_removed"])

    def test_build_deidentified_packet_excludes_identifiers(self):
        packet = build_deidentified_advising_ai_packet(
            profile_id=7,
            student_id="32J9901",
            student_name="Test Student",
            parsed_summary={"student_id": "32J9901", "program": "Computer Engineering"},
            academic_bundle={"gpa_indicators": {"cumulative_gpa": "2.1"}},
            transcript_text="Student Name : Test Student\nEGCO1130 PROGRAMMING 3 B 3.0 P",
        )
        blob = json.dumps(packet)
        self.assertEqual(packet["student_ref"], "ADVISING_PROFILE_7")
        self.assertIn("transcript_evidence", packet)
        self.assertNotIn("32J9901", blob)
        self.assertNotIn("Test Student", blob)
        self.assertIn("EGCO1130", packet["transcript_evidence"])

    def test_sanitize_ai_output_strips_leaked_names(self):
        ctx = build_identifier_context(profile_id=1, student_name="Ahmed Hassan")
        cleaned = sanitize_ai_output_text("Student Ahmed Hassan should review MATH1202.", ctx)
        self.assertNotIn("Ahmed", cleaned)
        self.assertNotIn("Hassan", cleaned)

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.advising.ai_services._openai_chat_completion")
    def test_generate_bundle_outbound_packet_has_no_identifiers(self, mock_openai):
        captured: list[str] = []

        def _record(*, messages, purpose):
            captured.append(messages[1]["content"])
            return mock_advising_openai_json(messages=messages, purpose=purpose)

        mock_openai.side_effect = _record
        transcript = "\n".join(
            [
                "Student No : 32J9902",
                "Student Name : AI Student",
                "MATH1202 CALCULUS 1 3 F 0 F",
            ]
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor,
            file=ContentFile(_pdf_bytes(transcript.splitlines()), name="32J9902.pdf"),
            original_name="32J9902.pdf",
        )
        student = AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="32J9902",
            student_name="AI Student",
            specialization="Computer Engineering",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"student_id": "32J9902", "student_name": "AI Student"},
        )
        generate_student_ai_bundle(
            student=student,
            transcript_text=transcript,
            parsed_summary=student.transcript_summary_json,
            force=True,
        )
        self.assertTrue(captured)
        for blob in captured:
            self.assertNotIn("32J9902", blob)
            self.assertNotIn("AI Student", blob)
            self.assertIn("MATH1202", blob)

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_zip_import_queues_cards_before_ai(self, mock_enqueue):
        from tests.test_advising_phase1 import _import_pdf_lines, _pdf_bytes, _zip_files_with_roster, _zip_upload
        from apps.advising.services import import_transcript_zip

        zip_files = _zip_files_with_roster(
            {
                "student_a.pdf": _pdf_bytes(
                    _import_pdf_lines(
                        [
                            "Student ID: 99J90018",
                            "Student Name: Aisha Ahmed",
                            "CGPA: 2.78",
                        ]
                    )
                ),
            },
            ["99J90018"],
        )
        batch = import_transcript_zip(uploaded_file=_zip_upload(zip_files), user=self.advisor)
        self.assertEqual(batch.status, "IMPORTED")
        self.assertEqual(AdvisingStudentProfile.objects.filter(analysis_status="QUEUED").count(), 1)
        mock_enqueue.assert_called()

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.advising.ai_services._openai_chat_completion")
    def test_status_endpoint_has_no_admin_diagnostics(self, mock_openai):
        from tests.test_advising_ai import _fake_openai_completion

        mock_openai.side_effect = _fake_openai_completion
        transcript = "\n".join(
            [
                "Student ID: 99J90018",
                "Student Name: Aisha Ahmed",
                "EGCO2210 COMPUTER NETWORKS 3 F 0 F",
            ]
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor,
            file=ContentFile(_pdf_bytes(transcript.splitlines()), name="99J90018.pdf"),
            original_name="99J90018.pdf",
        )
        student = AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="99J90018",
            student_name="Aisha Ahmed",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"student_id": "99J90018", "student_name": "Aisha Ahmed"},
        )
        analyze_advising_profile_task(student.pk)
        student.refresh_from_db()
        self.assertEqual(student.analysis_status, "READY")

        self.client.login(username=self.advisor.username, password="privacy-pass")
        response = self.client.get(reverse("advising_profiles_status"), {"ids": str(student.pk)})
        payload = response.json()
        blob = json.dumps(payload)
        self.assertNotIn("admin_message", blob)
        self.assertNotIn("correlation_id", blob)
        self.assertNotIn("Aisha Ahmed", blob)
        self.assertNotIn("99J90018", blob)

    @override_settings(OPENAI_API_KEY="")
    def test_missing_api_key_marks_not_configured(self):
        transcript = "EGCO1130 PROGRAMMING 3 B 3.0 P"
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor,
            file=ContentFile(_pdf_bytes(["line"]), name="handout.pdf"),
        )
        student = AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="32J9903",
            student_name="No AI",
            latest_transcript_artifact=artifact,
            transcript_summary_json={},
        )
        outputs = generate_student_ai_bundle(
            student=student,
            transcript_text=transcript,
            parsed_summary={},
            force=True,
        )
        self.assertEqual(outputs[AdvisingAIOutput.TYPE_STUDENT_INSIGHT].status, AdvisingAIOutput.STATUS_NOT_CONFIGURED)
