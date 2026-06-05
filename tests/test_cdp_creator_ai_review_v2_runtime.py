"""CDP AI Review v3 runtime: OWNER and APPROVAL jobs use multi-stage JSON pipeline (mocked OpenAI)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cdp_builder.ai_jobs import create_cdp_ai_review_job
from apps.cdp_builder.ai_review_v3_schema import render_approver_review_v3_to_text
from apps.cdp_builder.models import CDPAIApprovalReview, CDPAIReviewJob, CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from apps.platform_ai.errors import AIErrorCode, PlatformAIError
from tests.cdp_ai_v3_fixtures import (
    creator_review_v3_ok,
    openai_json_side_effect_for_approval,
    openai_json_side_effect_for_owner,
)

User = get_user_model()


class CDPAIReviewJsonRuntimeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="v2run", email="v2@e.com", password="pw-v2")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="V2RUN1",
            course_title="V2 Course",
            semester="Spring",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4.1")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_owner_uses_json_not_text(self, mock_text, mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "V2RUN1"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        self.assertEqual(mock_json.call_count, 5)
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.COMPLETED)
        self.assertEqual(job.output_json.get("schema_version"), "cdp_ai_review_v3_bundle")
        t = job.full_review_text.lower()
        self.assertNotIn("approval recommendation", t)
        self.assertNotIn("suggested return remarks", t)
        self.assertNotIn("pc-enforceable actions", t)
        self.assertIn("priority weekly rows", t)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4.1")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_approval())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_approval_uses_json_not_text(self, mock_text, mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            input_payload_json={"course_code": "V2RUN1"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        self.assertEqual(mock_json.call_count, 5)
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.COMPLETED)
        self.assertEqual(job.output_json.get("schema_version"), "cdp_ai_review_v3_bundle")
        synth = job.output_json["stages"]["synthesis"]
        txt = render_approver_review_v3_to_text(synth)
        self.assertEqual(job.full_review_text, txt)
        self.assertIn("Approval Recommendation", txt)
        self.assertIn("Risk Level", txt)
        self.assertIn("Suggested Return Remarks", txt)
        self.assertTrue(CDPAIApprovalReview.objects.filter(cdp_document=self.doc).exists())

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4.1")
    @patch("apps.platform_ai.client.call_openai_chat_json", return_value=({"not": "valid"}, "gpt-json"))
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_invalid_schema_fails_job(self, mock_text, _mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "V2RUN1"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.FAILED)
        self.assertEqual(job.error_code, AIErrorCode.AI_SCHEMA_VALIDATION_FAILED.value)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4.1")
    @patch("apps.platform_ai.client.call_openai_chat_json")
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_forbidden_creator_language_fails(self, mock_text, mock_json):
        bad = dict(creator_review_v3_ok())
        bad["final_note"] = "You should return for revision on week 3."
        base_side = openai_json_side_effect_for_owner()

        def _side(messages, **kwargs):
            import json

            user = json.loads(messages[1]["content"])
            if user.get("review_stage") == "creator_synthesis":
                return bad, "gpt-x"
            return base_side(messages, **kwargs)

        mock_json.side_effect = _side
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"x": 1},
        )
        run_cdp_ai_review_job(job.id)
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.FAILED)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4.1")
    @patch(
        "apps.platform_ai.client.call_openai_chat_json",
        side_effect=PlatformAIError(
            code=AIErrorCode.AI_UPSTREAM,
            user_message="safe upstream",
            admin_message="OpenAI HTTP 500",
            correlation_id="cid-up",
            model="gpt-4.-mini",
        ),
    )
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_platform_error_no_text_path(self, mock_text, _mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.FAILED)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4.1")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_status_poll_owner(self, mock_delay, mock_text, _mock_json):
        mock_delay.return_value = MagicMock(id="t1")
        self.client.login(username="v2run", password="pw-v2")
        r = self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {"course_code": self.doc.course_code, "course_title": self.doc.course_title},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(r.status_code, 202)
        jid = r.json()["job_id"]
        run_cdp_ai_review_job(jid)
        st = self.client.get(reverse("cdp_ai_review_job_status", kwargs={"pk": self.doc.id, "job_id": jid}))
        self.assertEqual(st.status_code, 200)
        body = st.json()
        self.assertEqual(body["output_schema_version"], "cdp_ai_creator_review_v3")
        self.assertTrue(body["has_structured_output"])
        self.assertIn("Quick Summary", body["review"])
