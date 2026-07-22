"""Advising AI job traceability and safe status (Phase AI-7C)."""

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
from apps.advising.ai_jobs import create_advising_ai_job
from apps.advising.ai_privacy import build_advising_ai_privacy_summary, build_identifier_context
from apps.advising.models import AdvisingAIJob, AdvisingStudentProfile
from apps.advising.services import enqueue_profile_analysis_tasks
from apps.advising.tasks import analyze_advising_profile_task
from apps.artifacts.models import Artifact
from apps.platform_ai.errors import AIErrorCode, PlatformAIError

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


class AdvisingAIJobTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_JOBS", name="Lecturer")
        cls.advisor = User.objects.create_user(
            username="advising_jobs_advisor",
            email="jobs@example.com",
            password="jobs-pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Jobs Advisor",
            email=cls.advisor.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )

    def _make_student(self, student_id="32J8801", name="Job Test Student"):
        transcript = "\n".join(
            [
                f"Student No : {student_id}",
                f"Student Name : {name}",
                "MATH1202 CALCULUS 1 3 F 0 F",
            ]
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor,
            file=ContentFile(_pdf_bytes(transcript.splitlines()), name=f"{student_id}.pdf"),
            original_name=f"{student_id}.pdf",
        )
        return AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id=student_id,
            student_name=name,
            specialization="Computer Engineering",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"student_id": student_id, "student_name": name},
        )

    def test_enqueue_creates_queued_job(self):
        student = self._make_student()
        with self.captureOnCommitCallbacks(execute=True):
            enqueue_profile_analysis_tasks([student.pk], requested_by=self.advisor)
        job = AdvisingAIJob.objects.filter(profile=student).order_by("-id").first()
        self.assertIsNotNone(job)
        self.assertEqual(job.status, AdvisingAIJob.Status.QUEUED)
        self.assertEqual(job.requested_by_id, self.advisor.pk)
        self.assertTrue(job.correlation_id)

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.advising.ai_services._openai_chat_completion")
    def test_task_transitions_queued_running_completed(self, mock_openai):
        from tests.test_advising_ai import _fake_openai_completion

        mock_openai.side_effect = _fake_openai_completion
        student = self._make_student()
        job = create_advising_ai_job(student, requested_by=self.advisor)
        analyze_advising_profile_task(student.pk, job.pk)
        job.refresh_from_db()
        student.refresh_from_db()
        self.assertEqual(job.status, AdvisingAIJob.Status.COMPLETED)
        self.assertIsNotNone(job.started_at)
        self.assertIsNotNone(job.completed_at)
        self.assertTrue(job.input_hash)
        self.assertIn("student_name_removed", job.privacy_summary_json)
        self.assertEqual(student.analysis_status, "READY")

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.advising.ai_services._openai_chat_completion")
    def test_platform_ai_error_marks_failed_job(self, mock_openai):
        mock_openai.side_effect = PlatformAIError(
            code=AIErrorCode.AI_UPSTREAM,
            user_message="The AI service is temporarily unavailable.",
            admin_message="provider timeout",
            correlation_id="corr-test-123",
        )
        student = self._make_student()
        job = create_advising_ai_job(student)
        analyze_advising_profile_task(student.pk, job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, AdvisingAIJob.Status.FAILED)
        self.assertEqual(job.correlation_id, "corr-test-123")
        self.assertIn("temporarily unavailable", job.user_message)
        diag_blob = json.dumps(job.admin_diagnostic_json)
        self.assertNotIn("transcript_evidence", diag_blob)
        self.assertNotIn("messages", diag_blob)
        self.assertNotIn("MATH1202", diag_blob)
        self.assertNotIn("Job Test Student", diag_blob)

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.advising.ai_services._openai_chat_completion")
    def test_unexpected_exception_failed_without_pii(self, mock_openai):
        mock_openai.side_effect = ValueError("synthetic failure with 32J8801")
        student = self._make_student()
        job = create_advising_ai_job(student)
        analyze_advising_profile_task(student.pk, job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, AdvisingAIJob.Status.FAILED)
        blob = json.dumps(job.admin_diagnostic_json)
        self.assertNotIn("32J8801", blob)
        self.assertNotIn("Job Test Student", blob)
        self.assertNotIn("transcript_evidence", blob)

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.advising.ai_services._openai_chat_completion")
    def test_status_endpoint_safe_fields_only(self, mock_openai):
        from tests.test_advising_ai import _fake_openai_completion

        mock_openai.side_effect = _fake_openai_completion
        student = self._make_student()
        analyze_advising_profile_task(student.pk)
        self.client.login(username=self.advisor.username, password="jobs-pass")
        response = self.client.get(reverse("advising_profiles_status"), {"ids": str(student.pk)})
        payload = response.json()["profiles"][0]
        blob = json.dumps(payload)
        self.assertIn("privacy_status", payload)
        self.assertNotIn("admin_diagnostic_json", blob)
        self.assertNotIn("transcript_evidence", blob)
        self.assertNotIn("Job Test Student", blob)
        self.assertNotIn("32J8801", blob)

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.advising.ai_services._openai_chat_completion")
    def test_failed_status_includes_correlation_id(self, mock_openai):
        mock_openai.side_effect = PlatformAIError(
            code=AIErrorCode.AI_UPSTREAM,
            user_message="Unavailable.",
            admin_message="detail",
            correlation_id="support-abc",
        )
        student = self._make_student()
        analyze_advising_profile_task(student.pk)
        self.client.login(username=self.advisor.username, password="jobs-pass")
        response = self.client.get(reverse("advising_profiles_status"), {"ids": str(student.pk)})
        payload = response.json()["profiles"][0]
        self.assertEqual(payload.get("correlation_id"), "support-abc")
        self.assertIn("Reference ID", payload.get("status_label", ""))

    @patch("apps.advising.tasks.analyze_advising_profile_task.delay")
    def test_zip_import_does_not_call_openai_in_http(self, mock_delay):
        mock_delay.return_value.id = "test-celery-task-id"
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
        with self.captureOnCommitCallbacks(execute=True):
            batch = import_transcript_zip(uploaded_file=_zip_upload(zip_files), user=self.advisor)
        self.assertEqual(batch.status, "IMPORTED")
        self.assertTrue(AdvisingStudentProfile.objects.filter(analysis_status="QUEUED").exists())
        mock_delay.assert_called()
        self.assertEqual(AdvisingAIJob.objects.count(), 1)

    def test_privacy_summary_flags(self):
        ctx = build_identifier_context(
            profile_id=9,
            student_id="99J90018",
            student_name="Aisha Ahmed",
            parsed_summary={"student_id": "99J90018", "student_name": "Aisha Ahmed"},
        )
        transcript = "Student Name : Aisha Ahmed\nStudent No : 99J90018\nEGCO2210 NETWORKS 3 F 0 F"
        from apps.advising.ai_privacy import build_deidentified_advising_ai_packet

        packet = build_deidentified_advising_ai_packet(
            profile_id=9,
            student_id="99J90018",
            student_name="Aisha Ahmed",
            parsed_summary={"student_id": "99J90018"},
            academic_bundle={},
            transcript_text=transcript,
        )
        summary = build_advising_ai_privacy_summary(
            ctx=ctx,
            transcript_text=transcript,
            deidentified_packet=packet,
            source_student_id="99J90018",
            source_student_name="Aisha Ahmed",
        )
        blob = json.dumps(summary)
        self.assertTrue(summary["student_name_removed"])
        self.assertTrue(summary["student_id_removed"])
        self.assertTrue(summary["academic_rows_preserved_hint"])
        self.assertNotIn("Aisha", blob)
        self.assertNotIn("99J90018", blob)
