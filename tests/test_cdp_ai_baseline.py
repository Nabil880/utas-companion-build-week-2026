"""CDP AI Review baseline snapshot (Phase 4)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cdp_builder.ai_baseline import get_cdp_ai_baseline, try_create_baseline_from_owner_job
from apps.cdp_builder.ai_jobs import create_cdp_ai_review_job, mark_cdp_ai_job_completed
from apps.cdp_builder.models import CDPAIReviewBaseline, CDPAIReviewJob, CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from apps.workflows.models import AuditLog
from tests.cdp_ai_v3_fixtures import openai_json_side_effect_for_approval, openai_json_side_effect_for_owner

User = get_user_model()


def _completed_owner_bundle():
    return {
        "schema_version": "cdp_ai_review_v3_bundle",
        "stages": {
            "synthesis": {
                "schema_version": "cdp_ai_creator_review_v3",
                "quick_summary": "Week 2 theory over-claims CLO2 without assessment evidence.",
                "checklist": {},
                "improvement_findings": [],
                "priority_weekly_rows": [],
                "next_steps_for_creator": [],
            }
        },
    }


class CDPAIReviewBaselineCreationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="base_own", email="base@e.com", password="pw-base")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="BASE1",
            course_title="Baseline course",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-test")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_first_successful_owner_review_creates_baseline(self, _mock_text, _mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "BASE1", "weekly_theory": []},
        )
        run_cdp_ai_review_job(job.id)
        job.refresh_from_db()
        baseline = get_cdp_ai_baseline(self.doc)
        self.assertIsNotNone(baseline)
        self.assertEqual(baseline.cdp_document_id, self.doc.id)
        self.assertEqual(baseline.source_job_id, job.id)
        self.assertEqual(baseline.created_by_id, self.user.id)
        self.assertEqual(baseline.baseline_output_json.get("schema_version"), "cdp_ai_review_v3_bundle")
        self.assertTrue(baseline.baseline_full_review_text)
        self.assertTrue(baseline.model_used)

    def test_baseline_not_created_for_failed_job(self):
        from apps.cdp_builder import ai_jobs
        from apps.platform_ai.errors import AIErrorCode, PlatformAIError

        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "BASE1"},
        )
        ai_jobs.mark_cdp_ai_job_failed(
            job,
            PlatformAIError(
                code=AIErrorCode.AI_UNKNOWN,
                user_message="Failed.",
                admin_message="fail",
                correlation_id="",
                model="gpt-test",
            ),
        )
        job.refresh_from_db()
        try_create_baseline_from_owner_job(job)
        self.assertFalse(CDPAIReviewBaseline.objects.filter(cdp_document=self.doc).exists())

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-test")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_approval())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_baseline_not_created_for_approval_review(self, _mock_text, _mock_json):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            input_payload_json={"course_code": "BASE1"},
        )
        run_cdp_ai_review_job(job.id)
        self.assertFalse(CDPAIReviewBaseline.objects.filter(cdp_document=self.doc).exists())

    def test_baseline_creation_writes_audit_log(self):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "BASE1"},
        )
        mark_cdp_ai_job_completed(
            job,
            full_review_text="Review text",
            model_used="gpt-test",
            output_json=_completed_owner_bundle(),
        )
        baseline = try_create_baseline_from_owner_job(job)
        self.assertIsNotNone(baseline)
        log = AuditLog.objects.filter(action="CDP_AI_BASELINE_CREATED", entity_id=str(baseline.pk)).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.actor_id, self.user.id)


class CDPAIReviewBaselineImmutabilityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="base_im", email="im@e.com", password="pw-im")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="BASE2",
            course_title="Immutable baseline",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )

    def _make_completed_owner_job(self, *, bundle=None):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "BASE2"},
        )
        mark_cdp_ai_job_completed(
            job,
            full_review_text="First review",
            model_used="gpt-a",
            output_json=bundle or _completed_owner_bundle(),
        )
        return job

    def test_second_successful_owner_review_does_not_overwrite_baseline(self):
        job1 = self._make_completed_owner_job()
        baseline = try_create_baseline_from_owner_job(job1)
        self.assertIsNotNone(baseline)
        original_created = baseline.created_at
        original_output = baseline.baseline_output_json

        job2 = self._make_completed_owner_job(
            bundle={
                "schema_version": "cdp_ai_review_v3_bundle",
                "stages": {"synthesis": {"schema_version": "cdp_ai_creator_review_v3", "quick_summary": "New"}},
            }
        )
        result = try_create_baseline_from_owner_job(job2)
        self.assertIsNone(result)
        baseline.refresh_from_db()
        self.assertEqual(baseline.created_at, original_created)
        self.assertEqual(baseline.baseline_output_json, original_output)
        self.assertEqual(baseline.source_job_id, job1.id)
        self.assertEqual(CDPAIReviewBaseline.objects.filter(cdp_document=self.doc).count(), 1)

    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="t-rerun"))
    def test_repeat_run_ai_review_uses_follow_up_when_prior_exists(self, mock_delay):
        job = self._make_completed_owner_job()
        try_create_baseline_from_owner_job(job)
        self.client.login(username="base_im", password="pw-im")
        r = self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {"course_code": "BASE2", "course_title": self.doc.course_title},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(r.status_code, 202)
        new_job = CDPAIReviewJob.objects.get(pk=r.json()["job_id"])
        self.assertEqual(new_job.purpose, CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW)
        mock_delay.assert_called_once()


class CDPAIReviewBaselineUiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username="base_ui", email="ui@e.com", password="pw-ui")
        cls.viewer = User.objects.create_user(username="base_view", email="view@e.com", password="pw-view")
        cls.doc = CDPDocument.objects.create(
            owner=cls.owner,
            course_code="BASEUI",
            course_title="UI Review Course",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )
        cls.job = create_cdp_ai_review_job(
            cdp_document=cls.doc,
            requested_by=cls.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "BASEUI"},
        )
        mark_cdp_ai_job_completed(
            cls.job,
            full_review_text="Initial review text",
            model_used="gpt-ui",
            output_json=_completed_owner_bundle(),
        )
        try_create_baseline_from_owner_job(cls.job)

    def test_owner_edit_shows_simple_ai_review_panel(self):
        self.client.login(username="base_ui", password="pw-ui")
        r = self.client.get(reverse("cdp_edit", args=[self.doc.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Run AI review")
        self.assertContains(r, "10) AI Review")
        self.assertNotContains(r, "Initial AI Review")
        self.assertNotContains(r, "Follow-up review")
        self.assertNotContains(r, "first saved AI review")

    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_non_owner_cannot_run_owner_ai_review(self, mock_delay):
        other_doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="BASEOTH",
            course_title="Other owner doc",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )
        self.client.login(username="base_view", password="pw-view")
        r = self.client.post(
            reverse("cdp_ai_review", args=[other_doc.id]),
            {"course_code": "BASEOTH"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(r.status_code, 404)
        mock_delay.assert_not_called()

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="t1"))
    def test_owner_without_baseline_can_still_start_review(self, mock_delay):
        doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="NOBASE",
            course_title="No baseline yet",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )
        self.client.login(username="base_ui", password="pw-ui")
        r = self.client.post(
            reverse("cdp_ai_review", args=[doc.id]),
            {"course_code": "NOBASE", "course_title": doc.course_title},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(r.status_code, 202)
        mock_delay.assert_called_once()
