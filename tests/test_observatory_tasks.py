"""Phase 2D.2: Observatory Celery tasks — OpenAI-only pipeline (mocked HTTP)."""

from __future__ import annotations

import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.catalog.leadership_course_scope import resolve_leadership_course_scope
from apps.dashboard.audit_display import build_audit_log_display
from apps.observatory.models import (
    ObservatoryAnalysisRun,
    ObservatoryPillarAnalysis,
    ObservatorySynthesis,
)
from apps.observatory.services.persistence import create_observatory_analysis_run
from apps.observatory.tasks import run_observatory_analysis_pipeline, run_observatory_synthesis
from apps.workflows.models import AuditLog, WorkflowInstance

User = get_user_model()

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

PILLAR_OUTPUT_KEYS = {
    "executive_summary",
    "strengths",
    "weak_areas",
    "bottlenecks",
    "evidence_gaps",
    "recommended_actions",
    "risk_level",
    "confidence_level",
    "source_metrics_used",
    "limitations",
    "generated_by",
    "generated_at",
}


def _scan_completed_audit_count(run_id: int) -> int:
    return AuditLog.objects.filter(
        action="OBSERVATORY_SCAN_COMPLETED",
        entity_type="ObservatoryAnalysisRun",
        entity_id=str(run_id),
    ).count()


SYNTHESIS_OUTPUT_KEYS = {
    "overall_interpretation",
    "strongest_pillar",
    "weakest_pillar",
    "biggest_bottleneck",
    "leadership_priorities",
    "short_term_actions",
    "medium_term_actions",
    "evidence_gaps",
    "risk_level",
    "confidence_level",
    "coverage_warning",
    "generated_by",
    "generated_at",
}


def _openai_json_response(content_obj: dict) -> mock.Mock:
    r = mock.Mock()
    r.ok = True
    r.status_code = 200
    r.text = ""
    r.json.return_value = {
        "choices": [{"message": {"content": json.dumps(content_obj)}}],
    }
    return r


def _sequential_openai_post():
    """Five pillar JSON bodies then one synthesis."""
    pillar_calls = {"n": 0}

    def _side_effect(*_a, **_kw):
        pillar_calls["n"] += 1
        if pillar_calls["n"] <= 5:
            return _openai_json_response(dict(_PILLAR_AI_OUT))
        return _openai_json_response(dict(_SYNTH_AI_OUT))

    return _side_effect


@override_settings(
    CELERY_TASK_ALWAYS_EAGER=True,
    CELERY_TASK_EAGER_PROPAGATES=True,
    OPENAI_API_KEY="sk-test-settings-only",
    OBSERVATORY_OPENAI_MODEL="gpt-4o-mini",
    OBSERVATORY_OPENAI_TIMEOUT=60,
)
class ObservatoryPipelineTaskTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser("obs_task_su", "obs_task_su@t.invalid", "x")
        self.scope = resolve_leadership_course_scope(self.su)
        self.run = create_observatory_analysis_run(self.su, self.scope)

    def test_pipeline_completes_with_mocked_openai(self):
        wf_before = WorkflowInstance.objects.count()
        with mock.patch("apps.observatory.services.ai_client.requests.post", side_effect=_sequential_openai_post()):
            run_observatory_analysis_pipeline.apply(args=[self.run.pk])

        self.assertEqual(WorkflowInstance.objects.count(), wf_before)

        self.run.refresh_from_db()
        self.assertEqual(self.run.status, ObservatoryAnalysisRun.Status.COMPLETED)
        self.assertFalse(self.run.pillar_analyses.exclude(status=ObservatoryPillarAnalysis.Status.COMPLETED).exists())
        syn = ObservatorySynthesis.objects.get(run=self.run)
        self.assertEqual(syn.status, ObservatorySynthesis.Status.COMPLETED)
        self.assertEqual(syn.model_used, "gpt-4o-mini")
        self.assertTrue(syn.input_hash)
        self.assertEqual((syn.raw_response_meta or {}).get("provider"), "openai")

        for pa in self.run.pillar_analyses.all():
            self.assertEqual(pa.status, ObservatoryPillarAnalysis.Status.COMPLETED)
            self.assertEqual(pa.model_used, "gpt-4o-mini")
            self.assertTrue(pa.input_hash)
            self.assertEqual((pa.raw_response_meta or {}).get("provider"), "openai")
            body = pa.output_json or {}
            self.assertTrue(PILLAR_OUTPUT_KEYS.issubset(set(body.keys())))
            self.assertEqual(body.get("generated_by"), "gpt-4o-mini")

        sout = syn.output_json or {}
        self.assertTrue(SYNTHESIS_OUTPUT_KEYS.issubset(set(sout.keys())))
        self.assertEqual(sout.get("generated_by"), "gpt-4o-mini")

        self.assertEqual(
            AuditLog.objects.filter(action="OBSERVATORY_PILLAR_ANALYSIS_COMPLETED").count(),
            5,
        )
        self.assertEqual(
            AuditLog.objects.filter(action="OBSERVATORY_SYNTHESIS_COMPLETED").count(),
            1,
        )
        self.assertEqual(_scan_completed_audit_count(self.run.pk), 1)
        self.assertFalse(AuditLog.objects.filter(action="OBSERVATORY_SCAN_FAILED").exists())

        slog = AuditLog.objects.get(action="OBSERVATORY_SYNTHESIS_COMPLETED")
        d = build_audit_log_display(slog)
        self.assertEqual(d["module_label"], "The Observatory")

    def test_legacy_provider_kwarg_is_ignored(self):
        with mock.patch("apps.observatory.services.ai_client.requests.post", side_effect=_sequential_openai_post()):
            run_observatory_analysis_pipeline.apply(
                args=(self.run.pk,),
                kwargs={"provider": "deterministic_stub"},
            )
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, ObservatoryAnalysisRun.Status.COMPLETED)

    def test_pipeline_fails_when_openai_key_missing(self):
        with override_settings(OPENAI_API_KEY=""):
            with mock.patch("apps.observatory.services.ai_client.requests.post") as req_post:
                run_observatory_analysis_pipeline.apply(args=[self.run.pk])
                req_post.assert_not_called()
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, ObservatoryAnalysisRun.Status.FAILED)
        self.assertIn("OPENAI_API_KEY", self.run.pillar_analyses.order_by("pillar_key").first().error_message)
        self.assertTrue(AuditLog.objects.filter(action="OBSERVATORY_SCAN_FAILED").exists())

    def test_pipeline_twice_does_not_duplicate_scan_completed_audit(self):
        with mock.patch("apps.observatory.services.ai_client.requests.post", side_effect=_sequential_openai_post()):
            run_observatory_analysis_pipeline.apply(args=[self.run.pk])
            run_observatory_analysis_pipeline.apply(args=[self.run.pk])

        self.run.refresh_from_db()
        self.assertEqual(self.run.status, ObservatoryAnalysisRun.Status.COMPLETED)
        self.assertEqual(_scan_completed_audit_count(self.run.pk), 1)

    def test_synthesis_after_completed_does_not_duplicate_scan_completed_audit(self):
        with mock.patch("apps.observatory.services.ai_client.requests.post", side_effect=_sequential_openai_post()):
            run_observatory_analysis_pipeline.apply(args=[self.run.pk])
            run_observatory_synthesis.apply(args=[self.run.pk])

        self.run.refresh_from_db()
        self.assertEqual(self.run.status, ObservatoryAnalysisRun.Status.COMPLETED)
        self.assertEqual(_scan_completed_audit_count(self.run.pk), 1)

    def test_completed_run_unchanged_after_repeated_pipeline(self):
        with mock.patch("apps.observatory.services.ai_client.requests.post", side_effect=_sequential_openai_post()):
            run_observatory_analysis_pipeline.apply(args=[self.run.pk])
            first_syn = ObservatorySynthesis.objects.get(run=self.run).output_json
            run_observatory_analysis_pipeline.apply(args=[self.run.pk])
            run_observatory_analysis_pipeline.apply(args=[self.run.pk])

        self.run.refresh_from_db()
        self.assertEqual(self.run.status, ObservatoryAnalysisRun.Status.COMPLETED)
        syn = ObservatorySynthesis.objects.get(run=self.run)
        self.assertEqual(syn.output_json, first_syn)
        self.assertEqual(_scan_completed_audit_count(self.run.pk), 1)

    def test_pillar_openai_failure_marks_run_failed(self):
        def boom(*_a, **_kw):
            r = mock.Mock()
            r.ok = False
            r.status_code = 500
            r.text = "error"
            return r

        with mock.patch("apps.observatory.services.ai_client.requests.post", side_effect=boom):
            run_observatory_analysis_pipeline.apply(args=[self.run.pk])

        self.run.refresh_from_db()
        self.assertEqual(self.run.status, ObservatoryAnalysisRun.Status.FAILED)
        self.assertIn("Pillar analysis failed", self.run.overall_error)
        self.assertTrue(AuditLog.objects.filter(action="OBSERVATORY_SCAN_FAILED").exists())
        self.assertFalse(AuditLog.objects.filter(action="OBSERVATORY_SCAN_COMPLETED").exists())
        self.assertEqual(_scan_completed_audit_count(self.run.pk), 0)

    def test_synthesis_failure_partial_run(self):
        calls = {"n": 0}

        def pillar_then_bad_synth(*_a, **_kw):
            calls["n"] += 1
            if calls["n"] <= 5:
                return _openai_json_response(dict(_PILLAR_AI_OUT))
            r = mock.Mock()
            r.ok = False
            r.status_code = 500
            r.text = "synthesis down"
            return r

        with mock.patch("apps.observatory.services.ai_client.requests.post", side_effect=pillar_then_bad_synth):
            run_observatory_analysis_pipeline.apply(args=[self.run.pk])

        self.run.refresh_from_db()
        self.assertEqual(self.run.status, ObservatoryAnalysisRun.Status.PARTIAL)
        self.assertIn("Synthesis", self.run.overall_error)
        syn = ObservatorySynthesis.objects.get(run=self.run)
        self.assertEqual(syn.status, ObservatorySynthesis.Status.FAILED)
        self.assertEqual(AuditLog.objects.filter(action="OBSERVATORY_PILLAR_ANALYSIS_COMPLETED").count(), 5)
        self.assertFalse(AuditLog.objects.filter(action="OBSERVATORY_SYNTHESIS_COMPLETED").exists())
        self.assertTrue(AuditLog.objects.filter(action="OBSERVATORY_SCAN_FAILED").exists())
        self.assertEqual(_scan_completed_audit_count(self.run.pk), 0)
