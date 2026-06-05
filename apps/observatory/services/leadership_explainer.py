"""
Deterministic leadership explanations for Observatory snapshots (Phase AI-6C / AI-6C.1).

No AI calls, no scoring changes — translates headline numbers into decision-support language.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Mapping

from apps.observatory.services.measurement import MetricResult, ObservatorySnapshot, PillarResult

CDP_AI_V3_PREFIX = "tl_cdp_ai_v3_"
COURSE_AUDIT_AI_PREFIX = "tl_course_audit_ai_"
ADVISING_EVIDENCE_PREFIX = "tl_advising_"
ADVISING_EVIDENCE_EXCLUDED_KEYS = frozenset({"tl_advising_analysis_ready_share"})
CAUTION_NOTE = (
    "Observatory signals are decision-support indicators. They should guide review and "
    "improvement, not replace academic judgment."
)

_COVERAGE_LOW = 0.30
_COVERAGE_MID = 0.60
_CDP_COVERAGE_LOW = 0.50
_CDP_COVERAGE_HIGH = 0.50

_MAX_PRIORITIES = 3
_MAX_CDP_SUMMARY = 3
_MAX_ACTIONS = 4
_MAX_PILLAR_PRIORITIES = 3
_MAX_PILLAR_ACTIONS = 4

WEAK_PROXY_PILLAR_KEYS = frozenset(
    {
        "research_knowledge",
        "industry_employability",
        "innovation_entrepreneurship",
    }
)


@dataclass
class PillarLeadershipExplanation:
    pillar_key: str
    headline: str
    meaning: str
    evidence_note: str
    priority_signals: tuple[str, ...] = ()
    recommended_actions: tuple[str, ...] = ()
    caution_note: str = CAUTION_NOTE

    def to_jsonable(self) -> dict[str, Any]:
        d = asdict(self)
        d["priority_signals"] = list(self.priority_signals)
        d["recommended_actions"] = list(self.recommended_actions)
        return d


@dataclass
class LeadershipExplanation:
    headline: str
    score_explanation: str
    evidence_coverage_explanation: str
    confidence_explanation: str
    priority_messages: tuple[str, ...] = ()
    recommended_actions: tuple[str, ...] = ()
    caution_note: str = CAUTION_NOTE
    cdp_ai_summary: tuple[str, ...] = ()

    def to_jsonable(self) -> dict[str, Any]:
        d = asdict(self)
        d["priority_messages"] = list(self.priority_messages)
        d["recommended_actions"] = list(self.recommended_actions)
        d["cdp_ai_summary"] = list(self.cdp_ai_summary)
        return d


def explain_leadership_snapshot(
    snapshot: ObservatorySnapshot | Mapping[str, Any],
) -> LeadershipExplanation:
    """Build a leadership-facing explanation from a snapshot or its jsonable dict."""
    if isinstance(snapshot, ObservatorySnapshot):
        overall_score = snapshot.overall_score
        overall_coverage = snapshot.overall_evidence_coverage
        overall_confidence = snapshot.overall_confidence
        tl_metrics = _tl_metrics_from_pillars(snapshot.pillars)
    else:
        overall_score = snapshot.get("overall_score")
        overall_coverage = float(snapshot.get("overall_evidence_coverage") or 0.0)
        overall_confidence = str(snapshot.get("overall_confidence") or "low")
        tl_metrics = _tl_metrics_from_json_pillars(snapshot.get("pillars") or [])

    cdp_summary, cdp_actions, cdp_priorities = _cdp_ai_interpretation(tl_metrics)
    ca_summary, ca_actions, ca_priorities = _course_audit_ai_interpretation(tl_metrics)
    adv_summary, adv_actions, adv_priorities = _advising_evidence_interpretation(tl_metrics)

    scope_actions: list[str] = []
    if overall_score is None:
        scope_actions.append(
            "Build scored workflow evidence before treating the headline as performance."
        )
    elif overall_coverage < _COVERAGE_LOW:
        scope_actions.append("Prioritize missing workflow evidence in this scope.")
    elif overall_coverage < _COVERAGE_MID:
        scope_actions.append("Close the largest CDP, moderation, and grade-analysis gaps.")

    summary, priorities, actions = _finalize_leadership_buckets(
        cdp_summary + ca_summary + adv_summary,
        cdp_priorities + ca_priorities + adv_priorities,
        cdp_actions + ca_actions + adv_actions + scope_actions,
    )

    return LeadershipExplanation(
        headline=_headline(overall_score, overall_coverage, overall_confidence),
        score_explanation=_score_explanation(overall_score),
        evidence_coverage_explanation=_evidence_coverage_explanation(overall_coverage),
        confidence_explanation=_confidence_explanation(overall_confidence),
        priority_messages=tuple(priorities),
        recommended_actions=tuple(actions),
        caution_note=CAUTION_NOTE,
        cdp_ai_summary=tuple(summary),
    )


def _is_tl_ai_evidence_metric_key(key: str) -> bool:
    if key in ADVISING_EVIDENCE_EXCLUDED_KEYS:
        return False
    return (
        key.startswith(CDP_AI_V3_PREFIX)
        or key.startswith(COURSE_AUDIT_AI_PREFIX)
        or key.startswith(ADVISING_EVIDENCE_PREFIX)
    )


def _tl_metrics_from_pillars(pillars: list[PillarResult]) -> dict[str, MetricResult]:
    for p in pillars:
        if p.key == "teaching_learning":
            return {m.key: m for m in p.metrics if _is_tl_ai_evidence_metric_key(m.key)}
    return {}


def _tl_metrics_from_json_pillars(pillars: list[Any]) -> dict[str, dict[str, Any]]:
    for p in pillars:
        if (p.get("key") if isinstance(p, dict) else getattr(p, "key", None)) == "teaching_learning":
            metrics = p.get("metrics", []) if isinstance(p, dict) else getattr(p, "metrics", [])
            out: dict[str, dict[str, Any]] = {}
            for m in metrics:
                key = m.get("key") if isinstance(m, dict) else m.key
                if _is_tl_ai_evidence_metric_key(str(key)):
                    out[str(key)] = m if isinstance(m, dict) else m.to_jsonable()
            return out
    return {}


def _metric_ratio(metric: MetricResult | Mapping[str, Any]) -> float | None:
    if isinstance(metric, MetricResult):
        den = metric.denominator
        num = metric.numerator
    else:
        den = int(metric.get("denominator") or 0)
        num = float(metric.get("numerator") or 0)
    if den <= 0:
        return None
    return max(0.0, min(1.0, num / den))


def _metric_numerator(metric: MetricResult | Mapping[str, Any]) -> float:
    if isinstance(metric, MetricResult):
        return float(metric.numerator)
    return float(metric.get("numerator") or 0)


def _metric_denominator(metric: MetricResult | Mapping[str, Any]) -> int:
    if isinstance(metric, MetricResult):
        return int(metric.denominator)
    return int(metric.get("denominator") or 0)


def _headline(
    score: float | None,
    coverage: float,
    confidence: str,
) -> str:
    if score is None:
        return "Evidence is still forming — use this readout for direction, not final judgment."
    if score < 0.25:
        return "Early-stage signals — strengthen foundational workflow evidence first."
    if score < 0.50:
        return "Foundational progress — improve consistency before relying on the headline score."
    if score < 0.75:
        return "Developing signals — review coverage gaps alongside the headline score."
    conf = (confidence or "low").strip().lower()
    if conf == "high" and coverage >= _COVERAGE_MID:
        return "Stronger signals with reasonable coverage — confirm limitations before acting."
    return "Stronger performance signals — still interpret with coverage and confidence."


def _score_explanation(score: float | None) -> str:
    if score is None:
        return "Not enough scored evidence yet for a reliable performance estimate."
    s = float(score)
    if s < 0.25:
        return "Evidence points to an early-stage or weak performance position."
    if s < 0.50:
        return "Foundational evidence exists; improvement is still needed."
    if s < 0.75:
        return "Signals are developing; consistency can still improve."
    return "Signals are strong; still check coverage and confidence."


def _evidence_coverage_explanation(coverage: float) -> str:
    c = float(coverage)
    if c < _COVERAGE_LOW:
        return "Many required signals are still missing or not instrumented."
    if c < _COVERAGE_MID:
        return "Some evidence exists, but important gaps remain."
    return "Coverage is improving; review metric limitations before acting."


def _confidence_explanation(confidence: str) -> str:
    c = (confidence or "low").strip().lower()
    if c == "high":
        return "Supported by stronger evidence; still interpret with scope context."
    if c in ("medium", "moderate", "med"):
        return "Useful for planning, but still depends on available evidence."
    return "Treat as a direction indicator, not a final judgment."


def _cdp_ai_interpretation(
    metrics: dict[str, MetricResult] | dict[str, Mapping[str, Any]],
) -> tuple[list[str], list[str], list[str]]:
    """Return (summary, actions, priorities) before cross-bucket deduplication."""
    if not metrics:
        return [], [], []

    creator = metrics.get("tl_cdp_ai_v3_creator_review_coverage")
    approver = metrics.get("tl_cdp_ai_v3_approver_review_coverage")
    both = metrics.get("tl_cdp_ai_v3_both_reviews_coverage")

    summary: list[str] = []
    actions: list[str] = []
    priorities: list[str] = []

    cdp_total = _cdp_denominator_total(metrics, creator=creator, approver=approver)
    if cdp_total <= 0:
        summary.append("No scoped CDPs are in this view yet.")
        actions.append("Confirm course scope and CDP records for this constellation.")
        return summary, actions, priorities

    creator_ratio = _metric_ratio(creator) if creator else None
    approver_ratio = _metric_ratio(approver) if approver else None
    both_ratio = _metric_ratio(both) if both else None

    if creator_ratio is not None and creator_ratio < _CDP_COVERAGE_LOW:
        summary.append("CDP AI review coverage is still developing in this scope.")
        actions.append("Increase structured CDP AI review coverage in this scope.")
    elif (
        creator_ratio is not None
        and creator_ratio >= _CDP_COVERAGE_HIGH
        and approver_ratio is not None
        and approver_ratio < _CDP_COVERAGE_HIGH
    ):
        summary.append("Creator-stage CDP AI review is ahead of approval-stage review.")
        actions.append("Strengthen PC approval-stage CDP AI review.")
    elif (both_ratio is not None and both_ratio >= _CDP_COVERAGE_HIGH) or (
        creator_ratio is not None
        and approver_ratio is not None
        and creator_ratio >= _CDP_COVERAGE_HIGH
        and approver_ratio >= _CDP_COVERAGE_HIGH
    ):
        summary.append(
            "CDP quality evidence is strengthening across creator and approval stages."
        )

    if _metric_numerator(metrics.get("tl_cdp_ai_v3_critical_findings_share") or {}) > 0:
        priorities.append("Some reviewed CDPs have critical approver findings.")
    if _metric_numerator(metrics.get("tl_cdp_ai_v3_approver_high_risk_share") or {}) > 0:
        priorities.append("Some reviewed CDPs are flagged high risk before approval.")
    if _metric_numerator(metrics.get("tl_cdp_ai_v3_high_creator_priority_share") or {}) > 0:
        priorities.append("Some reviewed CDPs show high-priority weekly alignment issues.")

    risk_present = bool(priorities)
    if risk_present:
        actions.append("Review flagged CDPs before the next approval cycle.")

    gap_labels: list[str] = []
    if _metric_numerator(metrics.get("tl_cdp_ai_v3_clo_ga_nonpass_share") or {}) > 0:
        gap_labels.append("CLO/GA mapping")
    if _metric_numerator(metrics.get("tl_cdp_ai_v3_practical_evidence_gap_share") or {}) > 0:
        gap_labels.append("practical evidence")
    if _metric_numerator(metrics.get("tl_cdp_ai_v3_assessment_alignment_gap_share") or {}) > 0:
        gap_labels.append("assessment alignment")
    if _metric_numerator(metrics.get("tl_cdp_ai_v3_resource_suitability_gap_share") or {}) > 0:
        gap_labels.append("resource suitability")

    if gap_labels:
        if len(gap_labels) == 1:
            summary.append(f"Reviewed CDPs show a gap in {gap_labels[0]}.")
        else:
            joined = ", ".join(gap_labels[:2])
            if len(gap_labels) > 2:
                joined += ", and related areas"
            summary.append(f"Reviewed CDPs show gaps in {joined}.")
        actions.append("Focus next review cycle on CLO/GA mapping and practical evidence.")

    if _metric_numerator(metrics.get("tl_cdp_ai_v3_return_recommended_share") or {}) > 0:
        actions.append("Use returned CDPs as structured improvement loops, not punishment.")

    if _metric_numerator(metrics.get("tl_cdp_ai_v3_priority_weekly_rows_share") or {}) > 0:
        if not any("weekly" in p.lower() for p in priorities):
            priorities.append("Some reviewed CDPs have priority weekly rows flagged.")

    return summary, actions, priorities


def _course_audit_ai_interpretation(
    metrics: dict[str, MetricResult] | dict[str, Mapping[str, Any]],
) -> tuple[list[str], list[str], list[str]]:
    """Return (summary, actions, priorities) for Course Audit AI evidence signals."""
    if not metrics:
        return [], [], []

    ai_metrics = {k: v for k, v in metrics.items() if k.startswith(COURSE_AUDIT_AI_PREFIX)}
    if not ai_metrics:
        return [], [], []

    summary: list[str] = []
    actions: list[str] = []
    priorities: list[str] = []

    completed = ai_metrics.get("tl_course_audit_ai_completed_share")
    denom = _metric_denominator(completed) if completed else 0
    if denom <= 0:
        return summary, actions, priorities

    if _metric_numerator(ai_metrics.get("tl_course_audit_ai_any_major_gap_share") or {}) > 0:
        summary.append(
            "Course audit evidence suggests uploaded teaching materials need stronger "
            "alignment with approved plans."
        )
        priorities.append("Some AI-audited handouts show major PC or CC checklist gaps.")

    gap_bits: list[str] = []
    if _metric_numerator(ai_metrics.get("tl_course_audit_ai_pc_coverage_below_share") or {}) > 0:
        gap_bits.append("CLO coverage")
    if _metric_numerator(ai_metrics.get("tl_course_audit_ai_cc_outcomes_per_chapter_gap_share") or {}) > 0:
        gap_bits.append("chapter outcomes")
    if _metric_numerator(ai_metrics.get("tl_course_audit_ai_cc_caption_gap_share") or {}) > 0:
        gap_bits.append("captions")
    if _metric_numerator(ai_metrics.get("tl_course_audit_ai_pc_innovation_below_share") or {}) > 0:
        gap_bits.append("innovative methods")
    if _metric_numerator(ai_metrics.get("tl_course_audit_ai_pc_sequence_below_share") or {}) > 0:
        gap_bits.append("logical sequence")
    if _metric_numerator(ai_metrics.get("tl_course_audit_ai_cc_organization_gap_share") or {}) > 0:
        gap_bits.append("organization")
    if _metric_numerator(ai_metrics.get("tl_course_audit_ai_cc_linguistic_clarity_gap_share") or {}) > 0:
        gap_bits.append("linguistic clarity")
    if _metric_numerator(ai_metrics.get("tl_course_audit_ai_cc_references_gap_share") or {}) > 0:
        gap_bits.append("citations or references")

    if gap_bits:
        joined = ", ".join(gap_bits[:4])
        if len(gap_bits) > 4:
            joined += ", and related criteria"
        actions.append(
            f"Review handout audit rows marked Below or NO/PARTIAL, especially {joined}."
        )

    if _metric_numerator(ai_metrics.get("tl_course_audit_ai_any_major_gap_share") or {}) > 0:
        actions.append("Use Course Audit findings to improve the next CDP/material preparation cycle.")

    if _metric_numerator(completed or {}) == 0 and denom > 0:
        summary.append("Course Audit AI evidence is not yet available for scoped handout audits.")

    return summary, actions, priorities


def _advising_evidence_interpretation(
    metrics: dict[str, MetricResult] | dict[str, Mapping[str, Any]],
) -> tuple[list[str], list[str], list[str]]:
    """Return (summary, actions, priorities) for aggregate advising evidence signals."""
    if not metrics:
        return [], [], []

    adv_metrics = {
        k: v
        for k, v in metrics.items()
        if k.startswith(ADVISING_EVIDENCE_PREFIX) and k not in ADVISING_EVIDENCE_EXCLUDED_KEYS
    }
    if not adv_metrics:
        return [], [], []

    summary: list[str] = []
    actions: list[str] = []
    priorities: list[str] = []

    denom = _metric_denominator(adv_metrics.get("tl_advising_profiles_covered_share") or {})
    if denom <= 0:
        return summary, actions, priorities

    if _metric_numerator(adv_metrics.get("tl_advising_any_academic_risk_share") or {}) > 0:
        summary.append("Advising evidence suggests some students need closer academic follow-up.")
        priorities.append("Aggregate advising signals show academic risk patterns in this scope.")

    if any(
        _metric_numerator(adv_metrics.get(k) or {}) > 0
        for k in (
            "tl_advising_probation_risk_share",
            "tl_advising_progression_warning_share",
            "tl_advising_repeat_failure_risk_share",
            "tl_advising_study_duration_warning_share",
        )
    ):
        actions.append(
            "Prioritize advising follow-up for probation, progression, repeated-course, "
            "and study-duration risk groups."
        )

    if _metric_numerator(adv_metrics.get("tl_advising_missing_timetable_share") or {}) > 0:
        actions.append(
            "Missing timetable evidence should be treated as a follow-up item, "
            "not automatically as inactivity."
        )

    if _metric_numerator(adv_metrics.get("tl_advising_any_academic_risk_share") or {}) > 0:
        actions.append(
            "Use advising signals to guide support planning; do not treat aggregate "
            "signals as individual academic judgment."
        )

    return summary, actions, priorities


def _finalize_leadership_buckets(
    summary: list[str],
    priorities: list[str],
    actions: list[str],
) -> tuple[list[str], list[str], list[str]]:
    """Cross-bucket dedupe and enforce caps."""
    used_themes: set[str] = set()

    out_priorities = _take_unique(priorities, used_themes, max_items=_MAX_PRIORITIES)
    out_summary = _take_unique(summary, used_themes, max_items=_MAX_CDP_SUMMARY)
    out_actions = _take_unique(actions, used_themes, max_items=_MAX_ACTIONS)

    return out_summary, out_priorities, out_actions


def _message_themes(text: str) -> set[str]:
    t = text.strip().lower()
    themes: set[str] = set()
    patterns = (
        (r"increase structured cdp ai review", "cdp_coverage_action"),
        (r"cdp ai review coverage is still developing", "cdp_coverage_low"),
        (r"strengthening across creator", "cdp_coverage_strong"),
        (r"creator-stage cdp ai review is ahead", "cdp_stage_gap"),
        (r"critical approver|critical findings", "critical"),
        (r"high risk before approval|high-risk", "high_risk"),
        (r"high-priority weekly|priority weekly", "weekly_priority"),
        (r"clo/ga|clo and ga", "clo_ga"),
        (r"practical evidence", "practical"),
        (r"assessment alignment", "assessment"),
        (r"resource suitability|references and resources", "resources"),
        (r"flagged cdps|review flagged", "flagged_review"),
        (r"returned cdps|improvement loops", "return_loop"),
        (r"creator-stage|approval-stage", "stage_balance"),
        (r"strengthening across creator", "both_stages"),
        (r"no scoped cdps", "no_cdps"),
        (r"workflow evidence|instrumented", "scope_evidence"),
        (r"course audit evidence|handout audit", "course_audit_gap"),
        (r"clo coverage|chapter outcomes|captions", "course_audit_criteria"),
        (r"cdp/material preparation", "course_audit_cycle"),
        (r"advising evidence|academic follow-up", "advising_risk"),
        (r"support planning|aggregate signals", "advising_planning"),
        (r"missing timetable|not automatically as inactivity", "advising_timetable"),
    )
    for pattern, theme in patterns:
        if re.search(pattern, t):
            themes.add(theme)
    if not themes:
        themes.add(re.sub(r"[^a-z0-9]+", "_", t)[:48])
    return themes


def _take_unique(
    items: list[str],
    used_themes: set[str],
    *,
    max_items: int,
) -> list[str]:
    out: list[str] = []
    seen_text: set[str] = set()
    for item in items:
        t = item.strip()
        if not t or t in seen_text:
            continue
        themes = _message_themes(t)
        if themes & used_themes:
            continue
        seen_text.add(t)
        used_themes |= themes
        out.append(t)
        if len(out) >= max_items:
            break
    return out


def _cdp_denominator_total(
    metrics: dict[str, MetricResult] | dict[str, Mapping[str, Any]],
    *,
    creator: MetricResult | Mapping[str, Any] | None,
    approver: MetricResult | Mapping[str, Any] | None,
) -> int:
    for m in (creator, approver, metrics.get("tl_cdp_ai_v3_any_review_coverage")):
        if m is not None:
            d = _metric_denominator(m)
            if d > 0:
                return d
    return max((_metric_denominator(m) for m in metrics.values()), default=0)


def build_pillar_leadership_explanations(
    snapshot: ObservatorySnapshot | Mapping[str, Any],
) -> dict[str, PillarLeadershipExplanation]:
    """Deterministic leadership copy for each pillar (planet overlay)."""
    pillars = _pillars_from_snapshot(snapshot)
    return {p.key: explain_pillar_for_leadership(snapshot, p.key) for p in pillars}


def explain_pillar_for_leadership(
    snapshot: ObservatorySnapshot | Mapping[str, Any],
    pillar_key: str,
) -> PillarLeadershipExplanation:
    pillar = _find_pillar(snapshot, pillar_key)
    if pillar is None:
        return PillarLeadershipExplanation(
            pillar_key=pillar_key,
            headline="Pillar not found in snapshot.",
            meaning="No measurement data is available for this pillar in the current view.",
            evidence_note="Confirm scope selection and refresh the Observatory snapshot.",
        )

    score = pillar.score
    coverage = float(pillar.evidence_coverage or 0.0)
    confidence = str(pillar.confidence or "low")
    metrics = _metrics_by_key(pillar)

    meaning = _pillar_base_meaning(score, pillar)
    conf_phrase = _pillar_confidence_phrase(confidence)
    if conf_phrase:
        meaning = f"{meaning} {conf_phrase}"

    priorities: list[str] = []
    actions: list[str] = []

    if pillar_key == "teaching_learning":
        _teaching_learning_pillar_signals(pillar, metrics, priorities, actions)
    elif pillar_key == "research_knowledge":
        _research_pillar_signals(pillar, priorities, actions)
    elif pillar_key == "industry_employability":
        _industry_pillar_signals(pillar, priorities, actions)
    elif pillar_key == "innovation_entrepreneurship":
        _innovation_pillar_signals(pillar, priorities, actions)
    elif pillar_key == "recognition_visibility":
        _recognition_pillar_signals(pillar, priorities, actions, metrics)

    if score is None and not actions:
        actions.append("Improve workflow completion and evidence capture for this pillar.")

    pri_out, act_out = _finalize_pillar_buckets(priorities, actions)

    return PillarLeadershipExplanation(
        pillar_key=pillar_key,
        headline=_pillar_score_headline(score),
        meaning=meaning,
        evidence_note=_pillar_evidence_note(coverage),
        priority_signals=tuple(pri_out),
        recommended_actions=tuple(act_out),
        caution_note=CAUTION_NOTE,
    )


def _pillars_from_snapshot(
    snapshot: ObservatorySnapshot | Mapping[str, Any],
) -> list[PillarResult]:
    if isinstance(snapshot, ObservatorySnapshot):
        return list(snapshot.pillars)
    raw = snapshot.get("pillars") or []
    out: list[PillarResult] = []
    for p in raw:
        if isinstance(p, PillarResult):
            out.append(p)
        elif isinstance(p, dict):
            metrics = []
            for m in p.get("metrics") or []:
                if isinstance(m, MetricResult):
                    metrics.append(m)
                elif isinstance(m, dict):
                    metrics.append(
                        MetricResult(
                            key=str(m.get("key") or ""),
                            label=str(m.get("label") or ""),
                            pillar_key=str(p.get("key") or ""),
                            source=str(m.get("source") or ""),
                            numerator=float(m.get("numerator") or 0),
                            denominator=int(m.get("denominator") or 0),
                            score=m.get("score"),
                            evidence_coverage=float(m.get("evidence_coverage") or 0),
                            confidence=str(m.get("confidence") or "low"),
                            readiness=str(m.get("readiness") or ""),
                            limitations=tuple(m.get("limitations") or ()),
                            raw_counts=dict(m.get("raw_counts") or {}),
                        )
                    )
            out.append(
                PillarResult(
                    key=str(p.get("key") or ""),
                    label=str(p.get("label") or ""),
                    score=p.get("score"),
                    evidence_coverage=float(p.get("evidence_coverage") or 0),
                    confidence=str(p.get("confidence") or "low"),
                    metrics=metrics,
                    limitations=tuple(p.get("limitations") or ()),
                    status=str(p.get("status") or "partial"),
                )
            )
    return out


def _find_pillar(
    snapshot: ObservatorySnapshot | Mapping[str, Any],
    pillar_key: str,
) -> PillarResult | None:
    for p in _pillars_from_snapshot(snapshot):
        if p.key == pillar_key:
            return p
    return None


def _metrics_by_key(pillar: PillarResult) -> dict[str, MetricResult]:
    return {m.key: m for m in pillar.metrics}


def _pillar_score_headline(score: float | None) -> str:
    if score is None:
        return "Not enough scored evidence yet."
    s = float(score)
    if s < 0.25:
        return "Early-stage pillar signal."
    if s < 0.50:
        return "Foundational evidence exists, but improvement is needed."
    if s < 0.75:
        return "Developing pillar signal."
    return "Strong pillar signal."


def _pillar_base_meaning(score: float | None, pillar: PillarResult) -> str:
    if score is None:
        base = (
            "This pillar is visible as an evidence area, but current data cannot yet "
            "estimate performance reliably."
        )
    else:
        s = float(score)
        if s < 0.25:
            base = "Current evidence suggests an early-stage or weak position for this pillar."
        elif s < 0.50:
            base = "Foundational evidence exists, but consistency still needs improvement."
        elif s < 0.75:
            base = "Signals are developing; strengthen consistency before relying on the score."
        else:
            base = "Signals are relatively strong; still interpret with coverage and confidence."

    if pillar.key == "teaching_learning":
        base += (
            " Evidence streams include CDP, exam moderation, course audit, "
            "grade analysis, and advising — as operational signals, not individual judgment."
        )
    elif pillar.key in WEAK_PROXY_PILLAR_KEYS and pillar.status == "weakly_instrumented":
        base += " Current metrics may rely on partial or proxy evidence only."
    return base


def _pillar_evidence_note(coverage: float) -> str:
    c = float(coverage)
    if c < _COVERAGE_LOW:
        return "Evidence coverage is limited; start by improving data capture and workflow completion."
    if c < _COVERAGE_MID:
        return "Some evidence exists, but important gaps still limit interpretation."
    return "Evidence coverage is stronger, but limitations should still be reviewed."


def _pillar_confidence_phrase(confidence: str) -> str:
    c = (confidence or "low").strip().lower()
    if c == "high":
        return "Supported by stronger evidence, but still review context."
    if c in ("medium", "moderate", "med"):
        return "Useful for planning, but still check limitations."
    return "Treat this as a direction indicator, not a final judgment."


def _teaching_learning_pillar_signals(
    pillar: PillarResult,
    metrics: dict[str, MetricResult],
    priorities: list[str],
    actions: list[str],
) -> None:
    ai_metrics = {k: v for k, v in metrics.items() if k.startswith(CDP_AI_V3_PREFIX)}
    _, cdp_actions, cdp_priorities = _cdp_ai_interpretation(ai_metrics)
    priorities.extend(cdp_priorities)

    ca_metrics = {k: v for k, v in metrics.items() if k.startswith(COURSE_AUDIT_AI_PREFIX)}
    _, ca_actions, ca_priorities = _course_audit_ai_interpretation(ca_metrics)
    priorities.extend(ca_priorities)

    adv_metrics = {
        k: v
        for k, v in metrics.items()
        if k.startswith(ADVISING_EVIDENCE_PREFIX) and k not in ADVISING_EVIDENCE_EXCLUDED_KEYS
    }
    _, adv_actions, adv_priorities = _advising_evidence_interpretation(adv_metrics)
    priorities.extend(adv_priorities)

    if _metric_numerator(metrics.get("tl_cdp_ai_v3_clo_ga_nonpass_share") or {}) > 0:
        priorities.append("CLO/GA checklist gaps appear in reviewed CDPs.")
        actions.append("Strengthen weekly CLO/GA mapping.")
    if _metric_numerator(metrics.get("tl_cdp_ai_v3_practical_evidence_gap_share") or {}) > 0:
        priorities.append("Practical weekly evidence gaps appear in reviewed CDPs.")
        actions.append("Strengthen practical weekly evidence.")
    if _metric_numerator(metrics.get("tl_cdp_ai_v3_assessment_alignment_gap_share") or {}) > 0:
        priorities.append("Assessment alignment gaps appear in reviewed CDPs.")
        actions.append("Align weekly rows with the assessment plan.")

    creator = ai_metrics.get("tl_cdp_ai_v3_creator_review_coverage")
    approver = ai_metrics.get("tl_cdp_ai_v3_approver_review_coverage")
    creator_ratio = _metric_ratio(creator) if creator else None
    approver_ratio = _metric_ratio(approver) if approver else None

    if creator_ratio is not None and creator_ratio < _CDP_COVERAGE_LOW:
        actions.append("Increase structured CDP AI review coverage.")
    elif (
        creator_ratio is not None
        and creator_ratio >= _CDP_COVERAGE_HIGH
        and approver_ratio is not None
        and approver_ratio < _CDP_COVERAGE_HIGH
    ):
        actions.append("Strengthen approval-stage CDP AI review.")

    if any(
        _metric_numerator(ai_metrics.get(k) or {}) > 0
        for k in (
            "tl_cdp_ai_v3_critical_findings_share",
            "tl_cdp_ai_v3_approver_high_risk_share",
            "tl_cdp_ai_v3_high_creator_priority_share",
        )
    ):
        actions.append("Review high-risk CDPs before approval.")

    for a in cdp_actions:
        al = a.lower()
        if "focus next review cycle on clo/ga" in al and any(
            "strengthen weekly clo/ga" in x.lower() for x in actions
        ):
            continue
        if "align weekly rows" in al and any("assessment plan" in x.lower() for x in actions):
            continue
        if "practical evidence" in al and "focus next" in al and any(
            "practical weekly" in x.lower() for x in actions
        ):
            continue
        if a not in actions:
            actions.append(a)

    for a in ca_actions:
        if a not in actions:
            actions.append(a)

    for a in adv_actions:
        if a not in actions:
            actions.append(a)

    if pillar.status == "weakly_instrumented" and not actions:
        actions.append("Prioritize CDP completion, moderation, and grade-analysis evidence in this scope.")


def _research_pillar_signals(
    pillar: PillarResult,
    priorities: list[str],
    actions: list[str],
) -> None:
    if pillar.score is None or pillar.status in ("weakly_instrumented", "future_required", "not_instrumented"):
        priorities.append("Dedicated research evidence is not yet instrumented strongly in the platform.")
    actions.append(
        "Start capturing research outputs, grants, publications, student research, "
        "and funded projects in structured form."
    )
    actions.append("Avoid judging research strength from proxy evidence only.")


def _industry_pillar_signals(
    pillar: PillarResult,
    priorities: list[str],
    actions: list[str],
) -> None:
    if pillar.status == "weakly_instrumented" or pillar.score is None:
        priorities.append("Industry evidence is currently partial and may rely on certificate or activity proxies.")
    actions.append(
        "Capture industry engagement, workshops, partnerships, internships, "
        "advisory-board activity, and employability evidence in structured form."
    )


def _innovation_pillar_signals(
    pillar: PillarResult,
    priorities: list[str],
    actions: list[str],
) -> None:
    if pillar.status == "weakly_instrumented" or pillar.score is None:
        priorities.append("Innovation evidence is still emerging and needs stronger structured capture.")
    actions.append(
        "Capture competitions, hackathons, student innovation, prototypes, "
        "entrepreneurship activities, and innovation outcomes."
    )


def _recognition_pillar_signals(
    pillar: PillarResult,
    priorities: list[str],
    actions: list[str],
    metrics: dict[str, MetricResult],
) -> None:
    cert_metric = metrics.get("rec_cert_completed_share")
    if pillar.score is None or (cert_metric and cert_metric.denominator <= 0):
        priorities.append("Recognition evidence exists but may be incomplete or inconsistent.")
    elif pillar.score is not None and float(pillar.score) < 0.5:
        priorities.append("Recognition signals are present but still thin for this scope.")
    actions.append(
        "Improve structured recording of certificates, external recognition, events, "
        "speakers, awards, and outreach evidence."
    )


def _finalize_pillar_buckets(
    priorities: list[str],
    actions: list[str],
) -> tuple[list[str], list[str]]:
    # Priorities and actions dedupe within each bucket only — a priority theme
    # must not suppress a matching recommended action in the overlay.
    pri = _take_unique(priorities, set(), max_items=_MAX_PILLAR_PRIORITIES)
    act = _take_unique(actions, set(), max_items=_MAX_PILLAR_ACTIONS)
    return pri, act
