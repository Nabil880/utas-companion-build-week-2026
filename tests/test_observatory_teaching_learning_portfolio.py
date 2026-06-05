"""Phase AI-8C: Teaching & Learning evidence portfolio readout."""

from __future__ import annotations

import json

from django.test import TestCase

from apps.observatory.services.measurement import MetricResult, ObservatorySnapshot, PillarResult
from apps.observatory.services.teaching_learning_portfolio import (
    STATUS_MISSING,
    build_teaching_learning_portfolio,
)


def _metric(
    key: str,
    *,
    numerator: float,
    denominator: int,
    readiness: str = "evidence_signal",
) -> MetricResult:
    return MetricResult(
        key=key,
        label=key,
        pillar_key="teaching_learning",
        source="test",
        numerator=numerator,
        denominator=denominator,
        score=None,
        evidence_coverage=0.2,
        confidence="low",
        readiness=readiness,
        limitations=(),
        raw_counts={},
    )


def _snapshot(*, tl_metrics: list[MetricResult]) -> ObservatorySnapshot:
    return ObservatorySnapshot(
        snapshot_version="test",
        scope_label="Test",
        scope_type="UNIT",
        generated_at="2026-01-01T00:00:00+00:00",
        overall_score=0.5,
        overall_evidence_coverage=0.4,
        overall_confidence="medium",
        pillars=[
            PillarResult(
                key="teaching_learning",
                label="Teaching & Learning Quality",
                score=0.5,
                evidence_coverage=0.4,
                confidence="medium",
                metrics=tl_metrics,
                limitations=(),
                status="partial",
            ),
        ],
    )


class TeachingLearningPortfolioBuildTests(TestCase):
    def test_builds_from_snapshot_object(self):
        snap = _snapshot(
            tl_metrics=[
                _metric("tl_cdp_ai_v3_creator_review_coverage", numerator=2, denominator=4),
            ],
        )
        portfolio = build_teaching_learning_portfolio(snap)
        self.assertEqual(portfolio.title, "Teaching & Learning evidence portfolio")
        self.assertEqual(len(portfolio.sections), 3)
        self.assertEqual(portfolio.planning_quality.key, "planning_quality")

    def test_builds_from_snapshot_dict(self):
        snap = _snapshot(
            tl_metrics=[
                _metric("tl_course_audit_ai_completed_share", numerator=1, denominator=2),
            ],
        )
        portfolio = build_teaching_learning_portfolio(snap.to_jsonable())
        self.assertEqual(portfolio.material_delivery_quality.title, "Material delivery quality")


class TeachingLearningPortfolioCdpTests(TestCase):
    def test_cdp_metrics_produce_planning_priority_and_actions(self):
        snap = _snapshot(
            tl_metrics=[
                _metric("tl_cdp_ai_v3_creator_review_coverage", numerator=1, denominator=4),
                _metric("tl_cdp_ai_v3_approver_review_coverage", numerator=1, denominator=4),
                _metric("tl_cdp_ai_v3_clo_ga_nonpass_share", numerator=1, denominator=4),
                _metric("tl_cdp_ai_v3_critical_findings_share", numerator=1, denominator=4),
            ],
        )
        section = build_teaching_learning_portfolio(snap).planning_quality
        joined = " ".join(section.priority_points + section.recommended_actions).lower()
        self.assertIn("cdp", joined)
        self.assertIn("clo/ga", joined)
        self.assertTrue(
            any("structured cdp ai" in a.lower() for a in section.recommended_actions)
            or any("clo/ga" in a.lower() for a in section.recommended_actions)
        )
        self.assertLessEqual(len(section.priority_points), 3)
        self.assertLessEqual(len(section.recommended_actions), 3)


class TeachingLearningPortfolioCourseAuditTests(TestCase):
    def test_course_audit_metrics_produce_material_delivery_copy(self):
        snap = _snapshot(
            tl_metrics=[
                _metric("tl_course_audit_ai_completed_share", numerator=2, denominator=3),
                _metric("tl_course_audit_ai_pc_coverage_below_share", numerator=1, denominator=3),
                _metric("tl_course_audit_ai_cc_caption_gap_share", numerator=1, denominator=3),
            ],
        )
        section = build_teaching_learning_portfolio(snap).material_delivery_quality
        joined = " ".join(
            [section.evidence_line]
            + list(section.priority_points)
            + list(section.recommended_actions)
        ).lower()
        self.assertIn("handout", joined)
        self.assertTrue(
            any("coverage" in p.lower() for p in section.priority_points)
            or any("caption" in p.lower() for p in section.priority_points)
        )
        self.assertLessEqual(len(section.priority_points), 3)
        self.assertLessEqual(len(section.recommended_actions), 3)


class TeachingLearningPortfolioAdvisingTests(TestCase):
    def test_advising_metrics_produce_student_support_copy(self):
        snap = _snapshot(
            tl_metrics=[
                _metric("tl_advising_profiles_covered_share", numerator=4, denominator=4),
                _metric("tl_advising_ai_completed_share", numerator=1, denominator=4),
                _metric("tl_advising_probation_risk_share", numerator=1, denominator=4),
                _metric("tl_advising_missing_timetable_share", numerator=1, denominator=4),
            ],
        )
        section = build_teaching_learning_portfolio(snap).student_support_risk
        joined = " ".join(
            [section.evidence_line]
            + list(section.priority_points)
            + list(section.recommended_actions)
        ).lower()
        self.assertIn("advising", joined)
        self.assertIn("probation", joined)
        self.assertIn("timetable", joined)
        self.assertNotIn("inactive", joined)
        self.assertLessEqual(len(section.priority_points), 3)
        self.assertLessEqual(len(section.recommended_actions), 3)

    def test_missing_timetable_wording_is_neutral(self):
        snap = _snapshot(
            tl_metrics=[
                _metric("tl_advising_profiles_covered_share", numerator=2, denominator=2),
                _metric("tl_advising_missing_timetable_share", numerator=1, denominator=2),
            ],
        )
        section = build_teaching_learning_portfolio(snap).student_support_risk
        timetable_actions = [
            a for a in section.recommended_actions if "timetable" in a.lower()
        ]
        self.assertTrue(timetable_actions)
        self.assertIn("not treat this as inactivity", timetable_actions[0].lower())


class TeachingLearningPortfolioPrivacyTests(TestCase):
    def test_no_pii_or_raw_ai_fields_in_portfolio_output(self):
        snap = _snapshot(
            tl_metrics=[
                _metric("tl_advising_profiles_covered_share", numerator=1, denominator=1),
                _metric("tl_advising_any_academic_risk_share", numerator=1, denominator=1),
            ],
        )
        payload = json.dumps(build_teaching_learning_portfolio(snap).to_jsonable())
        self.assertNotIn("12J8001", payload)
        self.assertNotIn("student_name", payload)
        self.assertNotIn("transcript", payload.lower())
        self.assertNotIn("content_json", payload)
        self.assertNotIn("admin_diagnostic", payload)

    def test_empty_scope_sections_use_not_enough_data(self):
        snap = _snapshot(tl_metrics=[])
        portfolio = build_teaching_learning_portfolio(snap)
        for section in portfolio.sections:
            self.assertEqual(section.status_label, STATUS_MISSING)
