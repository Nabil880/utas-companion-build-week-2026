"""Course Audit AI background jobs (Phase CA-AI-1)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.ai_jobs import (
    active_course_audit_ai_job,
    course_audit_ai_job_status_dict,
    create_course_audit_ai_job,
)
from apps.course_audit.models import CourseAuditAIJob, CourseAuditRequest
from apps.course_audit.tasks import run_course_audit_ai_job
from apps.workflows.models import WorkflowInstance

User = get_user_model()


def _fake_course_audit_upload_corpora(_req):
    ch = {
        "file": "handout.pdf",
        "unit": "page 1",
        "heading": "Test",
        "text": "Synthetic handout text for course audit AI job tests.",
        "captions": [],
        "category": "",
    }
    return ([ch], None, None, None)


class CourseAuditAiJobsTests(TestCase):
    """HTTP enqueue + Celery task behavior with mocked OpenAI / pipeline."""

    @classmethod
    def setUpTestData(cls):
        cls.pc_role = Role.objects.create(key="PROGRAM_COORDINATOR", name="Program Coordinator")
        cls.lecturer_role = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.curriculum_committee, _ = Committee.objects.get_or_create(
            name="Curriculum Committee CAJOB",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            defaults={"active": True},
        )

        cls.creator = User.objects.create_user(
            username="ca_job_creator",
            email="ca-job-creator@example.com",
            password="pw",
        )
        cls.pc = User.objects.create_user(
            username="ca_job_pc",
            email="ca-job-pc@example.com",
            password="pw",
        )
        cls.superuser = User.objects.create_superuser(
            username="ca_job_super",
            email="ca-job-super@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.creator,
            name="Creator",
            email=cls.creator.email,
            role=cls.lecturer_role,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="PC",
            email=cls.pc.email,
            role=cls.pc_role,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        cls.cc = User.objects.create_user(
            username="ca_job_cc",
            email="ca-job-cc@example.com",
            password="pw",
        )
        cc_prof = StaffProfile.objects.create(
            user=cls.cc,
            name="CC",
            email=cls.cc.email,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        CommitteeMembership.objects.create(
            committee=cls.curriculum_committee,
            staff_profile=cc_prof,
            role="MEMBER",
        )
        cls.course = Course.objects.create(
            code="EGCO7777",
            title="Course Audit AI Jobs",
            unit="EECE",
            active=True,
        )
        cls.cdp = CDPDocument.objects.create(
            owner=cls.creator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            data={"faculty": [{"name": "Creator", "email": cls.creator.email}]},
        )

    def _sent_to_pc_request(self) -> CourseAuditRequest:
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code, "cdp_document_id": self.cdp.id},
            created_by=self.creator,
        )
        req = CourseAuditRequest.objects.create(
            workflow=wf,
            course=self.course,
            cdp_document=self.cdp,
            created_by=self.creator,
            status="SENT_TO_PC",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
            pc_assigned_to=self.pc,
            cc_assigned_to=self.cc,
        )
        return req

    def _pdf_upload(self):
        return SimpleUploadedFile("handout.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

    def _attach_theory_current(self, req: CourseAuditRequest):
        self.client.force_login(self.creator)
        self.client.post(
            reverse("course_audit_detail", args=[req.id]),
            {"action": "upload_THEORY_CURRENT", "file": self._pdf_upload()},
        )

    @override_settings(OPENAI_API_KEY="sk-test-course-audit-job")
    def test_enqueue_posts_redirect_and_does_not_call_openai(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)

        openai_mock = MagicMock(side_effect=AssertionError("OpenAI must not run in HTTP request"))
        delay_mock = MagicMock(return_value=MagicMock(id="fake-task-id"))

        self.client.force_login(self.pc)
        with patch("apps.course_audit.services.load_upload_corpora", side_effect=_fake_course_audit_upload_corpora):
            with patch("apps.platform_ai.client.call_openai_chat_json", openai_mock):
                with patch("apps.course_audit.views.run_course_audit_ai_job.delay", delay_mock):
                    r = self.client.post(
                        reverse("course_audit_detail", args=[req.id]),
                        {"action": "run_ai"},
                    )
        self.assertEqual(r.status_code, 302)
        delay_mock.assert_called_once()
        openai_mock.assert_not_called()
        req.refresh_from_db()
        self.assertEqual(req.status, "SENT_TO_PC")

    @override_settings(OPENAI_API_KEY="")
    def test_missing_openai_key_blocks_enqueue(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)
        delay_mock = MagicMock(return_value=MagicMock(id="fake-task-id"))
        self.client.force_login(self.pc)
        with patch("apps.course_audit.services.load_upload_corpora", side_effect=_fake_course_audit_upload_corpora):
            with patch("apps.course_audit.views.run_course_audit_ai_job.delay", delay_mock):
                self.client.post(reverse("course_audit_detail", args=[req.id]), {"action": "run_ai"})
        delay_mock.assert_not_called()

    @override_settings(OPENAI_API_KEY="sk-test-course-audit-job")
    def test_active_job_blocks_second_enqueue(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)
        create_course_audit_ai_job(req, self.pc)

        self.client.force_login(self.pc)
        delay_mock = MagicMock()
        with patch("apps.course_audit.views.run_course_audit_ai_job.delay", delay_mock):
            self.client.post(reverse("course_audit_detail", args=[req.id]), {"action": "run_ai"})
        delay_mock.assert_not_called()
        self.assertEqual(CourseAuditAIJob.objects.filter(request=req).count(), 1)

    @override_settings(OPENAI_API_KEY="sk-test-course-audit-job")
    def test_terminal_failed_allows_retry_enqueue(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)
        j = create_course_audit_ai_job(req, self.pc)
        j.status = CourseAuditAIJob.Status.FAILED
        j.completed_at = timezone.now()
        j.save(update_fields=["status", "completed_at", "updated_at"])

        delay_mock = MagicMock(return_value=MagicMock(id="retry-task"))
        self.client.force_login(self.pc)
        with patch("apps.course_audit.services.load_upload_corpora", side_effect=_fake_course_audit_upload_corpora):
            with patch("apps.course_audit.views.run_course_audit_ai_job.delay", delay_mock):
                self.client.post(reverse("course_audit_detail", args=[req.id]), {"action": "run_ai"})
        self.assertEqual(delay_mock.call_count, 1)
        self.assertEqual(CourseAuditAIJob.objects.filter(request=req).count(), 2)

    @override_settings(OPENAI_API_KEY="sk-test-course-audit-job")
    def test_pc_can_cancel_queued_ai_job(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)
        job = create_course_audit_ai_job(req, self.pc)
        self.assertEqual(job.status, CourseAuditAIJob.Status.QUEUED)

        self.client.force_login(self.pc)
        r = self.client.post(reverse("course_audit_detail", args=[req.id]), {"action": "cancel_ai_job"})
        self.assertEqual(r.status_code, 302)
        job.refresh_from_db()
        req.refresh_from_db()
        self.assertEqual(job.status, CourseAuditAIJob.Status.CANCELLED)
        self.assertIsNone(active_course_audit_ai_job(req))
        self.assertEqual(req.ai_error, "")

    @override_settings(OPENAI_API_KEY="sk-test-course-audit-job")
    def test_cannot_cancel_running_job_from_ui(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)
        job = create_course_audit_ai_job(req, self.pc)
        job.status = CourseAuditAIJob.Status.RUNNING
        job.save(update_fields=["status", "updated_at"])

        self.client.force_login(self.pc)
        r = self.client.post(reverse("course_audit_detail", args=[req.id]), {"action": "cancel_ai_job"})
        self.assertEqual(r.status_code, 302)
        job.refresh_from_db()
        self.assertEqual(job.status, CourseAuditAIJob.Status.RUNNING)

    @override_settings(OPENAI_API_KEY="sk-test-course-audit-job")
    def test_cancelled_job_allows_retry_enqueue(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)
        create_course_audit_ai_job(req, self.pc)
        self.client.force_login(self.pc)
        self.client.post(reverse("course_audit_detail", args=[req.id]), {"action": "cancel_ai_job"})
        delay_mock = MagicMock(return_value=MagicMock(id="retry-after-cancel"))
        with patch("apps.course_audit.services.load_upload_corpora", side_effect=_fake_course_audit_upload_corpora):
            with patch("apps.course_audit.views.run_course_audit_ai_job.delay", delay_mock):
                self.client.post(reverse("course_audit_detail", args=[req.id]), {"action": "run_ai"})
        delay_mock.assert_called_once()

    def test_course_audit_ai_job_status_dict_cancelled_is_terminal(self):
        req = self._sent_to_pc_request()
        job = create_course_audit_ai_job(req, self.pc)
        job.status = CourseAuditAIJob.Status.CANCELLED
        job.completed_at = timezone.now()
        job.save(update_fields=["status", "completed_at", "updated_at"])
        d = course_audit_ai_job_status_dict(job)
        self.assertTrue(d["is_terminal"])
        self.assertIn("cancelled", d["user_message"].lower())

    def test_worker_skips_cancelled_job(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)
        job = create_course_audit_ai_job(req, self.pc)
        job.status = CourseAuditAIJob.Status.CANCELLED
        job.completed_at = timezone.now()
        job.save(update_fields=["status", "completed_at", "updated_at"])
        run_course_audit_ai_job(job.id)
        job.refresh_from_db()
        self.assertEqual(job.status, CourseAuditAIJob.Status.CANCELLED)

    def test_status_json_excludes_admin_diagnostic(self):
        req = self._sent_to_pc_request()
        job = create_course_audit_ai_job(req, self.pc)
        self.client.force_login(self.pc)
        url = reverse(
            "course_audit_ai_job_status",
            kwargs={"pk": req.pk, "job_id": job.pk},
        )
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertNotIn("admin_diagnostic_json", data)
        self.assertIn("job_id", data)
        self.assertIn("is_terminal", data)
        self.assertIn("broker_task_state", data)

    def test_status_json_queued_user_message_matches_background_pattern(self):
        req = self._sent_to_pc_request()
        job = create_course_audit_ai_job(req, self.pc)
        self.client.force_login(self.pc)
        url = reverse("course_audit_ai_job_status", kwargs={"pk": req.pk, "job_id": job.pk})
        data = self.client.get(url).json()
        self.assertEqual(data["status"], "QUEUED")
        self.assertIn("background worker", data["user_message"].lower())

    @patch("apps.course_audit.ai_jobs._course_audit_ai_async_result")
    def test_poll_reconciles_queued_when_broker_failure(self, mock_ar):
        req = self._sent_to_pc_request()
        job = create_course_audit_ai_job(req, self.pc)
        job.celery_task_id = "fake-celery-id"
        job.save(update_fields=["celery_task_id", "updated_at"])
        fake_ar = MagicMock()
        fake_ar.state = "FAILURE"
        fake_ar.traceback = "Synthetic traceback"
        fake_ar.result = ValueError("synthetic worker failure")
        mock_ar.return_value = fake_ar

        self.client.force_login(self.pc)
        url = reverse("course_audit_ai_job_status", kwargs={"pk": req.pk, "job_id": job.pk})
        data = self.client.get(url).json()
        self.assertEqual(data["status"], "FAILED")
        self.assertTrue(data["is_terminal"])
        job.refresh_from_db()
        self.assertEqual(job.status, CourseAuditAIJob.Status.FAILED)
        self.assertTrue((job.error_code or "").startswith("BROKER_"))
        req.refresh_from_db()
        self.assertIn("synthetic worker failure", req.ai_error.lower())
        self.assertIn("run id (audit trace)", req.ai_error.lower())

    @patch("apps.course_audit.ai_jobs._course_audit_ai_async_result")
    def test_poll_does_not_reconcile_when_broker_pending(self, mock_ar):
        req = self._sent_to_pc_request()
        job = create_course_audit_ai_job(req, self.pc)
        job.celery_task_id = "fake-celery-id"
        job.save(update_fields=["celery_task_id", "updated_at"])
        fake_ar = MagicMock()
        fake_ar.state = "PENDING"
        mock_ar.return_value = fake_ar

        self.client.force_login(self.pc)
        url = reverse("course_audit_ai_job_status", kwargs={"pk": req.pk, "job_id": job.pk})
        data = self.client.get(url).json()
        self.assertEqual(data["status"], "QUEUED")
        self.assertFalse(data["is_terminal"])
        job.refresh_from_db()
        self.assertEqual(job.status, CourseAuditAIJob.Status.QUEUED)

    @patch("apps.course_audit.tasks.mark_course_audit_ai_job_running", side_effect=RuntimeError("db save failed"))
    def test_task_promote_running_failure_marks_job_failed(self, _mock_mark_running):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)
        job = create_course_audit_ai_job(req, self.pc)
        run_course_audit_ai_job(job.id)
        job.refresh_from_db()
        self.assertEqual(job.status, CourseAuditAIJob.Status.FAILED)
        self.assertEqual(job.error_code, "PROMOTE_RUNNING_FAILED")
        req.refresh_from_db()
        self.assertIn("db save failed", req.ai_error.lower())
        self.assertIn("run id (audit trace)", req.ai_error.lower())

    def test_ai_audited_blocks_run_ai_action_for_normal_pc(self):
        req = self._sent_to_pc_request()
        req.status = "AI_AUDITED"
        req.audit_result_json = {"overall_summary": "x", "pc_review": [], "cc_review": []}
        req.ai_ran_at = timezone.now()
        req.save()
        self.client.force_login(self.pc)
        delay_mock = MagicMock()
        with patch("apps.course_audit.views.run_course_audit_ai_job.delay", delay_mock):
            r = self.client.post(reverse("course_audit_detail", args=[req.id]), {"action": "run_ai"})
        self.assertEqual(r.status_code, 403)
        delay_mock.assert_not_called()

    @override_settings(OPENAI_API_KEY="sk-test")
    def test_superuser_may_rerun_ai_after_ai_audited(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)
        req.pc_assigned_to = self.superuser
        req.status = "AI_AUDITED"
        req.audit_result_json = {"overall_summary": "x", "pc_review": [], "cc_review": []}
        req.ai_ran_at = timezone.now()
        req.save()
        self.client.force_login(self.superuser)
        delay_mock = MagicMock(return_value=MagicMock(id="celery-rerun-1"))
        with patch("apps.course_audit.services.load_upload_corpora", side_effect=_fake_course_audit_upload_corpora):
            with patch("apps.course_audit.views.run_course_audit_ai_job.delay", delay_mock):
                r = self.client.post(reverse("course_audit_detail", args=[req.id]), {"action": "run_ai"})
        self.assertEqual(r.status_code, 302)
        delay_mock.assert_called_once()
        self.assertTrue(CourseAuditAIJob.objects.filter(request=req).exists())

    @override_settings(OPENAI_API_KEY="sk-test")
    def test_worker_success_updates_job_and_request(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)

        minimal = {
            "overall_summary": "OK",
            "pc_review": [
                {
                    "criterion": "coverage_vs_outcomes",
                    "rating": "meet",
                    "remarks": "r",
                    "evidence": "e",
                },
            ],
            "cc_review": [
                {
                    "criterion": "template_utilized",
                    "yes_no": "yes",
                    "remarks": "r",
                    "evidence": "e",
                },
            ],
        }
        pipe_bundle = {
            "schema_version": "course_audit_direct_review_bundle_v1",
            "model_used": "gpt-test-model",
            "source_packet_summary": {"direct_material_chars_sent": 1200},
            "final_review": {"schema_version": "course_audit_direct_review_v1"},
        }

        def fake_pipeline(ca_req, _user, *, correlation_id="", call_json=None):
            from apps.course_audit.result_normalization import normalize_course_audit_result

            ca_req.audit_result_json = normalize_course_audit_result(minimal)
            ca_req.ai_model = "gpt-test-model"
            ca_req.ai_provider = "openai"
            ca_req.ai_ran_at = timezone.now()
            ca_req.ai_error = ""
            ca_req.status = "AI_AUDITED"
            ca_req.save(update_fields=[
                "audit_result_json",
                "ai_model",
                "ai_provider",
                "ai_ran_at",
                "ai_error",
                "status",
            ])
            return pipe_bundle

        job = create_course_audit_ai_job(req, self.pc)
        with patch(
            "apps.course_audit.tasks.execute_course_audit_ai_pipeline",
            side_effect=fake_pipeline,
        ):
            run_course_audit_ai_job(job.id)

        job.refresh_from_db()
        req.refresh_from_db()
        self.assertEqual(job.status, CourseAuditAIJob.Status.COMPLETED)
        self.assertTrue(job.result_json.get("overall_summary"))
        self.assertEqual(job.pipeline_outputs_json.get("model_used"), "gpt-test-model")
        self.assertEqual(req.status, "AI_AUDITED")
        self.assertEqual(req.ai_provider, "openai")
        self.assertTrue(req.audit_result_json)
        self.assertEqual(req.ai_error, "")

    @override_settings(OPENAI_API_KEY="sk-test")
    def test_worker_failure_does_not_overwrite_audit_result(self):
        req = self._sent_to_pc_request()
        self._attach_theory_current(req)
        req.audit_result_json = {"overall_summary": "PRIOR", "pc_review": [], "cc_review": []}
        req.save()
        job = create_course_audit_ai_job(req, self.pc)

        with patch(
            "apps.course_audit.tasks.execute_course_audit_ai_pipeline",
            side_effect=RuntimeError("synthetic AI failure"),
        ):
            run_course_audit_ai_job(job.id)

        job.refresh_from_db()
        req.refresh_from_db()
        self.assertEqual(job.status, CourseAuditAIJob.Status.FAILED)
        self.assertEqual(req.audit_result_json.get("overall_summary"), "PRIOR")
        self.assertEqual(req.status, "SENT_TO_PC")
        self.assertTrue(req.ai_error)

    def test_course_audit_ai_job_status_dict_reference_id_when_failed(self):
        req = self._sent_to_pc_request()
        job = create_course_audit_ai_job(req, self.pc)
        job.status = CourseAuditAIJob.Status.FAILED
        job.correlation_id = "abc-123"
        job.save(update_fields=["status", "correlation_id", "updated_at"])
        d = course_audit_ai_job_status_dict(job)
        self.assertTrue(d["reference_id"])

    def test_active_course_audit_ai_job_finds_running(self):
        req = self._sent_to_pc_request()
        j = create_course_audit_ai_job(req, self.pc)
        j.status = CourseAuditAIJob.Status.RUNNING
        j.save(update_fields=["status", "updated_at"])
        self.assertIsNotNone(active_course_audit_ai_job(req))
