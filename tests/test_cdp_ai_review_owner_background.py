"""Phase AI-2C: CDP owner AI review runs as background Celery jobs."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.cdp_builder import ai_jobs
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from apps.platform_ai.errors import AIErrorCode, PlatformAIError
from tests.cdp_ai_v3_fixtures import openai_json_side_effect_for_owner

User = get_user_model()


class CDPOwnerAIBackgroundTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="own_ai", email="o@e.com", password="pw-o")
        self.other = User.objects.create_user(username="own_other", email="x@e.com", password="pw-x")
        self.superu = User.objects.create_superuser(username="own_su", email="su@e.com", password="pw-su")
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="OWN100",
            course_title="Owner AI Course",
            semester="Spring",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )
        self.doc2 = CDPDocument.objects.create(
            owner=self.owner,
            course_code="OWN200",
            course_title="Second",
            semester="Spring",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )

    def _post_start(self, user=None):
        u = user or self.owner
        pwd = "pw-o"
        if u == self.other:
            pwd = "pw-x"
        elif u == self.superu:
            pwd = "pw-su"
        self.client.login(username=u.username, password=pwd)
        return self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {"course_code": self.doc.course_code, "course_title": self.doc.course_title},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_owner_start_returns_202_enqueues_and_no_sync_openai(self, mock_delay):
        mock_delay.return_value = MagicMock(id="celery-task-1")
        r = self._post_start()
        self.assertEqual(r.status_code, 202)
        body = r.json()
        self.assertIn("job_id", body)
        self.assertEqual(body["status"], CDPAIReviewJob.Status.QUEUED)
        self.assertIn("/ai-review/status/", body["status_url"])
        mock_delay.assert_called_once()

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_duplicate_active_job_returns_202_same_job_no_second_enqueue(self, mock_delay):
        mock_delay.return_value = MagicMock(id="t1")
        r1 = self._post_start()
        self.assertEqual(r1.status_code, 202)
        jid = r1.json()["job_id"]
        mock_delay.reset_mock()
        r2 = self._post_start()
        self.assertEqual(r2.status_code, 202)
        self.assertEqual(r2.json()["job_id"], jid)
        self.assertIn("already queued or running", r2.json()["message"].lower())
        mock_delay.assert_not_called()

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_stale_queued_job_cancelled_so_new_run_can_enqueue(self, mock_delay):
        mock_delay.return_value = MagicMock(id="t-new")
        old = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "OWN100"},
        )
        CDPAIReviewJob.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(minutes=20))
        r = self._post_start()
        self.assertEqual(r.status_code, 202)
        old.refresh_from_db()
        self.assertEqual(old.status, CDPAIReviewJob.Status.CANCELLED)
        self.assertNotEqual(r.json()["job_id"], old.id)
        mock_delay.assert_called_once()

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_completed_job_does_not_block_new_run(self, mock_delay):
        mock_delay.return_value = MagicMock(id="t1")
        r1 = self._post_start()
        job = CDPAIReviewJob.objects.get(pk=r1.json()["job_id"])
        job.status = CDPAIReviewJob.Status.COMPLETED
        job.full_review_text = "done"
        job.model_used = "m"
        job.save()
        mock_delay.reset_mock()
        mock_delay.return_value = MagicMock(id="t2")
        r2 = self._post_start()
        self.assertEqual(r2.status_code, 202)
        self.assertNotEqual(r2.json()["job_id"], job.id)
        mock_delay.assert_called_once()

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", side_effect=RuntimeError("broker down"))
    def test_enqueue_failure_marks_job_failed_and_503(self, _mock_delay):
        r = self._post_start()
        self.assertEqual(r.status_code, 503)
        self.assertIn("error", r.json())
        job = CDPAIReviewJob.objects.filter(cdp_document=self.doc).order_by("-id").first()
        self.assertEqual(job.status, CDPAIReviewJob.Status.FAILED)

    def test_stranger_cannot_start(self):
        self.client.login(username="own_other", password="pw-x")
        r = self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {"course_code": self.doc.course_code, "course_title": self.doc.course_title},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(r.status_code, 404)

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    def test_status_queued(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "OWN100"},
        )
        self.client.login(username="own_ai", password="pw-o")
        url = reverse("cdp_ai_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id})
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["status"], "QUEUED")
        self.assertEqual(data["status_label"], "Queued")
        self.assertFalse(data["is_terminal"])
        self.assertFalse(data["is_stale"])
        self.assertIn("queued and waiting for the background worker", data["user_message"].lower())
        self.assertEqual(data["review"], "")
        self.assertEqual(data.get("output_schema_version"), "")
        self.assertFalse(data.get("has_structured_output"))
        self.assertNotIn("admin_diagnostic_json", data)

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    def test_status_running_user_message(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.RUNNING,
            input_payload_json={"course_code": "OWN100"},
        )
        self.client.login(username="own_ai", password="pw-o")
        r = self.client.get(reverse("cdp_ai_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id}))
        data = r.json()
        self.assertEqual(data["status"], "RUNNING")
        self.assertFalse(data["is_terminal"])
        self.assertIn("being processed", data["user_message"].lower())

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    def test_status_queued_stale_when_old(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "OWN100"},
        )
        old = timezone.now() - timedelta(minutes=15)
        CDPAIReviewJob.objects.filter(pk=job.pk).update(created_at=old)
        self.client.login(username="own_ai", password="pw-o")
        r = self.client.get(reverse("cdp_ai_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id}))
        self.assertTrue(r.json()["is_stale"])

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    def test_edit_page_includes_long_wait_and_stale_copy(self):
        self.client.login(username="own_ai", password="pw-o")
        r = self.client.get(reverse("cdp_edit", args=[self.doc.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "AI review is taking longer than expected")
        self.assertContains(r, "Celery worker and Redis")

    def test_owner_ai_progress_constants_match_spec(self):
        self.assertIn("queued and waiting for the background worker", ai_jobs.CDP_OWNER_AI_QUEUED_USER_MESSAGE.lower())
        self.assertIn("being processed", ai_jobs.CDP_OWNER_AI_RUNNING_USER_MESSAGE.lower())

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-x")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_status_completed_has_review(self, mock_text, _mock_json):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "OWN100"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        job.refresh_from_db()
        self.client.login(username="own_ai", password="pw-o")
        url = reverse("cdp_ai_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id})
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["status"], "COMPLETED")
        self.assertTrue(data["is_terminal"])
        self.assertIn("Quick Summary", data["review"])
        self.assertEqual(data["model_used"], "gpt-cdp-v3")
        self.assertEqual(data.get("output_schema_version"), "cdp_ai_creator_review_v3")
        self.assertTrue(data.get("has_structured_output"))
        self.assertNotIn("admin_diagnostic", data)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4o-mini")
    @patch(
        "apps.platform_ai.client.call_openai_chat_json",
        side_effect=PlatformAIError(
            code=AIErrorCode.AI_RATE_LIMITED,
            user_message="Safe rate message.",
            admin_message="OpenAI HTTP 429",
            correlation_id="cid-99",
            model="gpt-4o-mini",
        ),
    )
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_status_failed_safe_fields(self, mock_text, _mock_ai):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "OWN100"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        self.client.login(username="own_ai", password="pw-o")
        r = self.client.get(reverse("cdp_ai_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id}))
        data = r.json()
        self.assertEqual(data["status"], "FAILED")
        self.assertTrue(data["is_terminal"])
        self.assertEqual(data["user_message"], "Safe rate message.")
        self.assertEqual(data["correlation_id"], "cid-99")
        self.assertNotIn("admin_diagnostic", data)
        self.assertNotIn("admin_diagnostic_json", data)

    def test_stranger_cannot_read_status(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={},
        )
        self.client.login(username="own_other", password="pw-x")
        r = self.client.get(reverse("cdp_ai_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id}))
        self.assertEqual(r.status_code, 404)

    def test_superuser_can_read_status(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={},
        )
        self.client.login(username="own_su", password="pw-su")
        r = self.client.get(reverse("cdp_ai_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id}))
        self.assertEqual(r.status_code, 200)

    def test_wrong_cdp_returns_404(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={},
        )
        self.client.login(username="own_ai", password="pw-o")
        r = self.client.get(reverse("cdp_ai_review_job_status", kwargs={"pk": self.doc2.id, "job_id": job.id}))
        self.assertEqual(r.status_code, 404)

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    def test_edit_page_includes_bootstrap_when_active_job(self):
        CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.RUNNING,
            input_payload_json={"course_code": "OWN100"},
        )
        self.client.login(username="own_ai", password="pw-o")
        r = self.client.get(reverse("cdp_edit", args=[self.doc.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "owner-ai-review-job-bootstrap")
