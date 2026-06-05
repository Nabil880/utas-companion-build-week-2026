"""Phase AI-2B / AI-5A: CDPAIReviewJob persistence and Celery task foundation."""

from __future__ import annotations

from unittest.mock import patch

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.cdp_builder.ai_jobs import (
    build_cdp_ai_input_fingerprint,
    create_cdp_ai_review_job,
    is_cdp_ai_job_stale,
)
from apps.cdp_builder.ai_review_v3_schema import render_approver_review_v3_to_text, render_creator_review_v3_to_text
from apps.cdp_builder.models import CDPAIApprovalReview, CDPAIReviewJob, CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from apps.platform_ai.errors import AIErrorCode, PlatformAIError
from tests.cdp_ai_v3_fixtures import (
    approver_review_v3_ok,
    creator_review_v3_ok,
    openai_json_side_effect_for_approval,
    openai_json_side_effect_for_owner,
)

User = get_user_model()


class CDPAIReviewJobFoundationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="job_user", email="j@e.com", password="pw-j")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="JOB101",
            course_title="Job Course",
            semester="Spring",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )

    def test_create_owner_job(self):
        payload = {"course_code": "JOB101", "weekly_theory": []}
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json=payload,
        )
        self.assertEqual(job.purpose, CDPAIReviewJob.Purpose.OWNER_REVIEW)
        self.assertEqual(job.status, CDPAIReviewJob.Status.QUEUED)
        self.assertEqual(job.cdp_document_id, self.doc.id)

    def test_create_approval_job(self):
        payload = {"course_code": "JOB101"}
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            input_payload_json=payload,
        )
        self.assertEqual(job.purpose, CDPAIReviewJob.Purpose.APPROVAL_REVIEW)

    def test_input_fingerprint_stable(self):
        p1 = {"a": 1, "b": [2, 3]}
        p2 = {"b": [2, 3], "a": 1}
        self.assertEqual(build_cdp_ai_input_fingerprint(p1), build_cdp_ai_input_fingerprint(p2))
        self.assertNotEqual(
            build_cdp_ai_input_fingerprint(p1),
            build_cdp_ai_input_fingerprint({**p1, "c": 4}),
        )

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-test-model")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_run_owner_success(self, mock_text, mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "JOB101"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        self.assertEqual(mock_json.call_count, 5)
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.COMPLETED)
        self.assertEqual(job.model_used, "gpt-cdp-v3")
        self.assertEqual(job.output_json.get("schema_version"), "cdp_ai_review_v3_bundle")
        synth = job.output_json["stages"]["synthesis"]
        self.assertEqual(job.full_review_text, render_creator_review_v3_to_text(synth))
        self.assertFalse(CDPAIApprovalReview.objects.filter(cdp_document=self.doc).exists())

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-approval")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_approval())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_run_approval_success_creates_log(self, mock_text, mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            input_payload_json={"course_code": "JOB101"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        self.assertEqual(mock_json.call_count, 5)
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.COMPLETED)
        synth = approver_review_v3_ok()
        self.assertEqual(job.quick_verdict, synth["quick_summary"])
        self.assertEqual(job.output_json.get("schema_version"), "cdp_ai_review_v3_bundle")
        self.assertEqual(job.full_review_text, render_approver_review_v3_to_text(synth))
        self.assertEqual(job.model_used, "gpt-cdp-v3")
        rev = CDPAIApprovalReview.objects.get(cdp_document=self.doc)
        self.assertEqual(rev.run_by_id, self.user.id)
        self.assertEqual(rev.full_review, job.full_review_text)
        self.assertEqual(rev.quick_verdict, synth["quick_summary"])

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4o-mini")
    @patch(
        "apps.platform_ai.client.call_openai_chat_json",
        side_effect=PlatformAIError(
            code=AIErrorCode.AI_RATE_LIMITED,
            user_message="Safe staff message.",
            admin_message="OpenAI HTTP 429: {\"error\":\"rate\"}",
            correlation_id="corr-xyz",
            model="gpt-4o-mini",
        ),
    )
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_run_platform_ai_error(self, mock_text, _mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "JOB101"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.FAILED)
        self.assertEqual(job.error_code, AIErrorCode.AI_RATE_LIMITED.value)
        self.assertEqual(job.user_message, "Safe staff message.")
        self.assertEqual(job.correlation_id, "corr-xyz")
        diag = job.admin_diagnostic_json
        blob = str(diag)
        self.assertNotIn("sk-", blob)
        self.assertNotIn("Bearer", blob)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4o-mini")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=RuntimeError("boom-secret-token-abc"))
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_run_generic_exception(self, mock_text, _mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "JOB101"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.FAILED)
        self.assertEqual(job.error_code, AIErrorCode.AI_UNKNOWN.value)
        self.assertIn("Something went wrong", job.user_message)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-approval")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_approval())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_idempotent_no_duplicate_approval_review(self, mock_text, mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            input_payload_json={"course_code": "JOB101"},
        )
        run_cdp_ai_review_job(job.id)
        self.assertEqual(CDPAIApprovalReview.objects.filter(cdp_document=self.doc).count(), 1)
        run_cdp_ai_review_job(job.id)
        self.assertEqual(CDPAIApprovalReview.objects.filter(cdp_document=self.doc).count(), 1)

    @override_settings(OPENAI_API_KEY="")
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_run_owner_missing_openai_marks_failed_not_configured(self, mock_text):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "JOB101"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.FAILED)
        self.assertEqual(job.error_code, AIErrorCode.AI_NOT_CONFIGURED.value)

    def test_is_cdp_ai_job_stale_queued_old(self):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={},
        )
        old = timezone.now() - timedelta(minutes=15)
        CDPAIReviewJob.objects.filter(pk=job.pk).update(created_at=old)
        job.refresh_from_db()
        self.assertTrue(is_cdp_ai_job_stale(job, minutes=10))
