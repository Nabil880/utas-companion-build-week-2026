"""Phase AI-1 / AI-2C: CDP owner AI queues Celery; worker uses platform_ai."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cdp_builder.models import CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from apps.platform_ai.errors import AIErrorCode, PlatformAIError

User = get_user_model()


class CDPPlatformAIMigrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="cdp_plat", email="p@e.com", password="pw-p")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="PLAT101",
            course_title="Platform Course",
            semester="Spring",
            academic_year="2025-26",
            status="DRAFT",
            data={},
        )
        self.client.login(username="cdp_plat", password="pw-p")

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_owner_review_enqueues_celery_not_openai_in_http_view(self, mock_delay):
        mock_delay.return_value = MagicMock(id="t-plat")
        r = self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {"course_code": self.doc.course_code, "course_title": self.doc.course_title},
        )
        self.assertEqual(r.status_code, 202)
        mock_delay.assert_called_once()

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-4o-mini")
    @patch("apps.platform_ai.client.call_openai_chat_json")
    @patch("apps.platform_ai.client.call_openai_chat_text")
    @patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay")
    def test_platform_ai_error_on_worker_is_safe_on_status_poll(self, mock_delay, mock_text, mock_json):
        mock_delay.return_value = MagicMock(id="t-plat-2")
        mock_json.side_effect = PlatformAIError(
            code=AIErrorCode.AI_RATE_LIMITED,
            user_message="internal",
            admin_message="OpenAI HTTP 429: {\"error\":\"rate\"}",
            correlation_id="cid-429",
            model="gpt-4o-mini",
        )

        r = self.client.post(
            reverse("cdp_ai_review", args=[self.doc.id]),
            {"course_code": self.doc.course_code, "course_title": self.doc.course_title},
        )
        self.assertEqual(r.status_code, 202)
        jid = r.json()["job_id"]
        run_cdp_ai_review_job(jid)
        mock_text.assert_not_called()
        st = self.client.get(reverse("cdp_ai_review_job_status", kwargs={"pk": self.doc.id, "job_id": jid}))
        self.assertEqual(st.status_code, 200)
        body = st.json()
        self.assertEqual(body["status"], "FAILED")
        self.assertIn("internal", body["user_message"])
        self.assertNotIn("429", body["user_message"])
        self.assertNotIn("sk-test", body["user_message"])
        self.assertNotIn("OpenAI", body["user_message"])
        self.assertNotIn("admin_diagnostic", body)
