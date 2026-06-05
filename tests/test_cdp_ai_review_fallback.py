from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cdp_builder.models import CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from tests.cdp_ai_v3_fixtures import openai_json_side_effect_for_owner

User = get_user_model()


class CDPAIReviewPlatformAITests(TestCase):
    """CDP owner AI review queues Celery jobs; OpenAI runs in the worker (Phase AI-2C / AI-5A)."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="cdp_ai_fallback",
            email="cdp_ai_fallback@example.com",
            password="pass-cdp-ai",
        )
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="AIFB1001",
            course_title="AI Fallback Course",
            semester="Spring",
            academic_year="2025-26",
            status="DRAFT",
            data={},
        )
        self.client.login(username="cdp_ai_fallback", password="pass-cdp-ai")

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4o-mini")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_editor_ai_review_returns_202_and_worker_uses_platform_ai(self, mock_delay, mock_text, mock_openai):
        mock_delay.return_value = MagicMock(id="task-1")
        response = self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {
                "course_code": self.doc.course_code,
                "course_title": self.doc.course_title,
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 202)
        payload = response.json()
        self.assertIn("job_id", payload)
        self.assertEqual(payload["status"], "QUEUED")
        mock_delay.assert_called_once()
        mock_text.assert_not_called()

        jid = payload["job_id"]
        run_cdp_ai_review_job(jid)
        self.assertEqual(mock_openai.call_count, 5)
        kwargs = mock_openai.call_args_list[0].kwargs
        self.assertEqual(kwargs.get("purpose"), "cdp_builder_owner_ai_review_theory_rows")

    @override_settings(OPENAI_API_KEY="")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_owner_start_does_not_require_openai_key_on_http_post(self, mock_delay):
        mock_delay.return_value = MagicMock(id="task-2")
        response = self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {
                "course_code": self.doc.course_code,
                "course_title": self.doc.course_title,
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 202)
        mock_delay.assert_called_once()
