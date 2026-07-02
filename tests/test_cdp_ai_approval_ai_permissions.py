"""Phase AI-0/AI-1/AI-2D: CDP approval AI endpoint authorization and background job wiring."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cdp_builder.models import CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from apps.workflows.models import Task, WorkflowInstance
from tests.cdp_ai_v3_fixtures import openai_json_side_effect_for_approval
from tests.test_cdp_ai_approval_baseline_context import seed_cdp_ai_baseline_for_doc

User = get_user_model()


class CDPApprovalAIAuthorizationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="cdp_owner", email="o@e.com", password="pw-owner")
        self.pc = User.objects.create_user(username="cdp_pc", email="pc@e.com", password="pw-pc")
        self.stranger = User.objects.create_user(username="cdp_stranger", email="s@e.com", password="pw-s")
        self.superu = User.objects.create_superuser(username="cdp_su", email="su@e.com", password="pw-su")

        self.wf = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={"cdp_document_id": 0},
            created_by=self.owner,
        )
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="TEST100",
            course_title="Test Course",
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

    def _ai_url(self):
        return reverse("cdp_ai_approval_review", args=[self.doc.id]) + f"?workflow_task_id={self.approval_task.id}"

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_stranger_gets_403_and_ai_not_called(self, mock_delay):
        self.client.login(username="cdp_stranger", password="pw-s")
        r = self.client.get(self._ai_url())
        self.assertEqual(r.status_code, 403)
        mock_delay.assert_not_called()

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4o-mini")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_approval())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_assigned_pc_gets_202_and_worker_calls_openai(self, mock_delay, mock_text, mock_ai):
        seed_cdp_ai_baseline_for_doc(self.doc, self.owner)
        mock_delay.return_value = MagicMock(id="perm-task-1")
        self.client.login(username="cdp_pc", password="pw-pc")
        r = self.client.get(self._ai_url())
        self.assertEqual(r.status_code, 202)
        mock_delay.assert_called_once()
        jid = r.json()["job_id"]
        run_cdp_ai_review_job(jid)
        mock_text.assert_not_called()
        self.assertEqual(mock_ai.call_count, 5)
        self.assertIn(
            "approval",
            mock_ai.call_args_list[0].kwargs.get("purpose", ""),
        )
        st = self.client.get(
            reverse("cdp_ai_approval_review_job_status", kwargs={"pk": self.doc.id, "job_id": jid})
        )
        self.assertEqual(st.status_code, 200)
        payload_st = st.json()
        self.assertEqual(payload_st["status"], "COMPLETED")
        self.assertIn("Minor documentation", payload_st["quick_verdict"])

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_superuser_gets_202(self, mock_delay):
        seed_cdp_ai_baseline_for_doc(self.doc, self.owner)
        mock_delay.return_value = MagicMock(id="perm-su")
        self.client.login(username="cdp_su", password="pw-su")
        r = self.client.get(self._ai_url())
        self.assertEqual(r.status_code, 202)
        mock_delay.assert_called_once()

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_pc_with_completed_task_gets_403(self, mock_delay):
        Task.objects.filter(workflow=self.wf, task_type="CDP_APPROVAL_SIGN").update(status="DONE")
        self.client.login(username="cdp_pc", password="pw-pc")
        r = self.client.get(self._ai_url())
        self.assertEqual(r.status_code, 403)
        mock_delay.assert_not_called()

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_owner_without_task_gets_403(self, mock_delay):
        self.client.login(username="cdp_owner", password="pw-owner")
        r = self.client.get(self._ai_url())
        self.assertEqual(r.status_code, 403)
        mock_delay.assert_not_called()
