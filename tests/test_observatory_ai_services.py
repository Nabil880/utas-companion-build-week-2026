"""Phase 2D.2: Observatory OpenAI client, prompts, validation, and analysis orchestration."""

from __future__ import annotations

import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.catalog.leadership_course_scope import resolve_leadership_course_scope
from apps.observatory.services.ai_client import (
    OPENAI_CHAT_COMPLETIONS_URL,
    ObservatoryAIConfigError,
    ObservatoryAIError,
    call_observatory_ai_json,
    parse_observatory_ai_json_text,
)
from apps.observatory.services.ai_prompts import (
    build_pillar_ai_input,
    build_pillar_prompt,
    build_synthesis_ai_input,
    build_synthesis_prompt,
)
from apps.observatory.services.analysis_ai import (
    run_pillar_ai_analysis,
    run_synthesis_ai_analysis,
    validate_pillar_ai_output,
    validate_synthesis_ai_output,
)
from apps.observatory.services.persistence import create_observatory_analysis_run
from apps.observatory.models import ObservatoryPillarAnalysis

User = get_user_model()

_MIN_SNAPSHOT: dict = {
    "snapshot_version": "1.0.1",
    "scope_type": "GLOBAL",
    "scope_label": "Global — all active courses",
    "generated_at": "2026-01-01T00:00:00+00:00",
    "overall_score": 0.5,
    "overall_evidence_coverage": 0.4,
    "overall_confidence": "medium",
    "pillars": [
        {
            "key": "teaching_learning",
            "label": "Teaching & Learning Quality",
            "score": 0.5,
            "evidence_coverage": 0.3,
            "confidence": "medium",
            "status": "partial",
            "metrics": [{"key": "m1", "label": "M1", "score": 0.5, "denominator": 10}],
            "limitations": ["thin sample"],
        }
    ],
    "warnings": ["w1"],
    "missing_data": ["md1"],
}

_PILLAR_AI_OUT = {
    "executive_summary": "Summary.",
    "strengths": ["S1"],
    "weak_areas": ["W1"],
    "bottlenecks": ["B1"],
    "evidence_gaps": ["E1"],
    "recommended_actions": ["R1"],
    "risk_level": "moderate",
    "confidence_level": "moderate",
    "source_metrics_used": ["m1"],
    "limitations": ["L1"],
}

_SYNTH_AI_OUT = {
    "overall_interpretation": "Overall.",
    "strongest_pillar": "teaching_learning",
    "weakest_pillar": "teaching_learning",
    "biggest_bottleneck": "B",
    "leadership_priorities": ["P1"],
    "short_term_actions": ["A1"],
    "medium_term_actions": ["A2"],
    "evidence_gaps": ["G1"],
    "risk_level": "moderate",
    "confidence_level": "moderate",
    "coverage_warning": None,
}


def _openai_resp(content_obj: dict) -> mock.Mock:
    r = mock.Mock()
    r.ok = True
    r.status_code = 200
    r.text = ""
    r.json.return_value = {
        "choices": [{"message": {"content": json.dumps(content_obj)}}],
    }
    return r


class ObservatoryAiPromptsTests(TestCase):
    def test_pillar_input_from_snapshot_only(self):
        inp = build_pillar_ai_input(_MIN_SNAPSHOT, "teaching_learning")
        self.assertEqual(inp["pillar_key"], "teaching_learning")
        self.assertEqual(inp["pillar"]["key"], "teaching_learning")
        self.assertIn("pillar_metrics", inp)
        self.assertEqual(inp["snapshot_overall"]["warnings"], ["w1"])

    def test_synthesis_input_uses_saved_pillar_outputs_only(self):
        po = dict(_PILLAR_AI_OUT)
        syn_in = build_synthesis_ai_input(_MIN_SNAPSHOT, {"teaching_learning": po})
        self.assertIn("pillar_summaries", syn_in)
        self.assertIn("teaching_learning", syn_in["pillar_summaries"])

    def test_pillar_prompt_safety_instructions(self):
        msgs = build_pillar_prompt(build_pillar_ai_input(_MIN_SNAPSHOT, "teaching_learning"))
        joined = "\n".join(m["content"] for m in msgs).lower()
        self.assertIn("do not invent", joined)
        self.assertIn("decision-support", joined)
        self.assertIn("json object only", joined)

    def test_synthesis_prompt_evidence_limitations(self):
        msgs = build_synthesis_prompt(
            build_synthesis_ai_input(_MIN_SNAPSHOT, {"teaching_learning": dict(_PILLAR_AI_OUT)})
        )
        joined = "\n".join(m["content"] for m in msgs).lower()
        self.assertIn("evidence limitations", joined)
        self.assertIn("json object only", joined)


class ObservatoryAiClientTests(TestCase):
    def test_parse_valid_json(self):
        d = parse_observatory_ai_json_text('{"a": 1}')
        self.assertEqual(d["a"], 1)

    def test_parse_fenced_json(self):
        d = parse_observatory_ai_json_text('```json\n{"x": 2}\n```')
        self.assertEqual(d["x"], 2)

    def test_parse_invalid_json_raises(self):
        with self.assertRaises(ObservatoryAIError):
            parse_observatory_ai_json_text("not json {")

    def test_missing_keys_pillar_validation(self):
        with self.assertRaises(ObservatoryAIError):
            validate_pillar_ai_output({"executive_summary": "only"})

    def test_missing_keys_synthesis_validation(self):
        with self.assertRaises(ObservatoryAIError):
            validate_synthesis_ai_output({"overall_interpretation": "only"})

    @override_settings(OPENAI_API_KEY="")
    def test_call_raises_config_when_no_key(self):
        with self.assertRaises(ObservatoryAIConfigError) as ctx:
            call_observatory_ai_json(
                messages=[{"role": "user", "content": "{}"}],
                purpose="test",
            )
        self.assertIn("OPENAI_API_KEY", str(ctx.exception))

    @override_settings(OPENAI_API_KEY="sk-test", OBSERVATORY_OPENAI_MODEL="gpt-4o-mini", OBSERVATORY_OPENAI_TIMEOUT=30)
    def test_openai_client_parses_mocked_chat_completion(self):
        with mock.patch("apps.observatory.services.ai_client.requests.post") as post:
            post.return_value = _openai_resp({"hello": "world"})
            d, model_used = call_observatory_ai_json(
                messages=[{"role": "user", "content": "Return JSON with hello."}],
                purpose="unit",
            )
            self.assertEqual(d["hello"], "world")
            self.assertEqual(model_used, "gpt-4o-mini")
            post.assert_called_once()
            args, kwargs = post.call_args
            self.assertEqual(args[0], OPENAI_CHAT_COMPLETIONS_URL)
            body = kwargs["json"]
            self.assertEqual(body["model"], "gpt-4o-mini")
            self.assertEqual(body["response_format"], {"type": "json_object"})
            self.assertEqual(kwargs["timeout"], 30)

    @override_settings(OPENAI_API_KEY="sk-test", OBSERVATORY_OPENAI_MODEL="gpt-4o-mini")
    def test_openai_client_invalid_json_content_raises(self):
        with mock.patch("apps.observatory.services.ai_client.requests.post") as post:
            r = mock.Mock()
            r.ok = True
            r.json.return_value = {"choices": [{"message": {"content": "NOT JSON"}}]}
            post.return_value = r
            with self.assertRaises(ObservatoryAIError):
                call_observatory_ai_json(
                    messages=[{"role": "user", "content": "{}"}],
                    purpose="unit",
                )

    @override_settings(OPENAI_API_KEY="sk-test", OBSERVATORY_OPENAI_MODEL="gpt-4o-mini")
    def test_openai_client_malformed_envelope_raises(self):
        with mock.patch("apps.observatory.services.ai_client.requests.post") as post:
            r = mock.Mock()
            r.ok = True
            r.json.return_value = {"choices": []}
            post.return_value = r
            with self.assertRaises(ObservatoryAIError):
                call_observatory_ai_json(
                    messages=[{"role": "user", "content": "{}"}],
                    purpose="unit",
                )

    @override_settings(OPENAI_API_KEY="sk-test", OBSERVATORY_OPENAI_MODEL="gpt-4o-mini")
    def test_openai_client_missing_message_content_raises(self):
        with mock.patch("apps.observatory.services.ai_client.requests.post") as post:
            r = mock.Mock()
            r.ok = True
            r.json.return_value = {"choices": [{"message": {}}]}
            post.return_value = r
            with self.assertRaises(ObservatoryAIError) as ctx:
                call_observatory_ai_json(
                    messages=[{"role": "user", "content": "{}"}],
                    purpose="unit",
                )
            self.assertIn("content", str(ctx.exception).lower())

    @override_settings(OPENAI_API_KEY="sk-test", OBSERVATORY_OPENAI_MODEL="gpt-4o-mini")
    def test_openai_client_http_error_raises(self):
        with mock.patch("apps.observatory.services.ai_client.requests.post") as post:
            r = mock.Mock()
            r.ok = False
            r.status_code = 401
            r.text = "unauthorized"
            post.return_value = r
            with self.assertRaises(ObservatoryAIError) as ctx:
                call_observatory_ai_json(
                    messages=[{"role": "user", "content": "{}"}],
                    purpose="unit",
                )
            self.assertIn("401", str(ctx.exception))

    @override_settings(OPENAI_API_KEY="sk-test", OBSERVATORY_OPENAI_MODEL="gpt-4o-mini")
    def test_pillar_analysis_validates_required_keys_after_openai_parse(self):
        su = User.objects.create_superuser("ai_pk", "ai_pk@t.invalid", "x")
        run = create_observatory_analysis_run(su, resolve_leadership_course_scope(su))
        with mock.patch("apps.observatory.services.ai_client.requests.post") as post:
            post.return_value = _openai_resp({"executive_summary": "only"})
            with self.assertRaises(ObservatoryAIError):
                run_pillar_ai_analysis(run, "teaching_learning")


@mock.patch("apps.observatory.services.analysis_ai.call_observatory_ai_json")
class ObservatoryAnalysisAiTests(TestCase):
    def test_run_pillar_ai_with_mock(self, mock_call):
        mock_call.return_value = (dict(_PILLAR_AI_OUT), "mock/model")
        su = User.objects.create_superuser("ai_p", "ai_p@t.invalid", "x")
        run = create_observatory_analysis_run(su, resolve_leadership_course_scope(su))
        out, h, model_used, meta = run_pillar_ai_analysis(run, "teaching_learning")
        self.assertEqual(model_used, "mock/model")
        self.assertTrue(h)
        self.assertEqual(meta.get("provider"), "openai")
        self.assertEqual(meta.get("purpose"), "observatory_pillar:teaching_learning")
        self.assertEqual(meta.get("model"), "mock/model")
        self.assertIn("executive_summary", out)
        self.assertEqual(out.get("generated_by"), "mock/model")
        mock_call.assert_called_once()

    def test_run_synthesis_ai_with_mock(self, mock_call):
        mock_call.return_value = (dict(_SYNTH_AI_OUT), "mock/model2")
        su = User.objects.create_superuser("ai_s", "ai_s@t.invalid", "x")
        run = create_observatory_analysis_run(su, resolve_leadership_course_scope(su))
        for pa in run.pillar_analyses.all():
            pa.status = ObservatoryPillarAnalysis.Status.COMPLETED
            pa.output_json = dict(_PILLAR_AI_OUT)
            pa.save(update_fields=["status", "output_json", "updated_at"])
        out, h, model_used, meta = run_synthesis_ai_analysis(run)
        self.assertEqual(model_used, "mock/model2")
        self.assertEqual(meta.get("provider"), "openai")
        self.assertEqual(meta.get("purpose"), "observatory_synthesis")
        self.assertIn("overall_interpretation", out)
        self.assertEqual(out.get("generated_by"), "mock/model2")
        mock_call.assert_called_once()
