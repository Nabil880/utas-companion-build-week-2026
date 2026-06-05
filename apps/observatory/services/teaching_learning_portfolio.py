"""
Teaching & Learning evidence portfolio readout (Phase AI-8C).

Deterministic, privacy-safe grouping of CDP AI, Course Audit AI, and advising
aggregate evidence signals for leadership display. No OpenAI, no scoring changes.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping

from apps.observatory.services.leadership_explainer import (
    ADVISING_EVIDENCE_EXCLUDED_KEYS,
    ADVISING_EVIDENCE_PREFIX,
    CDP_AI_V3_PREFIX,
    COURSE_AUDIT_AI_PREFIX,
    _cdp_denominator_total,
    _metric_denominator,
    _metric_numerator,
    _metric_ratio,
    _tl_metrics_from_json_pillars,
    _tl_metrics_from_pillars,
)
from apps.observatory.services.measurement import MetricResult, ObservatorySnapshot

_COVERAGE_LOW = 0.30
_CDP_COVERAGE_LOW = 0.50
_CDP_COVERAGE_HIGH = 0.50
_MAX_POINTS = 3
_MAX_ACTIONS = 3

STATUS_GOOD = "Good evidence"
STATUS_ATTENTION = "Needs attention"
STATUS_WEAK = "Weak evidence"
STATUS_MISSING = "Not enough data"


@dataclass(frozen=True)
class PortfolioSection:
    key: str
    title: str
    short_meaning: str
    status_label: str
    status_modifier: str
    evidence_line: str
    priority_points: tuple[str, ...] = ()
    recommended_actions: tuple[str, ...] = ()

    def to_jsonable(self) -> dict[str, Any]:
        d = asdict(self)
        d["priority_points"] = list(self.priority_points)
        d["recommended_actions"] = list(self.recommended_actions)
        return d


@dataclass(frozen=True)
class TeachingLearningPortfolio:
    title: str = "Teaching & Learning evidence portfolio"
    planning_quality: PortfolioSection | None = None
    material_delivery_quality: PortfolioSection | None = None
    student_support_risk: PortfolioSection | None = None

    @property
    def sections(self) -> tuple[PortfolioSection, ...]:
        out: list[PortfolioSection] = []
        for section in (
            self.planning_quality,
            self.material_delivery_quality,
            self.student_support_risk,
        ):
            if section is not None:
                out.append(section)
        return tuple(out)

    def to_jsonable(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "sections": [s.to_jsonable() for s in self.sections],
        }


def build_teaching_learning_portfolio(
    snapshot: ObservatorySnapshot | Mapping[str, Any],
) -> TeachingLearningPortfolio:
    """Build the three-part T&L evidence portfolio from a live snapshot or json dict."""
    if isinstance(snapshot, ObservatorySnapshot):
        metrics = _tl_metrics_from_pillars(snapshot.pillars)
    else:
        metrics = _tl_metrics_from_json_pillars(snapshot.get("pillars") or [])

    return TeachingLearningPortfolio(
        planning_quality=_build_planning_quality(metrics),
        material_delivery_quality=_build_material_delivery_quality(metrics),
        student_support_risk=_build_student_support_risk(metrics),
    )


def _take(items: list[str], *, max_items: int) -> tuple[str, ...]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        t = item.strip()
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t)
        if len(out) >= max_items:
            break
    return tuple(out)


def _status_modifier(label: str) -> str:
    return {
        STATUS_GOOD: "good",
        STATUS_ATTENTION: "attention",
        STATUS_WEAK: "weak",
        STATUS_MISSING: "missing",
    }.get(label, "missing")


def _build_planning_quality(
    metrics: dict[str, MetricResult] | dict[str, Mapping[str, Any]],
) -> PortfolioSection:
    title = "Planning quality"
    short_meaning = (
        "CDP quality, CLO/GA mapping, weekly plan realism, and assessment alignment "
        "from structured CDP AI reviews."
    )
    cdp = {k: v for k, v in metrics.items() if k.startswith(CDP_AI_V3_PREFIX)}
    creator = cdp.get("tl_cdp_ai_v3_creator_review_coverage")
    approver = cdp.get("tl_cdp_ai_v3_approver_review_coverage")
    both = cdp.get("tl_cdp_ai_v3_both_reviews_coverage")
    total = _cdp_denominator_total(metrics, creator=creator, approver=approver)

    priorities: list[str] = []
    actions: list[str] = []

    if total <= 0:
        return PortfolioSection(
            key="planning_quality",
            title=title,
            short_meaning=short_meaning,
            status_label=STATUS_MISSING,
            status_modifier=_status_modifier(STATUS_MISSING),
            evidence_line="No approved or submitted CDPs are in this scope yet.",
            recommended_actions=_take(
                ["Confirm course scope and CDP records for this constellation."],
                max_items=_MAX_ACTIONS,
            ),
        )

    creator_ratio = _metric_ratio(creator) if creator else None
    approver_ratio = _metric_ratio(approver) if approver else None
    both_ratio = _metric_ratio(both) if both else None

    critical = _metric_numerator(cdp.get("tl_cdp_ai_v3_critical_findings_share") or {}) > 0
    high_risk = _metric_numerator(cdp.get("tl_cdp_ai_v3_approver_high_risk_share") or {}) > 0
    high_priority = _metric_numerator(cdp.get("tl_cdp_ai_v3_high_creator_priority_share") or {}) > 0

    gap_bits: list[str] = []
    if _metric_numerator(cdp.get("tl_cdp_ai_v3_clo_ga_nonpass_share") or {}) > 0:
        gap_bits.append("CLO/GA mapping")
        priorities.append("Some reviewed CDPs show CLO/GA mapping gaps.")
    if _metric_numerator(cdp.get("tl_cdp_ai_v3_practical_evidence_gap_share") or {}) > 0:
        gap_bits.append("practical evidence")
        priorities.append("Some reviewed CDPs lack practical evidence alignment.")
    if _metric_numerator(cdp.get("tl_cdp_ai_v3_assessment_alignment_gap_share") or {}) > 0:
        gap_bits.append("assessment alignment")
        priorities.append("Some reviewed CDPs show assessment alignment gaps.")
    if _metric_numerator(cdp.get("tl_cdp_ai_v3_resource_suitability_gap_share") or {}) > 0:
        gap_bits.append("resource suitability")
        priorities.append("Some reviewed CDPs show resource suitability gaps.")

    if critical:
        priorities.append("Some reviewed CDPs have critical approver findings.")
    if high_risk:
        priorities.append("Some reviewed CDPs are flagged high risk before approval.")
    if high_priority:
        priorities.append("Some reviewed CDPs show high-priority weekly alignment issues.")

    low_coverage = creator_ratio is not None and creator_ratio < _CDP_COVERAGE_LOW
    strong_both = both_ratio is not None and both_ratio >= _CDP_COVERAGE_HIGH
    strong_stages = (
        creator_ratio is not None
        and approver_ratio is not None
        and creator_ratio >= _CDP_COVERAGE_HIGH
        and approver_ratio >= _CDP_COVERAGE_HIGH
    )

    if low_coverage:
        evidence_line = "CDP AI review coverage is still developing in this scope."
        actions.append("Run structured CDP AI reviews for more approved or submitted CDPs.")
    elif strong_both or strong_stages:
        evidence_line = "CDP planning evidence is strengthening across creator and approval stages."
    elif (
        creator_ratio is not None
        and creator_ratio >= _CDP_COVERAGE_HIGH
        and approver_ratio is not None
        and approver_ratio < _CDP_COVERAGE_HIGH
    ):
        evidence_line = "Creator-stage CDP AI review is ahead of approval-stage review."
        actions.append("Strengthen PC approval-stage CDP AI review.")
    else:
        evidence_line = "CDP AI planning evidence is available for part of this scope."

    if gap_bits or critical or high_risk or high_priority:
        actions.append(
            "Use CDP review findings to strengthen weekly CLO/GA and assessment alignment."
        )
    if _metric_numerator(cdp.get("tl_cdp_ai_v3_return_recommended_share") or {}) > 0:
        actions.append("Use returned CDPs as structured improvement loops, not punishment.")

    has_risk = critical or high_risk or high_priority or bool(gap_bits)
    if has_risk and (low_coverage or creator_ratio is None or creator_ratio < _COVERAGE_LOW):
        status_label = STATUS_WEAK
    elif has_risk or low_coverage:
        status_label = STATUS_ATTENTION
    elif strong_both or strong_stages:
        status_label = STATUS_GOOD
    else:
        status_label = STATUS_ATTENTION

    return PortfolioSection(
        key="planning_quality",
        title=title,
        short_meaning=short_meaning,
        status_label=status_label,
        status_modifier=_status_modifier(status_label),
        evidence_line=evidence_line,
        priority_points=_take(priorities, max_items=_MAX_POINTS),
        recommended_actions=_take(actions, max_items=_MAX_ACTIONS),
    )


def _build_material_delivery_quality(
    metrics: dict[str, MetricResult] | dict[str, Mapping[str, Any]],
) -> PortfolioSection:
    title = "Material delivery quality"
    short_meaning = (
        "Teaching material coverage, handout quality, and PC/CC audit findings "
        "from uploaded course materials."
    )
    ca = {k: v for k, v in metrics.items() if k.startswith(COURSE_AUDIT_AI_PREFIX)}
    completed = ca.get("tl_course_audit_ai_completed_share")
    denom = _metric_denominator(completed) if completed else 0

    priorities: list[str] = []
    actions: list[str] = []

    if denom <= 0:
        return PortfolioSection(
            key="material_delivery_quality",
            title=title,
            short_meaning=short_meaning,
            status_label=STATUS_MISSING,
            status_modifier=_status_modifier(STATUS_MISSING),
            evidence_line="Course Audit AI evidence is not yet available for scoped handout audits.",
            recommended_actions=_take(
                ["Increase AI-audited course material coverage when handouts are ready."],
                max_items=_MAX_ACTIONS,
            ),
        )

    completed_num = _metric_numerator(completed or {})
    if completed_num == 0:
        evidence_line = "Scoped handout audits exist, but AI-audited completion is still low."
        actions.append("Increase AI-audited course material coverage.")
        status_label = STATUS_WEAK
    elif _metric_numerator(ca.get("tl_course_audit_ai_any_major_gap_share") or {}) > 0:
        evidence_line = (
            "Course audit evidence suggests uploaded materials need stronger "
            "alignment with approved plans."
        )
        priorities.append("Some AI-audited handouts show major PC or CC checklist gaps.")
        status_label = STATUS_ATTENTION
    else:
        evidence_line = "Course Audit AI evidence is building for scoped teaching materials."
        status_label = STATUS_GOOD

    gap_bits: list[str] = []
    if _metric_numerator(ca.get("tl_course_audit_ai_pc_coverage_below_share") or {}) > 0:
        gap_bits.append("CLO coverage")
        priorities.append("Some handouts show CLO coverage below expectations.")
    if _metric_numerator(ca.get("tl_course_audit_ai_pc_innovation_below_share") or {}) > 0:
        gap_bits.append("innovative methods")
        priorities.append("Some handouts score below on innovative teaching methods.")
    if _metric_numerator(ca.get("tl_course_audit_ai_pc_sequence_below_share") or {}) > 0:
        gap_bits.append("logical sequence")
        priorities.append("Some handouts show weak logical sequence in PC review.")
    if _metric_numerator(ca.get("tl_course_audit_ai_cc_template_gap_share") or {}) > 0:
        gap_bits.append("template structure")
        priorities.append("Some handouts show CC template structure gaps.")
    if _metric_numerator(ca.get("tl_course_audit_ai_cc_outcomes_per_chapter_gap_share") or {}) > 0:
        gap_bits.append("chapter outcomes")
        priorities.append("Some handouts lack chapter-level outcomes alignment.")
    if _metric_numerator(ca.get("tl_course_audit_ai_cc_caption_gap_share") or {}) > 0:
        gap_bits.append("captions")
        priorities.append("Some handouts have caption or accessibility gaps.")
    if _metric_numerator(ca.get("tl_course_audit_ai_cc_references_gap_share") or {}) > 0:
        gap_bits.append("citations or references")
        priorities.append("Some handouts show citation or reference gaps.")

    if gap_bits:
        joined = ", ".join(gap_bits[:3])
        if len(gap_bits) > 3:
            joined += ", and related criteria"
        actions.append(
            f"Review handout audit rows marked Below or NO/PARTIAL, especially {joined}."
        )
        if status_label == STATUS_GOOD:
            status_label = STATUS_ATTENTION

    if _metric_numerator(ca.get("tl_course_audit_ai_any_major_gap_share") or {}) > 0:
        actions.append(
            "Use Course Audit findings to improve the next CDP and material preparation cycle."
        )

    if completed_num == 0 and not actions:
        actions.append("Increase AI-audited course material coverage.")

    return PortfolioSection(
        key="material_delivery_quality",
        title=title,
        short_meaning=short_meaning,
        status_label=status_label,
        status_modifier=_status_modifier(status_label),
        evidence_line=evidence_line,
        priority_points=_take(priorities, max_items=_MAX_POINTS),
        recommended_actions=_take(actions, max_items=_MAX_ACTIONS),
    )


def _build_student_support_risk(
    metrics: dict[str, MetricResult] | dict[str, Mapping[str, Any]],
) -> PortfolioSection:
    title = "Student support risk"
    short_meaning = (
        "Aggregate advising coverage and academic-risk follow-up signals — "
        "counts and shares only, not individual student records."
    )
    adv = {
        k: v
        for k, v in metrics.items()
        if k.startswith(ADVISING_EVIDENCE_PREFIX) and k not in ADVISING_EVIDENCE_EXCLUDED_KEYS
    }
    covered = adv.get("tl_advising_profiles_covered_share")
    denom = _metric_denominator(covered) if covered else 0

    priorities: list[str] = []
    actions: list[str] = []

    if denom <= 0:
        return PortfolioSection(
            key="student_support_risk",
            title=title,
            short_meaning=short_meaning,
            status_label=STATUS_MISSING,
            status_modifier=_status_modifier(STATUS_MISSING),
            evidence_line="No advising profiles are linked to this scope yet.",
            recommended_actions=_take(
                ["Build advising coverage in this scope before using risk signals."],
                max_items=_MAX_ACTIONS,
            ),
        )

    ai_completed_ratio = _metric_ratio(adv.get("tl_advising_ai_completed_share") or {})
    ai_failed = _metric_numerator(adv.get("tl_advising_ai_failed_share") or {}) > 0
    any_risk = _metric_numerator(adv.get("tl_advising_any_academic_risk_share") or {}) > 0
    missing_timetable = _metric_numerator(adv.get("tl_advising_missing_timetable_share") or {}) > 0

    if any_risk:
        evidence_line = (
            "Advising evidence suggests some students need closer academic follow-up."
        )
    elif ai_completed_ratio is not None and ai_completed_ratio >= _CDP_COVERAGE_HIGH:
        evidence_line = "Advising coverage and analysis are building in this scope."
    else:
        evidence_line = "Advising aggregate evidence is available for part of this scope."

    if ai_completed_ratio is not None and ai_completed_ratio < _CDP_COVERAGE_LOW:
        actions.append("Complete advising analysis coverage for scoped profiles.")
    if ai_failed:
        priorities.append("Some advising AI analyses did not complete successfully.")

    if _metric_numerator(adv.get("tl_advising_probation_risk_share") or {}) > 0:
        priorities.append("Probation or at-risk patterns appear in aggregate advising signals.")
    if _metric_numerator(adv.get("tl_advising_progression_warning_share") or {}) > 0:
        priorities.append("Progression or English warning patterns appear in advising signals.")
    if _metric_numerator(adv.get("tl_advising_study_duration_warning_share") or {}) > 0:
        priorities.append("Study-duration warning patterns appear in advising signals.")
    if _metric_numerator(adv.get("tl_advising_repeat_failure_risk_share") or {}) > 0:
        priorities.append("Repeated or failed course risk patterns appear in advising signals.")
    if _metric_numerator(adv.get("tl_advising_level_mixing_warning_share") or {}) > 0:
        priorities.append("Level-mixing warning patterns appear in advising signals.")

    if any(
        _metric_numerator(adv.get(k) or {}) > 0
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

    if missing_timetable:
        priorities.append("Some profiles lack current timetable registration evidence.")
        actions.append(
            "Confirm current registration manually where timetable evidence is missing; "
            "do not treat this as inactivity by itself."
        )

    if any_risk:
        actions.append(
            "Use advising signals to guide support planning; do not treat aggregate "
            "signals as individual academic judgment."
        )

    has_risk_signals = any_risk or bool(priorities)
    low_ai = ai_completed_ratio is not None and ai_completed_ratio < _CDP_COVERAGE_LOW
    if has_risk_signals and (low_ai or ai_failed):
        status_label = STATUS_WEAK
    elif has_risk_signals or low_ai or missing_timetable:
        status_label = STATUS_ATTENTION
    elif ai_completed_ratio is not None and ai_completed_ratio >= _CDP_COVERAGE_HIGH and not ai_failed:
        status_label = STATUS_GOOD
    else:
        status_label = STATUS_ATTENTION

    return PortfolioSection(
        key="student_support_risk",
        title=title,
        short_meaning=short_meaning,
        status_label=status_label,
        status_modifier=_status_modifier(status_label),
        evidence_line=evidence_line,
        priority_points=_take(priorities, max_items=_MAX_POINTS),
        recommended_actions=_take(actions, max_items=_MAX_ACTIONS),
    )
