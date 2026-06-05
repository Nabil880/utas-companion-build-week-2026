"""CDP AI Review v3 multi-stage pipeline (mocked OpenAI)."""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.cdp_builder.ai_jobs import create_cdp_ai_review_job
from apps.cdp_builder.ai_review_v3_schema import render_creator_review_v3_to_text
from apps.cdp_builder.models import CDPAIApprovalReview, CDPAIReviewJob, CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from tests.cdp_ai_v3_fixtures import (
    creator_review_v3_ok,
    openai_json_side_effect_for_approval,
    openai_json_side_effect_for_owner,
)

User = get_user_model()


class CDPAIReviewV3PipelineTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="v3pipe", email="v3@e.com", password="pw-v3")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="V3PIPE",
            course_title="V3 Pipeline",
            semester="Spring",
            academic_year="2025-26",
            status="DRAFT",
            data={
                "course_objectives": [],
                "clos": [],
                "weekly_theory": [
                    {
                        "week_no": "1",
                        "topic": "Intro",
                        "contact_hours": "2",
                        "clos_covered": "CLO1",
                        "gas_covered": "GA1",
                        "methods": "Lecture",
                        "assessment_methods": "Quiz",
                    }
                ],
                "weekly_practical": [],
            },
        )

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4.1", CDP_AI_REVIEW_TIMEOUT=120)
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_owner_job_five_json_calls_and_v3_bundle(self, mock_text, mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json=self.doc.data | {"course_code": "V3PIPE", "course_title": "V3 Pipeline"},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        self.assertEqual(mock_json.call_count, 5)
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.COMPLETED)
        self.assertEqual(job.output_json.get("schema_version"), "cdp_ai_review_v3_bundle")
        stages = job.output_json.get("stages") or {}
        self.assertIn("theory_evidence", stages)
        self.assertIn("practical_evidence", stages)
        self.assertIn("assessment_alignment", stages)
        self.assertIn("resource_suitability", stages)
        self.assertIn("synthesis", stages)
        self.assertEqual(stages["synthesis"]["schema_version"], "cdp_ai_creator_review_v3")
        self.assertIn("Priority Weekly Rows", job.full_review_text)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4.1")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_approval())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_approval_job_five_calls_and_approval_log(self, mock_text, mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            input_payload_json={"course_code": "V3PIPE", "weekly_theory": self.doc.data["weekly_theory"]},
        )
        run_cdp_ai_review_job(job.id)
        mock_text.assert_not_called()
        self.assertEqual(mock_json.call_count, 5)
        job.refresh_from_db()
        self.assertEqual(job.status, CDPAIReviewJob.Status.COMPLETED)
        self.assertEqual(job.output_json.get("schema_version"), "cdp_ai_review_v3_bundle")
        rev = CDPAIApprovalReview.objects.get(cdp_document=self.doc)
        synth = job.output_json["stages"]["synthesis"]
        self.assertEqual(rev.quick_verdict, synth["quick_summary"])
        self.assertEqual(rev.full_review, job.full_review_text)
        self.assertIn("Approval Recommendation", job.full_review_text)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4.1")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    def test_json_calls_follow_stage_order(self, mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "V3PIPE", "weekly_theory": self.doc.data["weekly_theory"]},
        )
        run_cdp_ai_review_job(job.id)
        stages = []
        for call in mock_json.call_args_list:
            import json

            user = json.loads(call[0][0][1]["content"])
            stages.append(user.get("review_stage"))
        self.assertEqual(
            stages,
            [
                "theory_row_evidence",
                "practical_row_evidence",
                "assessment_alignment",
                "resource_suitability",
                "creator_synthesis",
            ],
        )

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    def test_full_review_text_matches_renderer(self, _mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "V3PIPE"},
        )
        run_cdp_ai_review_job(job.id)
        job.refresh_from_db()
        synth = job.output_json["stages"]["synthesis"]
        self.assertEqual(job.full_review_text, render_creator_review_v3_to_text(synth))
