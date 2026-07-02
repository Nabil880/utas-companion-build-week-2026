"""Phase 6C: PC approval AI aligned with internal creator AI context."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.catalog.models import Course
from apps.cdp_builder.ai_approval_readiness import (
    APPROVAL_AI_PREP_DEGRADED_MESSAGE,
    APPROVAL_AI_PREP_PENDING_MESSAGE,
    READINESS_DEGRADED,
    READINESS_PENDING,
    READINESS_READY,
    creator_ai_baseline_prep_failed,
    resolve_approval_ai_creator_readiness,
)
from apps.cdp_builder.ai_baseline import try_create_baseline_from_owner_job
from apps.cdp_builder.ai_creator_context import build_approval_creator_context
from apps.cdp_builder.ai_jobs import (
    CREATOR_AI_TRIGGER_SUBMIT_AUTO,
    create_cdp_ai_review_job,
    latest_completed_creator_ai_job_for_document,
    mark_cdp_ai_job_completed,
)
from apps.cdp_builder.ai_review_v3_pipeline import run_cdp_ai_review_v3_pipeline
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPAIReviewBaseline, CDPAIReviewJob, CDPDocument, CDPSignOff
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from apps.workflows.models import Task, WorkflowInstance
from tests.cdp_ai_v3_fixtures import (
    creator_review_v3_ok,
    followup_review_ok,
    openai_json_side_effect_for_approval,
)

User = get_user_model()

_FORBIDDEN_UI_TERMS = (
    "baseline",
    "snapshot",
    "initial ai review",
    "follow-up review",
    "follow up review",
    "compared with baseline",
    "kpi",
    "pillar",
    "measurement dashboard",
    "internal metric",
)


def _owner_bundle(*, synthesis: dict | None = None):
    return {
        "schema_version": "cdp_ai_review_v3_bundle",
        "stages": {"synthesis": synthesis or creator_review_v3_ok()},
    }


def _followup_bundle(*, improvement_percent: int = 75):
    from apps.cdp_builder.ai_review_followup_schema import build_followup_bundle

    return build_followup_bundle(
        followup_review=followup_review_ok(improvement_percent=improvement_percent),
        model_used="gpt-followup",
        baseline_id=1,
    )


def seed_cdp_ai_baseline_for_doc(doc: CDPDocument, owner) -> CDPAIReviewBaseline:
    job = create_cdp_ai_review_job(
        cdp_document=doc,
        requested_by=owner,
        purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
        input_payload_json={"course_code": doc.course_code, "trigger": "manual"},
    )
    mark_cdp_ai_job_completed(
        job,
        full_review_text="First creator review.",
        model_used="gpt-test",
        output_json=_owner_bundle(),
    )
    baseline = try_create_baseline_from_owner_job(job)
    assert baseline is not None
    return baseline


class CDPApprovalCreatorContextHelperTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="ctx_own", email="ctx@e.com", password="pw-ctx")
        self.pc = User.objects.create_user(username="ctx_pc", email="ctxpc@e.com", password="pw-ctxpc")
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="CTX101",
            course_title="Context course",
            semester="Fall",
            academic_year="2025-26",
            status="SUBMITTED",
            data=default_cdp_data(),
        )

    def test_build_context_includes_baseline_and_latest_owner_review(self):
        seed_cdp_ai_baseline_for_doc(self.doc, self.owner)
        latest = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "CTX101", "trigger": "manual"},
        )
        synth = creator_review_v3_ok()
        synth["quick_summary"] = "Updated creator summary after edits."
        mark_cdp_ai_job_completed(
            latest,
            full_review_text="Second owner review.",
            model_used="gpt-test",
            output_json=_owner_bundle(synthesis=synth),
        )
        ctx = build_approval_creator_context(self.doc)
        self.assertIsNotNone(ctx)
        self.assertIn("first_creator_review", ctx)
        self.assertIn("latest_creator_review", ctx)
        self.assertIn("Updated creator summary", ctx["latest_creator_review"]["quick_summary"])

    def test_latest_follow_up_used_when_most_recent(self):
        seed_cdp_ai_baseline_for_doc(self.doc, self.owner)
        owner_job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "CTX101"},
        )
        mark_cdp_ai_job_completed(
            owner_job,
            full_review_text="older",
            model_used="gpt",
            output_json=_owner_bundle(),
        )
        follow_job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW,
            input_payload_json={"course_code": "CTX101"},
        )
        mark_cdp_ai_job_completed(
            follow_job,
            full_review_text="follow",
            model_used="gpt-f",
            output_json=_followup_bundle(improvement_percent=82),
        )
        latest = latest_completed_creator_ai_job_for_document(self.doc)
        self.assertEqual(latest.id, follow_job.id)
        ctx = build_approval_creator_context(self.doc)
        self.assertEqual(ctx["latest_creator_review"]["improvement_percent"], 82)
        self.assertTrue(ctx["latest_creator_review"]["remaining_suggestions"])

    def test_approval_review_jobs_excluded_from_latest_creator_helper(self):
        seed_cdp_ai_baseline_for_doc(self.doc, self.owner)
        wf = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        task = Task.objects.create(
            workflow=wf,
            task_type="CDP_APPROVAL_SIGN",
            title="Approve",
            status="TODO",
            assigned_to=self.pc,
        )
        CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.pc,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            input_payload_json={"course_code": "CTX101"},
            workflow_task_id=task.id,
            completed_at=task.created_at,
        )
        latest = latest_completed_creator_ai_job_for_document(self.doc)
        self.assertEqual(latest.purpose, CDPAIReviewJob.Purpose.OWNER_REVIEW)

    def test_no_context_when_no_baseline_or_creator_jobs(self):
        self.assertIsNone(build_approval_creator_context(self.doc))

    def test_no_lab_filters_practical_from_context(self):
        Course.objects.create(code="NOLABCTX", title="Type 4", course_type=4)
        self.doc.course_code = "NOLABCTX"
        self.doc.save(update_fields=["course_code"])
        synth = creator_review_v3_ok()
        synth["improvement_findings"] = [
            {
                "area": "practical_weekly_plan",
                "issue": "Missing practical rows.",
                "why_it_matters": "Labs expected.",
                "suggested_fix": "Add labs.",
                "severity": "important",
            },
            {
                "area": "assessment_plan",
                "issue": "Quiz mapping weak.",
                "why_it_matters": "CLO1",
                "suggested_fix": "Align quiz.",
                "severity": "important",
            },
        ]
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "NOLABCTX"},
        )
        mark_cdp_ai_job_completed(
            job,
            full_review_text="done",
            model_used="gpt",
            output_json=_owner_bundle(synthesis=synth),
        )
        try_create_baseline_from_owner_job(job)
        ctx = build_approval_creator_context(self.doc)
        self.assertTrue(ctx["course_type_has_no_practical_component"])
        findings = ctx["latest_creator_review"]["improvement_findings"]
        areas = {f["area"] for f in findings}
        self.assertNotIn("practical_weekly_plan", areas)
        self.assertIn("assessment_plan", areas)


class CDPApprovalReadinessTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="rdy_own", email="rdy@e.com", password="pw-rdy")
        self.pc = User.objects.create_user(username="rdy_pc", email="rdypc@e.com", password="pw-rdypc")
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="RDY101",
            course_title="Ready course",
            semester="Fall",
            academic_year="2025-26",
            status="SUBMITTED",
            data=default_cdp_data(),
        )

    def test_ready_when_baseline_exists(self):
        seed_cdp_ai_baseline_for_doc(self.doc, self.owner)
        self.assertEqual(
            resolve_approval_ai_creator_readiness(doc=self.doc, actor=self.pc),
            READINESS_READY,
        )

    def test_pending_when_active_submit_auto_job(self):
        CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "RDY101", "trigger": CREATOR_AI_TRIGGER_SUBMIT_AUTO},
        )
        self.assertEqual(
            resolve_approval_ai_creator_readiness(doc=self.doc, actor=self.pc),
            READINESS_PENDING,
        )

    def test_degraded_when_submit_auto_failed(self):
        CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.FAILED,
            input_payload_json={"course_code": "RDY101", "trigger": CREATOR_AI_TRIGGER_SUBMIT_AUTO},
        )
        self.assertTrue(creator_ai_baseline_prep_failed(self.doc))
        self.assertEqual(
            resolve_approval_ai_creator_readiness(doc=self.doc, actor=self.pc),
            READINESS_DEGRADED,
        )


class CDPApprovalBaselineContextViewTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="ap6_own", email="ap6@e.com", password="pw-ap6")
        self.pc = User.objects.create_user(username="ap6_pc", email="ap6pc@e.com", password="pw-ap6pc")
        self.wf = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="AP6CTX",
            course_title="Approval context",
            semester="Fall",
            academic_year="2025-26",
            status="SUBMITTED",
            data=default_cdp_data(),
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
        CDPSignOff.objects.create(
            cdp_document=self.doc,
            signoff_key="PROGRAM_COORDINATOR_APPROVAL",
            assigned_to=self.pc,
            status="PENDING",
            related_task=self.approval_task,
        )

    def _start_url(self):
        return reverse("cdp_ai_approval_review", args=[self.doc.id]) + f"?workflow_task_id={self.approval_task.id}"

    def test_pending_active_submit_auto_returns_neutral_message_no_approval_job(self):
        CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.RUNNING,
            input_payload_json={"course_code": "AP6CTX", "trigger": CREATOR_AI_TRIGGER_SUBMIT_AUTO},
        )
        self.client.login(username="ap6_pc", password="pw-ap6pc")
        r = self.client.get(self._start_url())
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body.get("creator_prep_pending"))
        self.assertEqual(body["message"], APPROVAL_AI_PREP_PENDING_MESSAGE)
        self.assertFalse(
            CDPAIReviewJob.objects.filter(
                cdp_document=self.doc,
                purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            ).exists()
        )
        html = self.client.get(reverse("task_detail", args=[self.approval_task.id])).content.decode().lower()
        for term in _FORBIDDEN_UI_TERMS:
            self.assertNotIn(term, html)

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="deg-1"))
    def test_degraded_failed_prep_allows_approval_without_creator_context(self, mock_delay):
        CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.FAILED,
            input_payload_json={"course_code": "AP6CTX", "trigger": CREATOR_AI_TRIGGER_SUBMIT_AUTO},
        )
        self.client.login(username="ap6_pc", password="pw-ap6pc")
        r = self.client.get(self._start_url())
        self.assertEqual(r.status_code, 202)
        body = r.json()
        self.assertEqual(body.get("info_message"), APPROVAL_AI_PREP_DEGRADED_MESSAGE)
        job = CDPAIReviewJob.objects.get(pk=body["job_id"])
        self.assertEqual(job.purpose, CDPAIReviewJob.Purpose.APPROVAL_REVIEW)
        self.assertNotIn("creator_context", job.input_payload_json)
        mock_delay.assert_called_once()
        task_html = self.client.get(reverse("task_detail", args=[self.approval_task.id])).content.decode()
        self.assertIn(APPROVAL_AI_PREP_DEGRADED_MESSAGE, task_html)
        for term in _FORBIDDEN_UI_TERMS:
            self.assertNotIn(term, task_html.lower())

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="ctx-1"))
    def test_baseline_ready_includes_creator_context_on_approval_job(self, mock_delay):
        seed_cdp_ai_baseline_for_doc(self.doc, self.owner)
        follow_job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW,
            input_payload_json={"course_code": "AP6CTX"},
        )
        mark_cdp_ai_job_completed(
            follow_job,
            full_review_text="follow",
            model_used="gpt-f",
            output_json=_followup_bundle(),
        )
        self.client.login(username="ap6_pc", password="pw-ap6pc")
        r = self.client.get(self._start_url())
        self.assertEqual(r.status_code, 202)
        job = CDPAIReviewJob.objects.get(pk=r.json()["job_id"])
        self.assertEqual(job.purpose, CDPAIReviewJob.Purpose.APPROVAL_REVIEW)
        ctx = job.input_payload_json.get("creator_context")
        self.assertIsInstance(ctx, dict)
        self.assertIn("first_creator_review", ctx)
        self.assertIn("latest_creator_review", ctx)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-test")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_approval())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_approver_synthesis_receives_creator_context(self, _mock_text, mock_json):
        seed_cdp_ai_baseline_for_doc(self.doc, self.owner)
        payload = default_cdp_data()
        payload["course_code"] = "AP6CTX"
        payload["course_title"] = self.doc.course_title
        payload["practical_lab_applicable"] = True
        payload["creator_context"] = build_approval_creator_context(self.doc)
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.pc,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            input_payload_json=payload,
        )
        run_cdp_ai_review_v3_pipeline(job)
        self.assertGreaterEqual(mock_json.call_count, 5)
        synth_call = mock_json.call_args_list[-1]
        user_content = synth_call[0][0][1]["content"]
        parsed = json.loads(user_content)
        self.assertIn("prior_creator_ai_review", parsed)
        self.assertIn("first_creator_review", parsed["prior_creator_ai_review"])

    def test_pc_sign_reject_available_while_prep_pending(self):
        CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "AP6CTX", "trigger": CREATOR_AI_TRIGGER_SUBMIT_AUTO},
        )
        self.client.login(username="ap6_pc", password="pw-ap6pc")
        r = self.client.get(reverse("task_detail", args=[self.approval_task.id]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("Reject", html)
        self.assertIn("Sign", html)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-test")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_approval())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    def test_no_lab_approval_pipeline_skips_practical_stage(self, _mock_text, mock_json):
        Course.objects.create(code="NOLABAP6", title="No lab", course_type=4)
        self.doc.course_code = "NOLABAP6"
        self.doc.save(update_fields=["course_code"])
        seed_cdp_ai_baseline_for_doc(self.doc, self.owner)
        payload = build_approval_creator_context(self.doc) or {}
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.pc,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            input_payload_json={
                "course_code": "NOLABAP6",
                "course_title": self.doc.course_title,
                "practical_lab_applicable": False,
                "weekly_theory": [],
                "weekly_practical": [],
                "creator_context": payload,
            },
        )
        run_cdp_ai_review_v3_pipeline(job)
        purposes = [c[1].get("purpose", "") for c in mock_json.call_args_list]
        self.assertFalse(any("practical_rows" in p for p in purposes))
