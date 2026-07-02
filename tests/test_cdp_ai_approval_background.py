"""Phase AI-2D: CDP approval AI review runs as background Celery jobs."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cdp_builder.models import CDPAIApprovalReview, CDPAIReviewJob, CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from apps.platform_ai.errors import AIErrorCode, PlatformAIError
from apps.workflows.models import Task, WorkflowInstance
from tests.cdp_ai_v3_fixtures import openai_json_side_effect_for_approval
from tests.test_cdp_ai_approval_baseline_context import seed_cdp_ai_baseline_for_doc

User = get_user_model()


class CDPApprovalAIBackgroundTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="ap_own", email="o@e.com", password="pw-o")
        self.pc = User.objects.create_user(username="ap_pc", email="pc@e.com", password="pw-pc")
        self.stranger = User.objects.create_user(username="ap_str", email="s@e.com", password="pw-s")
        self.superu = User.objects.create_superuser(username="ap_su", email="su@e.com", password="pw-su")

        self.wf = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={"cdp_document_id": 0},
            created_by=self.owner,
        )
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="APR100",
            course_title="Approval BG",
            semester="Spring",
            academic_year="2025-26",
            status="SUBMITTED",
            data={"course_objectives": [], "clos": []},
            workflow=self.wf,
        )
        self.wf.context = {"cdp_document_id": self.doc.id}
        self.wf.save(update_fields=["context"])

        self.approval_task = Task.objects.create(
            workflow=self.wf,
            task_type="CDP_APPROVAL_SIGN",
            title="Approve CDP",
            status="TODO",
            assigned_to=self.pc,
            payload={"cdp_document_id": self.doc.id, "signoff_key": "PROGRAM_COORDINATOR_APPROVAL"},
        )
        self.doc2 = CDPDocument.objects.create(
            owner=self.owner,
            course_code="APR200",
            course_title="Other",
            semester="Spring",
            academic_year="2025-26",
            status="SUBMITTED",
            data={},
            workflow=self.wf,
        )

    def _start_url(self, doc=None, task=None):
        d = doc or self.doc
        t = task or self.approval_task
        return reverse("cdp_ai_approval_review", args=[d.id]) + f"?workflow_task_id={t.id}"

    def _seed_baseline(self, doc=None):
        seed_cdp_ai_baseline_for_doc(doc or self.doc, self.owner)

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_pc_start_returns_202_enqueues_no_sync_openai(self, mock_delay):
        self._seed_baseline()
        mock_delay.return_value = MagicMock(id="cel-1")
        self.client.login(username="ap_pc", password="pw-pc")
        r = self.client.get(self._start_url())
        self.assertEqual(r.status_code, 202)
        body = r.json()
        self.assertIn("job_id", body)
        self.assertIn("/ai-approval-review/status/", body["status_url"])
        mock_delay.assert_called_once()
        job = CDPAIReviewJob.objects.get(pk=body["job_id"])
        self.assertEqual(job.workflow_task_id, self.approval_task.id)

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_superuser_can_start(self, mock_delay):
        self._seed_baseline()
        mock_delay.return_value = MagicMock(id="c2")
        self.client.login(username="ap_su", password="pw-su")
        r = self.client.get(self._start_url())
        self.assertEqual(r.status_code, 202)

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_stranger_403_no_delay(self, mock_delay):
        self.client.login(username="ap_str", password="pw-s")
        r = self.client.get(self._start_url())
        self.assertEqual(r.status_code, 403)
        mock_delay.assert_not_called()

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_duplicate_active_no_second_delay(self, mock_delay):
        self._seed_baseline()
        mock_delay.return_value = MagicMock(id="x1")
        self.client.login(username="ap_pc", password="pw-pc")
        r1 = self.client.get(self._start_url())
        jid = r1.json()["job_id"]
        mock_delay.reset_mock()
        r2 = self.client.get(self._start_url())
        self.assertEqual(r2.status_code, 202)
        self.assertEqual(r2.json()["job_id"], jid)
        self.assertIn("already queued or running", r2.json()["message"].lower())
        mock_delay.assert_not_called()

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_completed_does_not_block_new(self, mock_delay):
        self._seed_baseline()
        mock_delay.return_value = MagicMock(id="a1")
        self.client.login(username="ap_pc", password="pw-pc")
        r1 = self.client.get(self._start_url())
        job = CDPAIReviewJob.objects.get(pk=r1.json()["job_id"])
        job.status = CDPAIReviewJob.Status.COMPLETED
        job.full_review_text = "x"
        job.model_used = "m"
        job.save()
        mock_delay.reset_mock()
        mock_delay.return_value = MagicMock(id="a2")
        r2 = self.client.get(self._start_url())
        self.assertEqual(r2.status_code, 202)
        self.assertNotEqual(r2.json()["job_id"], job.id)
        mock_delay.assert_called_once()

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    def test_status_queued(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.pc,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "APR100"},
        )
        self.client.login(username="ap_pc", password="pw-pc")
        url = reverse("cdp_ai_approval_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id})
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["status"], "QUEUED")
        self.assertFalse(data["is_terminal"])
        self.assertIn("approval ai review is queued", data["user_message"].lower())
        self.assertNotIn("admin_diagnostic_json", data)

    def test_approval_task_detail_includes_long_wait_copy(self):
        self.client.login(username="ap_pc", password="pw-pc")
        r = self.client.get(reverse("task_detail", args=[self.approval_task.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Approval AI review is taking longer than expected")
        self.assertContains(r, "Celery worker and Redis")

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-x")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_approval())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_status_completed_and_creates_log_once(self, mock_text, mock_json):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.pc,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "APR100"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        self.assertEqual(mock_json.call_count, 5)
        self.client.login(username="ap_pc", password="pw-pc")
        st = self.client.get(
            reverse("cdp_ai_approval_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id})
        )
        data = st.json()
        self.assertEqual(data["status"], "COMPLETED")
        self.assertTrue(data["is_terminal"])
        self.assertIn("Minor documentation", data["quick_verdict"])
        self.assertEqual(data["model_used"], "gpt-cdp-v3")
        self.assertEqual(CDPAIApprovalReview.objects.filter(cdp_document=self.doc).count(), 1)
        run_cdp_ai_review_job(job.id)
        self.assertEqual(CDPAIApprovalReview.objects.filter(cdp_document=self.doc).count(), 1)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4o-mini")
    @patch(
        "apps.platform_ai.client.call_openai_chat_json",
        side_effect=PlatformAIError(
            code=AIErrorCode.AI_UPSTREAM,
            user_message="Safe upstream.",
            admin_message="OpenAI HTTP 500",
            correlation_id="cid-ap",
            model="gpt-4o-mini",
        ),
    )
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_status_failed_safe(self, mock_text, _mock_ai):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.pc,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "APR100"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        self.client.login(username="ap_pc", password="pw-pc")
        r = self.client.get(reverse("cdp_ai_approval_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id}))
        d = r.json()
        self.assertEqual(d["status"], "FAILED")
        self.assertTrue(d["is_terminal"])
        self.assertEqual(d["user_message"], "Safe upstream.")
        self.assertEqual(d["correlation_id"], "cid-ap")
        self.assertNotIn("admin_diagnostic", d)
        self.assertNotIn("admin_diagnostic_json", d)

    def test_stranger_cannot_read_status(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.pc,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={},
        )
        self.client.login(username="ap_str", password="pw-s")
        r = self.client.get(reverse("cdp_ai_approval_review_job_status", kwargs={"pk": self.doc.id, "job_id": job.id}))
        self.assertEqual(r.status_code, 403)

    def test_wrong_cdp_url_returns_403_for_pc(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.pc,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={},
        )
        self.client.login(username="ap_pc", password="pw-pc")
        r = self.client.get(reverse("cdp_ai_approval_review_job_status", kwargs={"pk": self.doc2.id, "job_id": job.id}))
        self.assertEqual(r.status_code, 403)
