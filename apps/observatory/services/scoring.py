"""Conservative aggregation: missing denominators do not imply poor performance."""

from __future__ import annotations

from typing import Any, Iterable

_CONF_ORDER = {"low": 0, "medium": 1, "high": 2}

# Down-weights pillars with weaker observability in the overall performance blend.
_CONF_WEIGHT = {"high": 1.0, "medium": 0.68, "low": 0.38}


def confidence_minimum(labels: Iterable[str]) -> str:
    """Return the weakest confidence label in the iterable."""
    seq = [str(x or "low").strip().lower() for x in labels]
    if not seq:
        return "low"
    worst_i = min(_CONF_ORDER.get(x, 0) for x in seq)
    for k, v in _CONF_ORDER.items():
        if v == worst_i:
            return k
    return "low"


def mean_or_none(values: list[float | None]) -> float | None:
    nums = [v for v in values if v is not None]
    if not nums:
        return None
    return sum(nums) / len(nums)


def coverage_mean(values: list[float]) -> float:
    if not values:
        return 0.0
    return max(0.0, min(1.0, sum(values) / len(values)))


def weighted_overall_score(
    pillar_scores: list[tuple[float | None, float]],
) -> float | None:
    """
    Legacy: weight pillar scores by a single weight (e.g. evidence_coverage).

    Prefer ``calibrated_overall_performance`` for Observatory snapshots (Phase 1A.1+).
    """
    parts: list[tuple[float, float]] = []
    for score, weight in pillar_scores:
        if score is None or weight <= 0:
            continue
        parts.append((score, weight))
    if not parts:
        return None
    num = sum(s * w for s, w in parts)
    den = sum(w for _, w in parts)
    if den <= 0:
        return None
    return max(0.0, min(1.0, num / den))


def calibrated_overall_performance(pillars: list[Any]) -> float | None:
    """
    Coverage- and confidence-aware aggregate performance.

    Each pillar contributes ``score × pillar_evidence_coverage × f(confidence)``
    so thin or low-confidence pillars cannot dominate the headline number.
    Pillars with ``score is None`` are excluded from the blend (they still affect
    overall confidence / coverage via ``calibrated_overall_confidence``).
    """
    num = 0.0
    den = 0.0
    for p in pillars:
        sc = getattr(p, "score", None)
        if sc is None:
            continue
        cov = max(0.0, min(1.0, float(getattr(p, "evidence_coverage", 0.0) or 0.0)))
        conf = str(getattr(p, "confidence", "low") or "low").strip().lower()
        cw = _CONF_WEIGHT.get(conf, 0.38)
        # Floor so a tiny non-zero coverage still registers without exploding weight.
        w = max(0.02, cov) * cw
        num += float(sc) * w
        den += w
    if den <= 0:
        return None
    return max(0.0, min(1.0, num / den))


def calibrated_overall_confidence(pillars: list[Any], mean_pillar_coverage: float) -> str:
    """Downgrade headline confidence when mean pillar evidence coverage is thin."""
    base = confidence_minimum([str(getattr(p, "confidence", "low") or "low") for p in pillars])
    if mean_pillar_coverage < 0.22:
        return confidence_minimum([base, "low"])
    if mean_pillar_coverage < 0.48:
        return confidence_minimum([base, "medium"])
    return base
