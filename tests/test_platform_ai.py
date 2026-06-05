"""Tests for ``apps.platform_ai`` OpenAI-first client (mocked HTTP)."""

from __future__ import annotations

import json
from unittest import mock

from django.test import TestCase, override_settings

from apps.platform_ai.client import (
    admin_diagnostic_payload,
    call_openai_chat_json,
    call_openai_chat_text,
    new_correlation_id,
    raise_schema_error,
    safe_user_message_for_code,
)
from apps.platform_ai.errors import AIErrorCode, PlatformAIError


class PlatformAIClientTests(TestCase):
    def test_new_correlation_id_is_uuid_like(self):
        cid = new_correlation_id()
        self.assertEqual(len(cid), 36)
        self.assertEqual(cid.count("-"), 4)

    @override_settings(OPENAI_API_KEY="")
    def test_missing_key_maps_to_not_configured(self):
        with self.assertRaises(PlatformAIError) as ctx:
            call_openai_chat_json(
                [{"role": "user", "content": "Hi"}],
                purpose="test",
                correlation_id="fixed-corr-1",
            )
        e = ctx.exception
        self.assertEqual(e.code, AIErrorCode.AI_NOT_CONFIGURED)
        self.assertEqual(e.correlation_id, "fixed-corr-1")
        self.assertNotIn("sk-", e.user_message.lower())
        self.assertNotIn("sk-", (e.admin_message or "").lower())

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini", PLATFORM_AI_TIMEOUT=30)
    @mock.patch("apps.platform_ai.client.requests.post")
    def test_timeout_maps_to_ai_timeout(self, mock_post):
        import requests

        mock_post.side_effect = requests.Timeout("timed out")
        with self.assertRaises(PlatformAIError) as ctx:
            call_openai_chat_json([{"role": "user", "content": "x"}], purpose="t", correlation_id="cid-timeout")
        self.assertEqual(ctx.exception.code, AIErrorCode.AI_TIMEOUT)
        self.assertEqual(ctx.exception.correlation_id, "cid-timeout")
        self.assertNotIn("sk-test", ctx.exception.user_message)

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @mock.patch("apps.platform_ai.client.requests.post")
    def test_http_429_maps_to_rate_limited(self, mock_post):
        resp = mock.Mock()
        resp.ok = False
        resp.status_code = 429
        resp.text = '{"error":"slow down"}'
        mock_post.return_value = resp
        with self.assertRaises(PlatformAIError) as ctx:
            call_openai_chat_json([{"role": "user", "content": "x"}], purpose="t", correlation_id="cid-429")
        self.assertEqual(ctx.exception.code, AIErrorCode.AI_RATE_LIMITED)
        self.assertIn("429", ctx.exception.admin_message)

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @mock.patch("apps.platform_ai.client.requests.post")
    def test_invalid_json_content_maps_to_invalid_output(self, mock_post):
        resp = mock.Mock()
        resp.ok = True
        resp.status_code = 200
        resp.json.return_value = {
            "choices": [{"message": {"content": "NOT JSON AT ALL"}}],
        }
        mock_post.return_value = resp
        with self.assertRaises(PlatformAIError) as ctx:
            call_openai_chat_json([{"role": "user", "content": "x"}], purpose="t", correlation_id="cid-json")
        self.assertEqual(ctx.exception.code, AIErrorCode.AI_INVALID_OUTPUT)
        self.assertEqual(ctx.exception.correlation_id, "cid-json")

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @mock.patch("apps.platform_ai.client.requests.post")
    def test_valid_json_round_trip(self, mock_post):
        body = {"hello": "world"}
        resp = mock.Mock()
        resp.ok = True
        resp.status_code = 200
        resp.json.return_value = {
            "choices": [{"message": {"content": json.dumps(body)}}],
        }
        mock_post.return_value = resp
        out, model = call_openai_chat_json([{"role": "user", "content": "x"}], purpose="t", correlation_id="cid-ok")
        self.assertEqual(out, body)
        self.assertEqual(model, "gpt-4o-mini")

    def test_raise_schema_error_code(self):
        with self.assertRaises(PlatformAIError) as ctx:
            raise_schema_error(message="missing keys: ['a']", correlation_id="cid-sch", model="gpt-4o-mini")
        self.assertEqual(ctx.exception.code, AIErrorCode.AI_SCHEMA_ERROR)

    def test_admin_diagnostic_payload_shape(self):
        exc = PlatformAIError(
            code=AIErrorCode.AI_UPSTREAM,
            user_message=safe_user_message_for_code(AIErrorCode.AI_UPSTREAM),
            admin_message="OpenAI HTTP 500: body",
            correlation_id="cid-adm",
            model="gpt-4o-mini",
        )
        d = admin_diagnostic_payload(exc, http_status=500, extra={"purpose": "unit"})
        self.assertEqual(d["correlation_id"], "cid-adm")
        self.assertEqual(d["code"], "AI_UPSTREAM")
        self.assertEqual(d["http_status"], 500)
        self.assertEqual(d["model"], "gpt-4o-mini")
        self.assertEqual(d["extra"]["purpose"], "unit")


class PlatformAIChatTextTests(TestCase):
    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini", PLATFORM_AI_TIMEOUT=30)
    @mock.patch("apps.platform_ai.client.requests.post")
    def test_chat_text_success(self, mock_post):
        resp = mock.Mock()
        resp.ok = True
        resp.status_code = 200
        resp.json.return_value = {"choices": [{"message": {"content": "Plain review text"}}]}
        mock_post.return_value = resp
        text, model = call_openai_chat_text([{"role": "user", "content": "x"}], purpose="t", correlation_id="cid-txt")
        self.assertEqual(text, "Plain review text")
        self.assertEqual(model, "gpt-4o-mini")
        self.assertNotIn("response_format", mock_post.call_args.kwargs["json"])

    @override_settings(OPENAI_API_KEY="sk-test", PLATFORM_AI_MODEL="gpt-4o-mini")
    @mock.patch("apps.platform_ai.client.requests.post")
    def test_chat_text_429(self, mock_post):
        resp = mock.Mock()
        resp.ok = False
        resp.status_code = 429
        resp.text = "{}"
        mock_post.return_value = resp
        with self.assertRaises(PlatformAIError) as ctx:
            call_openai_chat_text([{"role": "user", "content": "x"}], purpose="t", correlation_id="cid-t429")
        self.assertEqual(ctx.exception.code, AIErrorCode.AI_RATE_LIMITED)
