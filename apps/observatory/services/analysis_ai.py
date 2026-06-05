"""
Real AI analysis orchestration for Observatory (Phase 2D / 2D.2).

Builds prompts from frozen snapshot JSON, calls the OpenAI client boundary, validates output.
Does not persist ORM rows — ``apps.observatory.tasks`` owns saves and audits.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone

from apps.observatory.models import ObservatoryAnalysisRun, ObservatoryPillarAnalysis
from apps.observatory.services.ai_client import (
    ObservatoryAIError,
    call_observatory_ai_json,
)
from apps.observatory.services.ai_prompts import (
    build_pillar_ai_input,
    build_pillar_prompt,
    build_synthesis_ai_input,
    build_synthesis_prompt,
)
from apps.observatory.services.persistence import canonical_json_hash

PILLAR_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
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
    }
)

SYNTHESIS_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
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
    }
)


def validate_pillar_ai_output(data: dict[str, Any]) -> None:
    missing = sorted(PILLAR_REQUIRED_KEYS - set(data.keys()))
    if missing:
        raise ObservatoryAIError(f"Pillar AI output missing keys: {missing}")
    for key in ("strengths", "weak_areas", "bottlenecks", "evidence_gaps", "recommended_actions", "limitations"):
        v = data.get(key)
        if not isinstance(v, list):
            raise ObservatoryAIError(f"Pillar AI field {key!r} must be a list.")


def validate_synthesis_ai_output(data: dict[str, Any]) -> None:
    missing = sorted(SYNTHESIS_REQUIRED_KEYS - set(data.keys()))
    if missing:
        raise ObservatoryAIError(f"Synthesis AI output missing keys: {missing}")
    for key in ("leadership_priorities", "short_term_actions", "medium_term_actions", "evidence_gaps"):
        v = data.get(key)
        if not isinstance(v, list):
            raise ObservatoryAIError(f"Synthesis AI field {key!r} must be a list.")


def _pillar_outputs_from_run(run: ObservatoryAnalysisRun) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for pa in run.pillar_analyses.order_by("pillar_key"):
        if pa.status != ObservatoryPillarAnalysis.Status.COMPLETED:
            continue
        body = pa.output_json
        if isinstance(body, dict):
            out[pa.pillar_key] = body
    return out


def run_pillar_ai_analysis(
    run: ObservatoryAnalysisRun,
    pillar_key: str,
) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    """
    Run pillar AI once. Returns (output_json, input_hash, model_used, raw_response_meta).

    ``run.snapshot.snapshot_json`` must be the frozen metric snapshot.
    """
    snap = run.snapshot.snapshot_json
    if not isinstance(snap, dict):
        raise ObservatoryAIError("Run snapshot_json is not a dict.")

    inp = build_pillar_ai_input(snap, pillar_key)
    h = canonical_json_hash(inp)
    messages = build_pillar_prompt(inp)
    purpose = f"observatory_pillar:{pillar_key}"
    parsed, model_used = call_observatory_ai_json(
        messages=messages,
        purpose=purpose,
    )
    validate_pillar_ai_output(parsed)
    if "generated_at" not in parsed:
        parsed["generated_at"] = timezone.now().isoformat()
    parsed["generated_by"] = model_used
    meta: dict[str, Any] = {
        "provider": "openai",
        "purpose": purpose,
        "model": model_used,
    }
    return parsed, h, model_used, meta


def run_synthesis_ai_analysis(run: ObservatoryAnalysisRun) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    """Run synthesis AI using frozen snapshot + saved pillar output_json only."""
    snap = run.snapshot.snapshot_json
    if not isinstance(snap, dict):
        raise ObservatoryAIError("Run snapshot_json is not a dict.")

    pillar_outputs = _pillar_outputs_from_run(run)
    inp = build_synthesis_ai_input(snap, pillar_outputs)
    h = canonical_json_hash(inp)
    messages = build_synthesis_prompt(inp)
    purpose = "observatory_synthesis"
    parsed, model_used = call_observatory_ai_json(
        messages=messages,
        purpose=purpose,
    )
    validate_synthesis_ai_output(parsed)
    if "generated_at" not in parsed:
        parsed["generated_at"] = timezone.now().isoformat()
    parsed["generated_by"] = model_used
    meta = {"provider": "openai", "purpose": purpose, "model": model_used}
    return parsed, h, model_used, meta
