"""Phase 6A: manual creator AI Review run limit per CDP."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cdp_builder.ai_baseline import try_create_baseline_from_owner_job
from apps.cdp_builder.ai_jobs import (
    CREATOR_AI_TRIGGER_MANUAL,
    CREATOR_AI_TRIGGER_SUBMIT_AUTO,
    MANUAL_CREATOR_AI_RUN_LIMIT_MESSAGE,
    count_manual_creator_ai_runs,
    create_cdp_ai_review_job,
    mark_cdp_ai_job_completed,
)
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument
from apps.workflows.models import Task, WorkflowInstance
from tests.cdp_ai_v3_fixtures import creator_review_v3_ok

User = get_user_model()

_LIMIT_MSG = MANUAL_CREATOR_AI_RUN_LIMIT_MESSAGE


def _owner_bundle():
    return {
        "schema_version": "cdp_ai_review_v3_bundle",
        "stages": {"synthesis": creator_review_v3_ok()},
    }


class CDPAICreatorRunLimitHelperTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="lim_own", email="l@e.com", password="pw-l")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="LIM101",
            course_title="Limit course",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={},
        )

    def _manual_job(self, *, status=CDPAIReviewJob.Status.COMPLETED, trigger=CREATOR_AI_TRIGGER_MANUAL, purpose=None):
        payload = {"course_code": "LIM101"}
        if trigger is not None:
            payload["trigger"] = trigger
        return CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=purpose or CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=status,
            input_payload_json=payload,
        )

    def test_submit_auto_jobs_do_not_count(self):
        for _ in range(3):
            self._manual_job(status=CDPAIReviewJob.Status.COMPLETED, trigger=CREATOR_AI_TRIGGER_SUBMIT_AUTO)
        self.assertEqual(count_manual_creator_ai_runs(cdp_document=self.doc), 0)

    def test_failed_and_cancelled_manual_jobs_do_not_count(self):
        self._manual_job(status=CDPAIReviewJob.Status.FAILED)
        self._manual_job(status=CDPAIReviewJob.Status.CANCELLED)
        self._manual_job(status=CDPAIReviewJob.Status.COMPLETED)
        self.assertEqual(count_manual_creator_ai_runs(cdp_document=self.doc), 1)

    def test_legacy_jobs_without_trigger_count_as_manual(self):
        for _ in range(3):
            self._manual_job(status=CDPAIReviewJob.Status.COMPLETED, trigger=None)
        self.assertEqual(count_manual_creator_ai_runs(cdp_document=self.doc), 3)

    def test_approval_review_does_not_count(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={},
            created_by=self.user,
        )
        task = Task.objects.create(
            workflow=wf,
            task_type="CDP_APPROVAL_SIGN",
            title="Approve",
            status="TODO",
            assigned_to=self.user,
        )
        for _ in range(3):
            CDPAIReviewJob.objects.create(
                cdp_document=self.doc,
                requested_by=self.user,
                purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
                status=CDPAIReviewJob.Status.COMPLETED,
                input_payload_json={"course_code": "LIM101"},
                workflow_task_id=task.id,
            )
        self.assertEqual(count_manual_creator_ai_runs(cdp_document=self.doc), 0)


class CDPAICreatorRunLimitViewTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="lim_view", email="v@e.com", password="pw-v")
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="LIMVIEW",
            course_title="Limit view",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={"course_objectives": [], "clos": []},
        )

    def _post_start(self):
        self.client.login(username="lim_view", password="pw-v")
        return self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {"course_code": "LIMVIEW", "course_title": self.doc.course_title},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

    def _complete_owner_job(self, job):
        mark_cdp_ai_job_completed(
            job,
            full_review_text="done",
            model_used="gpt",
            output_json=_owner_bundle(),
        )
        try_create_baseline_from_owner_job(job)

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="t1"))
    def test_first_three_manual_runs_allowed_and_tagged_manual(self, mock_delay):
        for i in range(3):
            mock_delay.return_value = MagicMock(id=f"t{i}")
            r = self._post_start()
            self.assertEqual(r.status_code, 202, msg=r.content)
            job = CDPAIReviewJob.objects.get(pk=r.json()["job_id"])
            self.assertEqual(job.input_payload_json.get("trigger"), CREATOR_AI_TRIGGER_MANUAL)
            job.status = CDPAIReviewJob.Status.COMPLETED
            job.save(update_fields=["status", "updated_at"])
            if i == 0:
                mark_cdp_ai_job_completed(
                    job,
                    full_review_text="done",
                    model_used="gpt",
                    output_json=_owner_bundle(),
                )
                try_create_baseline_from_owner_job(job)
        self.assertEqual(count_manual_creator_ai_runs(cdp_document=self.doc), 3)

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="t-block"))
    def test_fourth_manual_run_blocked_with_staff_message(self, mock_delay):
        for i in range(3):
            job = CDPAIReviewJob.objects.create(
                cdp_document=self.doc,
                requested_by=self.owner,
                purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW if i == 0 else CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW,
                status=CDPAIReviewJob.Status.COMPLETED,
                input_payload_json={"course_code": "LIMVIEW", "trigger": CREATOR_AI_TRIGGER_MANUAL},
            )
            if i == 0:
                self._complete_owner_job(job)
        mock_delay.reset_mock()
        r = self._post_start()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json().get("error"), _LIMIT_MSG)
        mock_delay.assert_not_called()

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="t-active"))
    def test_active_queued_job_reused_before_limit_check(self, mock_delay):
        active = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "LIMVIEW", "trigger": CREATOR_AI_TRIGGER_MANUAL},
        )
        for _ in range(3):
            CDPAIReviewJob.objects.create(
                cdp_document=self.doc,
                requested_by=self.owner,
                purpose=CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW,
                status=CDPAIReviewJob.Status.COMPLETED,
                input_payload_json={"course_code": "LIMVIEW", "trigger": CREATOR_AI_TRIGGER_MANUAL},
            )
        r = self._post_start()
        self.assertEqual(r.status_code, 202)
        self.assertEqual(r.json()["job_id"], active.id)
        mock_delay.assert_not_called()
