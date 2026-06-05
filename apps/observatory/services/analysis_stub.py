"""
Deterministic stub outputs for Observatory analysis (Phase 2C).

**Obsolete for production (Phase 2D.2):** Celery tasks use OpenAI only via ``analysis_ai``;
this module is **not** imported by ``apps.observatory.tasks``. Kept for local experiments
or historical reference only.

No external AI or HTTP. JSON is derived only from the frozen snapshot JSON.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone

STUB_GENERATED_BY = "deterministic_stub"
STUB_META = {"provider": "stub", "phase": "2C"}


def stub_meta() -> dict[str, Any]:
    return dict(STUB_META)


def _now_iso() -> str:
    return timezone.now().isoformat()


def _float_or_none(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _pillar_block(snapshot_json: dict[str, Any], pillar_key: str) -> dict[str, Any]:
    for p in snapshot_json.get("pillars") or []:
        if isinstance(p, dict) and str(p.get("key") or "") == pillar_key:
            return p
    return {}


def build_pillar_stub_input(snapshot_json: dict[str, Any], pillar_key: str) -> dict[str, Any]:
    """Structured input for hashing / stub generation (no DB)."""
    p = _pillar_block(snapshot_json, pillar_key)
    return {
        "schema_version": "observatory_pillar_stub_input_v1",
        "pillar_key": pillar_key,
        "scope_type": snapshot_json.get("scope_type"),
        "scope_label": snapshot_json.get("scope_label"),
        "snapshot_version": snapshot_json.get("snapshot_version"),
        "pillar": p,
        "snapshot_overall": {
            "overall_score": snapshot_json.get("overall_score"),
            "overall_evidence_coverage": snapshot_json.get("overall_evidence_coverage"),
            "overall_confidence": snapshot_json.get("overall_confidence"),
            "warnings": list(snapshot_json.get("warnings") or []),
            "missing_data": list(snapshot_json.get("missing_data") or []),
        },
    }


def stub_pillar_output(stub_input: dict[str, Any]) -> dict[str, Any]:
    """Deterministic pillar-shaped JSON (future AI schema placeholder)."""
    pk = str(stub_input.get("pillar_key") or "unknown")
    pillar = stub_input.get("pillar") if isinstance(stub_input.get("pillar"), dict) else {}
    score = pillar.get("score")
    cov = _float_or_none(pillar.get("evidence_coverage")) or 0.0
    conf = str(pillar.get("confidence") or "unknown")
    label = str(pillar.get("label") or pk)
    metrics = [m for m in (pillar.get("metrics") or []) if isinstance(m, dict)]
    metric_keys = sorted({str(m.get("key") or "") for m in metrics if m.get("key")})
    limitations = [str(x) for x in (pillar.get("limitations") or []) if str(x).strip()][:8]

    # Deterministic risk band from frozen numbers only
    if cov < 0.15:
        risk = "high"
    elif cov < 0.35 or score is None:
        risk = "moderate"
    else:
        risk = "low"

    conf_level = "low"
    if conf == "high":
        conf_level = "high"
    elif conf == "medium":
        conf_level = "moderate"

    seed = f"{pk}|{score}|{cov:.6f}|{conf}"
    return {
        "executive_summary": (
            f"Deterministic stub for pillar {label}: evidence_coverage={cov:.3f}, "
            f"headline_score={score!s}, confidence={conf}. ({seed})"
        ),
        "strengths": [f"Frozen snapshot includes {len(metrics)} metric(s) for this pillar."],
        "weak_areas": (
            ["Headline score is absent or coverage is thin."]
            if score is None or cov < 0.25
            else ["Review metrics with low readiness in the frozen snapshot."]
        ),
        "bottlenecks": (
            [f"Low evidence coverage ({cov:.2f}) constrains interpretation."]
            if cov < 0.3
            else [f"Pillar status: {pillar.get('status') or 'unknown'}."]
        ),
        "evidence_gaps": list(stub_input.get("snapshot_overall", {}).get("missing_data") or [])[:5]
        or ["No explicit missing_data entries in frozen snapshot."],
        "recommended_actions": [
            "Validate scoping and catalog coverage before trusting leadership narratives.",
            "Treat this output as scaffold-only (Phase 2C).",
        ],
        "risk_level": risk,
        "confidence_level": conf_level,
        "source_metrics_used": metric_keys,
        "limitations": limitations
        or ["Stub does not evaluate raw workflow rows; only the frozen snapshot JSON."],
        "generated_by": STUB_GENERATED_BY,
        "generated_at": _now_iso(),
    }


def build_synthesis_stub_input(
    snapshot_json: dict[str, Any],
    pillar_outputs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Input payload for synthesis hashing (pillar outputs are stub JSON only)."""
    summaries = {}
    for k in sorted(pillar_outputs.keys()):
        po = pillar_outputs.get(k) or {}
        summaries[k] = {
            "risk_level": po.get("risk_level"),
            "executive_summary": (po.get("executive_summary") or "")[:400],
        }
    return {
        "schema_version": "observatory_synthesis_stub_input_v1",
        "scope_type": snapshot_json.get("scope_type"),
        "scope_label": snapshot_json.get("scope_label"),
        "snapshot_version": snapshot_json.get("snapshot_version"),
        "overall_evidence_coverage": snapshot_json.get("overall_evidence_coverage"),
        "overall_confidence": snapshot_json.get("overall_confidence"),
        "pillar_summaries": summaries,
    }


def _pillar_score_tuple(p: dict[str, Any]) -> tuple[float, str]:
    """Higher is better for strongest; None scores sort last."""
    key = str(p.get("key") or "")
    s = p.get("score")
    v = _float_or_none(s)
    if v is None:
        return (-1.0, key)
    return (v, key)


def stub_synthesis_output(
    snapshot_json: dict[str, Any],
    pillar_outputs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Deterministic synthesis-shaped JSON (future AI schema placeholder)."""
    pillars = [p for p in (snapshot_json.get("pillars") or []) if isinstance(p, dict)]
    if not pillars:
        overall_cov = _float_or_none(snapshot_json.get("overall_evidence_coverage")) or 0.0
        return {
            "overall_interpretation": "No pillar blocks in frozen snapshot; stub synthesis only.",
            "strongest_pillar": "",
            "weakest_pillar": "",
            "biggest_bottleneck": "Missing pillar data in snapshot_json.",
            "leadership_priorities": ["Restore measurement integrity before leadership use."],
            "short_term_actions": ["Re-run measurement after data fixes."],
            "medium_term_actions": ["Instrument thin pillars per registry roadmap."],
            "evidence_gaps": list(snapshot_json.get("missing_data") or [])[:8],
            "risk_level": "high",
            "confidence_level": "low",
            "coverage_warning": "Overall evidence coverage is very low."
            if overall_cov < 0.2
            else None,
            "generated_by": STUB_GENERATED_BY,
            "generated_at": _now_iso(),
        }

    strongest = max(pillars, key=_pillar_score_tuple)
    weakest = min(pillars, key=_pillar_score_tuple)
    sk_strong = str(strongest.get("key") or "")
    sk_weak = str(weakest.get("key") or "")

    overall_cov = _float_or_none(snapshot_json.get("overall_evidence_coverage")) or 0.0
    cov_warn = None
    if overall_cov < 0.2:
        cov_warn = "Overall evidence coverage is low; treat headline scores cautiously."
    elif overall_cov < 0.35:
        cov_warn = "Evidence coverage is moderate; confirm thin pillars before prioritisation."

    wk = str(snapshot_json.get("overall_confidence") or "")
    risk = "moderate"
    if overall_cov < 0.2 or wk == "low":
        risk = "high"
    elif overall_cov >= 0.5 and wk == "high":
        risk = "low"

    return {
        "overall_interpretation": (
            f"Deterministic synthesis across {len(pillars)} pillars for scope "
            f"{snapshot_json.get('scope_label')!s} (overall_coverage={overall_cov:.3f})."
        ),
        "strongest_pillar": sk_strong,
        "weakest_pillar": sk_weak,
        "biggest_bottleneck": (
            f"Weakest pillar by frozen headline score: {sk_weak} "
            f"(see frozen snapshot metrics for details)."
        ),
        "leadership_priorities": [
            f"Stabilise evidence for {sk_weak} before institution-wide narratives.",
            f"Build on strengths observed in {sk_strong} where coverage supports it.",
        ],
        "short_term_actions": [
            "Review warnings and missing_data in the frozen snapshot JSON.",
            "Confirm cohort scope matches leadership intent.",
        ],
        "medium_term_actions": [
            "Close instrumentation gaps flagged as future_module_required in metrics.",
        ],
        "evidence_gaps": list(snapshot_json.get("missing_data") or [])[:8]
        or ["No explicit missing_data entries in frozen snapshot."],
        "risk_level": risk,
        "confidence_level": "high" if wk == "high" and overall_cov >= 0.45 else ("moderate" if overall_cov >= 0.25 else "low"),
        "coverage_warning": cov_warn,
        "generated_by": STUB_GENERATED_BY,
        "generated_at": _now_iso(),
    }
