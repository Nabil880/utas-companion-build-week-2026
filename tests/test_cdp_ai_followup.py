"""CDP AI Review follow-up comparison (Phase 5)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cdp_builder.ai_baseline import get_cdp_ai_baseline, try_create_baseline_from_owner_job
from apps.cdp_builder.ai_jobs import create_cdp_ai_review_job, mark_cdp_ai_job_completed
from apps.cdp_builder.ai_review_followup_prompts import build_followup_review_messages
from apps.cdp_builder.ai_review_followup_schema import FOLLOW_UP_BUNDLE_VERSION
from apps.cdp_builder.models import CDPAIReviewBaseline, CDPAIReviewJob, CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from apps.workflows.models import AuditLog
from tests.cdp_ai_v3_fixtures import (
    followup_review_ok,
    openai_json_side_effect_for_followup,
    openai_json_side_effect_for_followup_no_lab,
)

User = get_user_model()


def _first_review_bundle():
    from tests.cdp_ai_v3_fixtures import creator_review_v3_ok

    return {
        "schema_version": "cdp_ai_review_v3_bundle",
        "stages": {"synthesis": creator_review_v3_ok()},
    }


class CDPAIFollowUpRoutingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="fu_own", email="fu@e.com", password="pw-fu")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="FU101",
            course_title="Follow-up course",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="t1"))
    def test_no_prior_review_uses_owner_review_purpose(self, mock_delay):
        self.client.login(username="fu_own", password="pw-fu")
        r = self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {"course_code": "FU101", "course_title": self.doc.course_title},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(r.status_code, 202)
        job = CDPAIReviewJob.objects.get(pk=r.json()["job_id"])
        self.assertEqual(job.purpose, CDPAIReviewJob.Purpose.OWNER_REVIEW)
        mock_delay.assert_called_once()

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="t2"))
    def test_prior_review_uses_follow_up_purpose_not_owner(self, mock_delay):
        job1 = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "FU101"},
        )
        mark_cdp_ai_job_completed(
            job1,
            full_review_text="First",
            model_used="gpt-a",
            output_json=_first_review_bundle(),
        )
        try_create_baseline_from_owner_job(job1)
        self.client.login(username="fu_own", password="pw-fu")
        r = self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {"course_code": "FU101", "course_title": self.doc.course_title},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(r.status_code, 202)
        job2 = CDPAIReviewJob.objects.get(pk=r.json()["job_id"])
        self.assertEqual(job2.purpose, CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW)
        self.assertEqual(job2.input_payload_json.get("trigger"), "manual")
        mock_delay.assert_called_once()


class CDPAIFollowUpStorageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="fu_st", email="st@e.com", password="pw-st")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="FUST",
            course_title="Storage",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )
        job1 = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "FUST"},
        )
        mark_cdp_ai_job_completed(
            job1,
            full_review_text="First",
            model_used="gpt-a",
            output_json=_first_review_bundle(),
        )
        try_create_baseline_from_owner_job(job1)
        self.baseline = get_cdp_ai_baseline(self.doc)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-test")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_followup())
    def test_follow_up_job_stored_with_improvement_percent(self, _mock):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW,
            input_payload_json={"course_code": "FUST", "practical_lab_applicable": False},
        )
        run_cdp_ai_review_job(job.id)
        job.refresh_from_db()
        baseline = get_cdp_ai_baseline(self.doc)
        self.assertEqual(baseline.baseline_output_json, self.baseline.baseline_output_json)
        self.assertEqual(job.output_json.get("schema_version"), FOLLOW_UP_BUNDLE_VERSION)
        self.assertEqual(job.output_json.get("improvement_percent"), 80)
        self.assertEqual(job.output_json.get("baseline_id"), baseline.pk)
        log = AuditLog.objects.filter(action="CDP_AI_REVIEW_RERUN_COMPLETED", entity_id=str(job.pk)).first()
        self.assertIsNotNone(log)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-test")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_followup())
    def test_multiple_follow_up_jobs_allowed(self, _mock):
        for i in range(2):
            job = create_cdp_ai_review_job(
                cdp_document=self.doc,
                requested_by=self.user,
                purpose=CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW,
                input_payload_json={"course_code": "FUST"},
            )
            run_cdp_ai_review_job(job.id)
        self.assertEqual(
            CDPAIReviewJob.objects.filter(
                cdp_document=self.doc,
                purpose=CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW,
                status=CDPAIReviewJob.Status.COMPLETED,
            ).count(),
            2,
        )
        self.assertEqual(CDPAIReviewBaseline.objects.filter(cdp_document=self.doc).count(), 1)


class CDPAIFollowUpPromptTests(TestCase):
    def test_follow_up_messages_include_prior_and_current(self):
        baseline_bundle = _first_review_bundle()
        from apps.cdp_builder.ai_review_v3_payload import parse_cdp_input_payload

        parsed = parse_cdp_input_payload(
            {
                "course_code": "X",
                "weekly_theory": [{"week_no": "1", "topic": "T"}],
                "practical_lab_applicable": False,
            }
        )
        messages = build_followup_review_messages(
            baseline_output_json=baseline_bundle,
            parsed_current=parsed,
        )
        import json

        user = json.loads(messages[1]["content"])
        self.assertFalse(user["practical_lab_applicable"])
        self.assertIn("prior_review", user)
        self.assertIn("current_cdp", user)
        self.assertEqual(user["prior_review"]["quick_summary"], baseline_bundle["stages"]["synthesis"]["quick_summary"])


class CDPAIFollowUpUiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username="fu_ui", email="ui@e.com", password="pw-ui")
        cls.doc = CDPDocument.objects.create(
            owner=cls.owner,
            course_code="FUUI",
            course_title="UI",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )
        job = create_cdp_ai_review_job(
            cdp_document=cls.doc,
            requested_by=cls.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "FUUI"},
        )
        mark_cdp_ai_job_completed(
            job,
            full_review_text="Review",
            model_used="gpt",
            output_json=_first_review_bundle(),
        )
        try_create_baseline_from_owner_job(job)

    def test_edit_page_uses_simple_ai_review_wording(self):
        self.client.login(username="fu_ui", password="pw-ui")
        r = self.client.get(reverse("cdp_edit", args=[self.doc.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Run AI review")
        self.assertContains(r, "check the latest version")
        self.assertNotContains(r, "Initial AI Review")
        self.assertNotContains(r, "Follow-up review")
        self.assertNotContains(r, "first saved AI review")
        self.assertNotContains(r, "compared with baseline")

    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_non_owner_cannot_run_ai_review(self, mock_delay):
        other = User.objects.create_user(username="fu_other", email="o@e.com", password="pw-o")
        self.client.login(username="fu_other", password="pw-o")
        r = self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {"course_code": "FUUI"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(r.status_code, 404)
        mock_delay.assert_not_called()


class CDPAIFollowUpNoLabTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="fu_nolab", email="nl@e.com", password="pw-nl")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="FUNOLAB",
            course_title="No-lab follow-up",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )
        synth = _first_review_bundle()["stages"]["synthesis"]
        synth = {
            **synth,
            "improvement_findings": [
                {
                    "area": "practical_weekly_plan",
                    "severity": "high",
                    "issue": "Practical weekly distribution is missing.",
                    "why_it_matters": "Labs are expected for this course.",
                    "suggested_fix": "Add practical weekly rows.",
                }
            ],
        }
        baseline_bundle = {
            "schema_version": "cdp_ai_review_v3_bundle",
            "stages": {"synthesis": synth},
        }
        job1 = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "FUNOLAB", "trigger": "manual"},
        )
        mark_cdp_ai_job_completed(
            job1,
            full_review_text="First",
            model_used="gpt-a",
            output_json=baseline_bundle,
        )
        try_create_baseline_from_owner_job(job1)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-test")
    @patch(
        "apps.platform_ai.client.call_openai_chat_json",
        side_effect=openai_json_side_effect_for_followup_no_lab(),
    )
    def test_no_lab_follow_up_does_not_penalize_missing_practical_table(self, _mock_json):
        import json

        from apps.cdp_builder.ai_review_followup_prompts import build_followup_review_messages
        from apps.cdp_builder.ai_review_v3_payload import parse_cdp_input_payload

        baseline = get_cdp_ai_baseline(self.doc)
        parsed = parse_cdp_input_payload(
            {
                "course_code": "FUNOLAB",
                "weekly_theory": [{"week_no": "1", "topic": "Intro"}],
                "practical_lab_applicable": False,
            }
        )
        messages = build_followup_review_messages(
            baseline_output_json=baseline.baseline_output_json,
            parsed_current=parsed,
        )
        user = json.loads(messages[1]["content"])
        self.assertFalse(user["practical_lab_applicable"])

        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW,
            input_payload_json={"course_code": "FUNOLAB", "practical_lab_applicable": False},
        )
        run_cdp_ai_review_job(job.id)
        job.refresh_from_db()
        followup = job.output_json.get("followup_review") or {}
        addressed = followup.get("suggestions_addressed") or []
        practical_rows = [r for r in addressed if r.get("area") == "practical_weekly_plan"]
        self.assertEqual(len(practical_rows), 1)
        self.assertEqual(practical_rows[0].get("status"), "no_longer_applicable")
        remaining_areas = [r.get("area") for r in (followup.get("remaining_suggestions") or [])]
        self.assertNotIn("practical_weekly_plan", remaining_areas)
