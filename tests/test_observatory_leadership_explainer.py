"""Phase AI-6C: deterministic Observatory leadership explanations."""

from __future__ import annotations

import json

from django.test import TestCase

from apps.observatory.services.leadership_explainer import (
    CAUTION_NOTE,
    build_pillar_leadership_explanations,
    explain_leadership_snapshot,
    explain_pillar_for_leadership,
)
from apps.observatory.services.measurement import MetricResult, ObservatorySnapshot, PillarResult


def _minimal_snapshot(
    *,
    overall_score: float | None = None,
    overall_coverage: float = 0.2,
    overall_confidence: str = "low",
    tl_metrics: list[MetricResult] | None = None,
) -> ObservatorySnapshot:
    tl = PillarResult(
        key="teaching_learning",
        label="Teaching & Learning Quality",
        score=0.5,
        evidence_coverage=0.4,
        confidence="medium",
        metrics=tl_metrics or [],
        limitations=(),
        status="partial",
    )
    weak = PillarResult(
        key="research_knowledge",
        label="Research",
        score=None,
        evidence_coverage=0.1,
        confidence="low",
        metrics=[],
        limitations=(),
        status="future_required",
    )
    return ObservatorySnapshot(
        snapshot_version="test",
        scope_label="Test",
        scope_type="UNIT",
        generated_at="2026-01-01T00:00:00+00:00",
        overall_score=overall_score,
        overall_evidence_coverage=overall_coverage,
        overall_confidence=overall_confidence,
        pillars=[tl, weak],
    )


def _cdp_metric(
    key: str,
    *,
    numerator: float,
    denominator: int,
) -> MetricResult:
    return MetricResult(
        key=key,
        label=key,
        pillar_key="teaching_learning",
        source="cdp_builder.CDPAIReviewJob",
        numerator=numerator,
        denominator=denominator,
        score=None,
        evidence_coverage=0.2,
        confidence="low",
        readiness="evidence_signal",
        limitations=(),
        raw_counts={},
    )


class LeadershipExplainerScoreTests(TestCase):
    def test_score_none_explanation(self):
        exp = explain_leadership_snapshot(_minimal_snapshot(overall_score=None))
        self.assertIn("not enough scored evidence", exp.score_explanation.lower())

    def test_low_score_band(self):
        exp = explain_leadership_snapshot(_minimal_snapshot(overall_score=0.1))
        self.assertIn("early-stage", exp.score_explanation.lower())

    def test_medium_score_band(self):
        exp = explain_leadership_snapshot(_minimal_snapshot(overall_score=0.4))
        self.assertIn("foundational", exp.score_explanation.lower())

    def test_developing_score_band(self):
        exp = explain_leadership_snapshot(_minimal_snapshot(overall_score=0.6))
        self.assertIn("developing", exp.score_explanation.lower())

    def test_strong_score_band(self):
        exp = explain_leadership_snapshot(_minimal_snapshot(overall_score=0.8))
        self.assertIn("strong", exp.score_explanation.lower())


class LeadershipExplainerCoverageConfidenceTests(TestCase):
    def test_low_evidence_coverage(self):
        exp = explain_leadership_snapshot(_minimal_snapshot(overall_coverage=0.15))
        self.assertIn("missing", exp.evidence_coverage_explanation.lower())

    def test_low_confidence(self):
        exp = explain_leadership_snapshot(_minimal_snapshot(overall_confidence="low"))
        self.assertIn("direction indicator", exp.confidence_explanation.lower())


class LeadershipExplainerCDPAITests(TestCase):
    def test_no_scoped_cdps_message(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_creator_review_coverage", numerator=0, denominator=0),
        ]
        exp = explain_leadership_snapshot(_minimal_snapshot(tl_metrics=metrics))
        self.assertTrue(any("no scoped cdps" in s.lower() for s in exp.cdp_ai_summary))

    def test_low_cdp_ai_coverage(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_creator_review_coverage", numerator=0, denominator=4),
            _cdp_metric("tl_cdp_ai_v3_approver_review_coverage", numerator=0, denominator=4),
        ]
        exp = explain_leadership_snapshot(_minimal_snapshot(tl_metrics=metrics))
        self.assertTrue(
            any("cdp ai review coverage is still developing" in s.lower() for s in exp.cdp_ai_summary)
        )
        self.assertIn("Increase structured CDP AI review coverage in this scope.", exp.recommended_actions)

    def test_high_risk_critical_signals(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_creator_review_coverage", numerator=2, denominator=2),
            _cdp_metric("tl_cdp_ai_v3_approver_review_coverage", numerator=2, denominator=2),
            _cdp_metric("tl_cdp_ai_v3_critical_findings_share", numerator=1, denominator=2),
        ]
        exp = explain_leadership_snapshot(_minimal_snapshot(tl_metrics=metrics))
        self.assertTrue(any("critical" in s.lower() for s in exp.priority_messages))
        self.assertIn("Review flagged CDPs before the next approval cycle.", exp.recommended_actions)
        self.assertNotIn(
            "Review the CDPs with high-priority or high-risk findings before approval.",
            exp.cdp_ai_summary,
        )

    def test_clo_ga_nonpass_signal(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_creator_review_coverage", numerator=1, denominator=1),
            _cdp_metric("tl_cdp_ai_v3_clo_ga_nonpass_share", numerator=1, denominator=1),
        ]
        exp = explain_leadership_snapshot(_minimal_snapshot(tl_metrics=metrics))
        self.assertTrue(any("clo" in s.lower() and "ga" in s.lower() for s in exp.cdp_ai_summary))

    def test_practical_evidence_gap(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_any_review_coverage", numerator=1, denominator=1),
            _cdp_metric("tl_cdp_ai_v3_practical_evidence_gap_share", numerator=1, denominator=1),
        ]
        exp = explain_leadership_snapshot(_minimal_snapshot(tl_metrics=metrics))
        self.assertTrue(any("practical" in s.lower() for s in exp.cdp_ai_summary))

    def test_assessment_alignment_gap(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_any_review_coverage", numerator=1, denominator=1),
            _cdp_metric("tl_cdp_ai_v3_assessment_alignment_gap_share", numerator=1, denominator=1),
        ]
        exp = explain_leadership_snapshot(_minimal_snapshot(tl_metrics=metrics))
        self.assertTrue(any("assessment" in s.lower() for s in exp.cdp_ai_summary))

    def test_no_staff_or_diagnostic_content(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_creator_review_coverage", numerator=1, denominator=1),
        ]
        snap = _minimal_snapshot(tl_metrics=metrics)
        exp = explain_leadership_snapshot(snap)
        blob = json.dumps(exp.to_jsonable()).lower()
        for banned in (
            "requested_by",
            "admin_diagnostic",
            "staffprofile",
            "full_review_text",
            "@",
        ):
            self.assertNotIn(banned, blob)

    def test_caution_note_always_present(self):
        exp = explain_leadership_snapshot(_minimal_snapshot())
        self.assertEqual(exp.caution_note, CAUTION_NOTE)

    def test_jsonable_snapshot_input(self):
        snap = _minimal_snapshot(overall_score=0.35)
        exp = explain_leadership_snapshot(snap.to_jsonable())
        self.assertIn("foundational", exp.score_explanation.lower())

    def test_buckets_capped_and_not_duplicated_across_sections(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_creator_review_coverage", numerator=1, denominator=3),
            _cdp_metric("tl_cdp_ai_v3_approver_review_coverage", numerator=0, denominator=3),
            _cdp_metric("tl_cdp_ai_v3_critical_findings_share", numerator=1, denominator=2),
            _cdp_metric("tl_cdp_ai_v3_high_creator_priority_share", numerator=1, denominator=2),
            _cdp_metric("tl_cdp_ai_v3_clo_ga_nonpass_share", numerator=1, denominator=2),
            _cdp_metric("tl_cdp_ai_v3_practical_evidence_gap_share", numerator=1, denominator=2),
            _cdp_metric("tl_cdp_ai_v3_return_recommended_share", numerator=1, denominator=2),
        ]
        exp = explain_leadership_snapshot(_minimal_snapshot(tl_metrics=metrics))
        self.assertLessEqual(len(exp.priority_messages), 3)
        self.assertLessEqual(len(exp.cdp_ai_summary), 3)
        self.assertLessEqual(len(exp.recommended_actions), 4)
        combined = list(exp.priority_messages) + list(exp.cdp_ai_summary) + list(exp.recommended_actions)
        self.assertEqual(len(combined), len(set(combined)))


def _tl_pillar(
    *,
    score: float | None = None,
    coverage: float = 0.2,
    confidence: str = "low",
    status: str = "weakly_instrumented",
    metrics: list[MetricResult] | None = None,
) -> PillarResult:
    return PillarResult(
        key="teaching_learning",
        label="Teaching & Learning Quality",
        score=score,
        evidence_coverage=coverage,
        confidence=confidence,
        metrics=metrics or [],
        limitations=(),
        status=status,
    )


def _pillar_snapshot(*pillars: PillarResult) -> ObservatorySnapshot:
    return ObservatorySnapshot(
        snapshot_version="test",
        scope_label="Test",
        scope_type="UNIT",
        generated_at="2026-01-01T00:00:00+00:00",
        overall_score=None,
        overall_evidence_coverage=0.2,
        overall_confidence="low",
        pillars=list(pillars),
    )


class PillarLeadershipExplainerTests(TestCase):
    def test_tl_clo_ga_signal(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_creator_review_coverage", numerator=1, denominator=1),
            _cdp_metric("tl_cdp_ai_v3_clo_ga_nonpass_share", numerator=1, denominator=1),
        ]
        exp = explain_pillar_for_leadership(
            _pillar_snapshot(_tl_pillar(metrics=metrics)),
            "teaching_learning",
        )
        blob = " ".join(exp.priority_signals + exp.recommended_actions).lower()
        self.assertIn("clo", blob)
        self.assertIn("ga", blob)
        self.assertTrue(any("clo/ga" in a.lower() for a in exp.recommended_actions))

    def test_tl_practical_gap(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_any_review_coverage", numerator=1, denominator=1),
            _cdp_metric("tl_cdp_ai_v3_practical_evidence_gap_share", numerator=1, denominator=1),
        ]
        exp = explain_pillar_for_leadership(
            _pillar_snapshot(_tl_pillar(metrics=metrics)),
            "teaching_learning",
        )
        self.assertTrue(any("practical" in s.lower() for s in exp.priority_signals + exp.recommended_actions))

    def test_tl_assessment_gap(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_any_review_coverage", numerator=1, denominator=1),
            _cdp_metric("tl_cdp_ai_v3_assessment_alignment_gap_share", numerator=1, denominator=1),
        ]
        exp = explain_pillar_for_leadership(
            _pillar_snapshot(_tl_pillar(metrics=metrics)),
            "teaching_learning",
        )
        self.assertTrue(any("assessment" in s.lower() for s in exp.priority_signals + exp.recommended_actions))

    def test_research_weak_instrumentation(self):
        p = PillarResult(
            key="research_knowledge",
            label="Research",
            score=None,
            evidence_coverage=0.1,
            confidence="low",
            metrics=[],
            limitations=(),
            status="weakly_instrumented",
        )
        exp = explain_pillar_for_leadership(_pillar_snapshot(p), "research_knowledge")
        self.assertIn("not enough scored evidence", exp.headline.lower())
        self.assertTrue(
            any("not yet instrumented" in s.lower() for s in exp.priority_signals)
        )
        self.assertTrue(any("proxy" in a.lower() for a in exp.recommended_actions))

    def test_industry_structured_capture(self):
        p = PillarResult(
            key="industry_employability",
            label="Industry",
            score=None,
            evidence_coverage=0.08,
            confidence="low",
            metrics=[],
            limitations=(),
            status="weakly_instrumented",
        )
        exp = explain_pillar_for_leadership(_pillar_snapshot(p), "industry_employability")
        self.assertTrue(any("industry" in a.lower() for a in exp.recommended_actions))

    def test_innovation_structured_capture(self):
        p = PillarResult(
            key="innovation_entrepreneurship",
            label="Innovation",
            score=None,
            evidence_coverage=0.05,
            confidence="low",
            metrics=[],
            limitations=(),
            status="weakly_instrumented",
        )
        exp = explain_pillar_for_leadership(_pillar_snapshot(p), "innovation_entrepreneurship")
        self.assertTrue(any("innovation" in a.lower() or "hackathon" in a.lower() for a in exp.recommended_actions))

    def test_recognition_certificate_evidence(self):
        p = PillarResult(
            key="recognition_visibility",
            label="Recognition",
            score=0.2,
            evidence_coverage=0.15,
            confidence="low",
            metrics=[
                MetricResult(
                    key="rec_cert_completed_share",
                    label="Certs",
                    pillar_key="recognition_visibility",
                    source="certificates",
                    numerator=0,
                    denominator=0,
                    score=None,
                    evidence_coverage=0.0,
                    confidence="low",
                    readiness="partial_proxy",
                )
            ],
            limitations=(),
            status="weakly_instrumented",
        )
        exp = explain_pillar_for_leadership(_pillar_snapshot(p), "recognition_visibility")
        self.assertTrue(
            any("recognition" in s.lower() or "certificate" in s.lower() for s in exp.priority_signals)
        )
        self.assertTrue(any("certificate" in a.lower() for a in exp.recommended_actions))

    def test_pillar_caps(self):
        metrics = [
            _cdp_metric("tl_cdp_ai_v3_creator_review_coverage", numerator=0, denominator=5),
            _cdp_metric("tl_cdp_ai_v3_critical_findings_share", numerator=1, denominator=2),
            _cdp_metric("tl_cdp_ai_v3_approver_high_risk_share", numerator=1, denominator=2),
            _cdp_metric("tl_cdp_ai_v3_high_creator_priority_share", numerator=1, denominator=2),
            _cdp_metric("tl_cdp_ai_v3_clo_ga_nonpass_share", numerator=1, denominator=2),
            _cdp_metric("tl_cdp_ai_v3_practical_evidence_gap_share", numerator=1, denominator=2),
        ]
        exp = explain_pillar_for_leadership(
            _pillar_snapshot(_tl_pillar(metrics=metrics)),
            "teaching_learning",
        )
        self.assertLessEqual(len(exp.priority_signals), 3)
        self.assertLessEqual(len(exp.recommended_actions), 4)

    def test_build_all_pillars(self):
        pillars = explain_pillar_for_leadership(
            _minimal_snapshot(tl_metrics=[_cdp_metric("tl_cdp_ai_v3_creator_review_coverage", numerator=0, denominator=1)]),
            "teaching_learning",
        )
        all_exp = build_pillar_leadership_explanations(
            _minimal_snapshot(tl_metrics=[_cdp_metric("tl_cdp_ai_v3_creator_review_coverage", numerator=0, denominator=1)])
        )
        self.assertEqual(len(all_exp), 2)
        self.assertIn("teaching_learning", all_exp)
        self.assertIsNotNone(pillars.headline)
