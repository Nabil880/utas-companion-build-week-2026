"""
Structured AI inputs and OpenRouter-style prompts for The Observatory (Phase 2D).

All data is taken from frozen ``snapshot_json`` and (for synthesis) saved pillar
``output_json`` dicts only — no live workflow ORM queries.
"""

from __future__ import annotations

import json
from typing import Any


def _pillar_block(snapshot_json: dict[str, Any], pillar_key: str) -> dict[str, Any]:
    for p in snapshot_json.get("pillars") or []:
        if isinstance(p, dict) and str(p.get("key") or "") == pillar_key:
            return dict(p) if p else {}
    return {}


def build_pillar_ai_input(snapshot_json: dict[str, Any], pillar_key: str) -> dict[str, Any]:
    """Structured pillar payload for hashing and model prompting (frozen JSON only)."""
    pillar = _pillar_block(snapshot_json, pillar_key)
    metrics = [m for m in (pillar.get("metrics") or []) if isinstance(m, dict)]
    return {
        "schema_version": "observatory_pillar_ai_input_v1",
        "pillar_key": pillar_key,
        "scope_type": snapshot_json.get("scope_type"),
        "scope_label": snapshot_json.get("scope_label"),
        "snapshot_version": snapshot_json.get("snapshot_version"),
        "pillar": pillar,
        "pillar_metrics": metrics,
        "snapshot_overall": {
            "overall_score": snapshot_json.get("overall_score"),
            "overall_evidence_coverage": snapshot_json.get("overall_evidence_coverage"),
            "overall_confidence": snapshot_json.get("overall_confidence"),
            "warnings": list(snapshot_json.get("warnings") or []),
            "missing_data": list(snapshot_json.get("missing_data") or []),
        },
    }


def build_synthesis_ai_input(
    snapshot_json: dict[str, Any],
    pillar_outputs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Synthesis payload: frozen snapshot header + saved pillar outputs only."""
    summaries: dict[str, Any] = {}
    for k in sorted(pillar_outputs.keys()):
        po = pillar_outputs.get(k) or {}
        if not isinstance(po, dict):
            continue
        summaries[k] = {
            "executive_summary": (po.get("executive_summary") or "")[:800],
            "risk_level": po.get("risk_level"),
            "confidence_level": po.get("confidence_level"),
            "source_metrics_used": po.get("source_metrics_used"),
        }
    return {
        "schema_version": "observatory_synthesis_ai_input_v1",
        "scope_type": snapshot_json.get("scope_type"),
        "scope_label": snapshot_json.get("scope_label"),
        "snapshot_version": snapshot_json.get("snapshot_version"),
        "overall_score": snapshot_json.get("overall_score"),
        "overall_evidence_coverage": snapshot_json.get("overall_evidence_coverage"),
        "overall_confidence": snapshot_json.get("overall_confidence"),
        "warnings": list(snapshot_json.get("warnings") or []),
        "missing_data": list(snapshot_json.get("missing_data") or []),
        "pillar_summaries": summaries,
    }


def _json_instruction_footer() -> str:
    return (
        "Return a single JSON object only (no markdown fences, no commentary before or after). "
        "Use double-quoted keys. Lists must be JSON arrays of strings where specified."
    )


def build_pillar_prompt(input_payload: dict[str, Any]) -> list[dict[str, str]]:
    """
    Build chat messages for pillar analysis.

    Returns OpenRouter-style ``[{"role": "system"|"user", "content": str}, ...]``.
    """
    pillar_key = str(input_payload.get("pillar_key") or "")
    system = (
        "You are an academic leadership decision-support assistant for UTAS Companion's "
        "Observatory metric snapshot.\n\n"
        "Rules:\n"
        "- Use ONLY the JSON facts in the user message. Do not invent numbers, courses, or events.\n"
        "- Clearly separate poor measured performance from missing or sparse data (null scores, low coverage).\n"
        "- Outputs are decision-support only, not approvals or policy.\n"
        "- Explicitly acknowledge evidence limitations where data is thin or proxy-based.\n"
        "- " + _json_instruction_footer() + "\n\n"
        "Required top-level JSON keys (all string or array values as specified):\n"
        "executive_summary (string), strengths (array of strings), weak_areas (array), "
        "bottlenecks (array), evidence_gaps (array), recommended_actions (array), "
        "risk_level (string), confidence_level (string), source_metrics_used (array of strings), "
        "limitations (array of strings).\n"
    )
    user = (
        "Frozen Observatory pillar input (do not assume any data outside this object):\n"
        + json.dumps(input_payload, indent=2, ensure_ascii=False, default=str)
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def build_synthesis_prompt(input_payload: dict[str, Any]) -> list[dict[str, str]]:
    """Build chat messages for cross-pillar synthesis (saved pillar outputs embedded only)."""
    system = (
        "You are synthesizing leadership decision-support commentary from frozen Observatory "
        "metrics and prior per-pillar summaries.\n\n"
        "Rules:\n"
        "- Use ONLY the JSON in the user message. Do not invent facts outside it.\n"
        "- Treat missing data and low evidence coverage as first-class limitations; "
        "call out evidence limitations clearly in limitations-style fields and in narrative fields.\n"
        "- Outputs are decision-support only.\n"
        "- " + _json_instruction_footer() + "\n\n"
        "Required top-level JSON keys:\n"
        "overall_interpretation (string), strongest_pillar (string), weakest_pillar (string), "
        "biggest_bottleneck (string), leadership_priorities (array of strings), "
        "short_term_actions (array), medium_term_actions (array), evidence_gaps (array), "
        "risk_level (string), confidence_level (string), coverage_warning (string or null).\n"
    )
    user = (
        "Frozen Observatory synthesis input:\n"
        + json.dumps(input_payload, indent=2, ensure_ascii=False, default=str)
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
