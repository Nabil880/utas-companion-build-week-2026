"""Phase AI-6B: CDP AI v3 evidence extractor for Observatory."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.leadership_course_scope import LeadershipCourseScope, LeadershipScopeType
from apps.catalog.models import Course
from apps.cdp_builder.ai_review_v3_schema import BUNDLE_VERSION
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument
from apps.observatory.services.cdp_ai_evidence import (
    build_evidence_summary,
    is_v3_bundle,
    latest_completed_v3_jobs_for_documents,
    records_for_course_codes,
)
from apps.observatory.services.measurement import build_observatory_snapshot
from apps.observatory.services.registry import get_pillar_by_key
from tests.cdp_ai_v3_fixtures import approver_review_v3_ok, creator_review_v3_ok

User = get_user_model()


def _bundle(*, purpose: str, synthesis: dict) -> dict:
    return {
        "schema_version": BUNDLE_VERSION,
        "purpose": purpose,
        "course_code": "NET101",
        "course_title": "Networks",
        "model_used": "gpt-test",
        "stages": {
            "theory_evidence": {"schema_version": "cdp_ai_theory_row_evidence_v1", "row_reviews": []},
            "practical_evidence": {"schema_version": "cdp_ai_practical_row_evidence_v1", "row_reviews": []},
            "assessment_alignment": {"schema_version": "cdp_ai_assessment_alignment_v1"},
            "resource_suitability": {"schema_version": "cdp_ai_resource_suitability_v1"},
            "synthesis": synthesis,
        },
    }


class ObservatoryCDPAIEvidenceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="obs_cdp_ai", email="o@e.com", password="pw")
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="NET101",
            course_title="Networks",
            semester="Spring",
            academic_year="2025-26",
            status="SUBMITTED",
            data={},
        )
        self.other = CDPDocument.objects.create(
            owner=self.user,
            course_code="OTHER999",
            course_title="Other",
            semester="Spring",
            academic_year="2025-26",
            status="DRAFT",
            data={},
        )

    def _job(self, *, purpose: str, synthesis: dict, status: str = "COMPLETED", doc=None):
        return CDPAIReviewJob.objects.create(
            cdp_document=doc or self.doc,
            requested_by=self.user,
            purpose=purpose,
            status=status,
            output_json=_bundle(purpose=purpose, synthesis=synthesis),
            full_review_text="text",
        )

    def test_is_v3_bundle(self):
        self.assertTrue(is_v3_bundle(_bundle(purpose="OWNER_REVIEW", synthesis=creator_review_v3_ok())))
        self.assertFalse(is_v3_bundle({}))
        self.assertFalse(is_v3_bundle({"schema_version": "legacy"}))

    def test_extractor_includes_completed_creator_job(self):
        self._job(purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW, synthesis=creator_review_v3_ok())
        summary = build_evidence_summary(CDPDocument.objects.filter(pk=self.doc.pk))
        self.assertEqual(summary.creator_coverage, 1)

    def test_extractor_includes_completed_approver_job(self):
        syn = approver_review_v3_ok()
        self._job(purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW, synthesis=syn)
        summary = build_evidence_summary(CDPDocument.objects.filter(pk=self.doc.pk))
        self.assertEqual(summary.approver_coverage, 1)

    def test_extractor_ignores_non_completed_jobs(self):
        self._job(
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            synthesis=creator_review_v3_ok(),
            status=CDPAIReviewJob.Status.FAILED,
        )
        self._job(
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            synthesis=creator_review_v3_ok(),
            status=CDPAIReviewJob.Status.QUEUED,
        )
        summary = build_evidence_summary(CDPDocument.objects.filter(pk=self.doc.pk))
        self.assertEqual(summary.creator_coverage, 0)

    def test_extractor_ignores_legacy_output_json(self):
        CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json={"schema_version": "legacy_plain"},
            full_review_text="old",
        )
        summary = build_evidence_summary(CDPDocument.objects.filter(pk=self.doc.pk))
        self.assertEqual(summary.creator_coverage, 0)

    def test_latest_job_per_cdp_and_purpose(self):
        old = self._job(purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW, synthesis=creator_review_v3_ok())
        syn_high = dict(creator_review_v3_ok())
        syn_high["improvement_priority"] = "high"
        new = self._job(purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW, synthesis=syn_high)
        latest = latest_completed_v3_jobs_for_documents([self.doc.pk])
        self.assertEqual(latest[(self.doc.pk, CDPAIReviewJob.Purpose.OWNER_REVIEW)].pk, new.pk)
        self.assertNotEqual(old.pk, new.pk)
        rec = build_evidence_summary(CDPDocument.objects.filter(pk=self.doc.pk)).records[0]
        self.assertTrue(rec.creator_high_priority)

    def test_high_creator_priority_and_approver_risk(self):
        csyn = dict(creator_review_v3_ok())
        csyn["improvement_priority"] = "high"
        self._job(purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW, synthesis=csyn)
        asyn = dict(approver_review_v3_ok())
        asyn["approval_risk_level"] = "high"
        self._job(purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW, synthesis=asyn)
        summary = build_evidence_summary(CDPDocument.objects.filter(pk=self.doc.pk))
        self.assertEqual(summary.high_creator_priority, 1)
        self.assertEqual(summary.approver_high_risk, 1)

    def test_return_recommended_and_critical_findings(self):
        asyn = dict(approver_review_v3_ok())
        asyn["approval_recommendation"] = "RETURN_FOR_REVISION"
        asyn["critical_findings"] = [
            {
                "area": "clo_coverage",
                "issue": "Gap",
                "evidence": "Week 2",
                "required_fix": "Fix",
            }
        ]
        self._job(purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW, synthesis=asyn)
        summary = build_evidence_summary(CDPDocument.objects.filter(pk=self.doc.pk))
        self.assertEqual(summary.return_recommended, 1)
        self.assertEqual(summary.critical_findings, 1)

    def test_clo_ga_nonpass_from_checklist(self):
        csyn = dict(creator_review_v3_ok())
        csyn["checklist"]["clo_coverage_clarity"] = "fail"
        self._job(purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW, synthesis=csyn)
        rec = build_evidence_summary(CDPDocument.objects.filter(pk=self.doc.pk)).records[0]
        self.assertTrue(rec.creator_clo_ga_nonpass)

    def test_practical_and_assessment_and_resource_gaps(self):
        csyn = dict(creator_review_v3_ok())
        csyn["checklist"]["practical_weekly_plan_coherence"] = "partial"
        csyn["checklist"]["methods_activities_assessment_alignment"] = "fail"
        csyn["checklist"]["reference_resource_suitability"] = "partial"
        self._job(purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW, synthesis=csyn)
        rec = build_evidence_summary(CDPDocument.objects.filter(pk=self.doc.pk)).records[0]
        self.assertTrue(rec.creator_practical_gap)
        self.assertTrue(rec.creator_assessment_gap)
        self.assertTrue(rec.creator_resource_gap)

    def test_scopes_by_course_code(self):
        self._job(purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW, synthesis=creator_review_v3_ok())
        recs = records_for_course_codes({"NET101"})
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0].course_code, "NET101")
        self.assertEqual(len(records_for_course_codes({"OTHER999"})), 1)
        self.assertFalse(records_for_course_codes({"OTHER999"})[0].has_creator_v3)

    def test_summary_json_has_no_admin_diagnostics(self):
        self._job(purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW, synthesis=creator_review_v3_ok())
        summary = build_evidence_summary(CDPDocument.objects.filter(pk=self.doc.pk))
        blob = json.dumps(
            {
                "coverage": summary.creator_coverage,
                "records": [r.cdp_document_id for r in summary.records],
            }
        )
        self.assertNotIn("admin_diagnostic", blob)
        self.assertNotIn("requested_by", blob)


def _unit_scope_one_course(c: Course) -> LeadershipCourseScope:
    return LeadershipCourseScope(
        scope_type=LeadershipScopeType.UNIT,
        branch=UtasBranch.MUSCAT,
        department=None,
        unit=c.unit,
        specialization=None,
        display_label=f"Unit · {c.unit}",
        warnings=tuple(),
        confidence="high",
        course_ids=(c.pk,),
        course_codes=(c.code,),
    )


WEAK_PILLAR_KEYS = (
    "research_knowledge",
    "industry_employability",
    "innovation_entrepreneurship",
)


def _tl_pillar(snapshot):
    return next(p for p in snapshot.pillars if p.key == "teaching_learning")


def _cdp_ai_v3_metrics(pillar):
    return [m for m in pillar.metrics if m.key.startswith("tl_cdp_ai_v3_")]


class ObservatoryCDPAIEvidenceSignalScoringRegressionTests(TestCase):
    """AI-6B.1: evidence_signal rows must not inflate TL or overall performance."""

    def test_cdp_ai_evidence_signal_does_not_inflate_performance_scores(self):
        user = User.objects.create_user(username="obs_ai_score", email="s@e.com", password="pw")
        course = Course.objects.create(
            code="SCORE101",
            title="Score guard course",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        scope = _unit_scope_one_course(course)
        doc = CDPDocument.objects.create(
            owner=user,
            course_code=course.code,
            course_title=course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            data={},
        )

        snap_before = build_observatory_snapshot(scope)
        tl_before = _tl_pillar(snap_before)
        ai_before = {m.key: m for m in _cdp_ai_v3_metrics(tl_before)}
        self.assertGreater(len(ai_before), 0)
        for m in ai_before.values():
            self.assertEqual(m.readiness, "evidence_signal")
            self.assertIsNone(m.score)
        self.assertEqual(ai_before["tl_cdp_ai_v3_creator_review_coverage"].numerator, 0.0)
        self.assertEqual(ai_before["tl_cdp_ai_v3_approver_review_coverage"].numerator, 0.0)
        self.assertEqual(ai_before["tl_cdp_ai_v3_any_review_coverage"].numerator, 0.0)

        cdp_share = next(m for m in tl_before.metrics if m.key == "tl_cdp_approved_share")
        self.assertEqual(cdp_share.denominator, 1)
        self.assertIsNotNone(cdp_share.score)
        tl_score_before = tl_before.score
        overall_before = snap_before.overall_score

        weak_before = {
            k: next(p for p in snap_before.pillars if p.key == k).score for k in WEAK_PILLAR_KEYS
        }

        CDPAIReviewJob.objects.create(
            cdp_document=doc,
            requested_by=user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json=_bundle(purpose="OWNER_REVIEW", synthesis=creator_review_v3_ok()),
            full_review_text="creator",
        )
        CDPAIReviewJob.objects.create(
            cdp_document=doc,
            requested_by=user,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json=_bundle(purpose="APPROVAL_REVIEW", synthesis=approver_review_v3_ok()),
            full_review_text="approver",
        )

        snap_after = build_observatory_snapshot(scope)
        tl_after = _tl_pillar(snap_after)
        ai_after = {m.key: m for m in _cdp_ai_v3_metrics(tl_after)}
        self.assertEqual(set(ai_after), set(ai_before))
        for m in ai_after.values():
            with self.subTest(metric=m.key):
                self.assertEqual(m.readiness, "evidence_signal")
                self.assertIsNone(m.score)
        self.assertEqual(ai_after["tl_cdp_ai_v3_creator_review_coverage"].numerator, 1.0)
        self.assertEqual(ai_after["tl_cdp_ai_v3_approver_review_coverage"].numerator, 1.0)
        self.assertEqual(ai_after["tl_cdp_ai_v3_any_review_coverage"].numerator, 1.0)
        self.assertEqual(ai_after["tl_cdp_ai_v3_both_reviews_coverage"].numerator, 1.0)

        self.assertEqual(tl_after.score, tl_score_before)
        self.assertEqual(snap_after.overall_score, overall_before)
        weak_after = {
            k: next(p for p in snap_after.pillars if p.key == k).score for k in WEAK_PILLAR_KEYS
        }
        self.assertEqual(weak_after, weak_before)

        if tl_score_before is not None and tl_after.score is not None:
            self.assertLessEqual(tl_after.score, tl_score_before)
        if overall_before is not None and snap_after.overall_score is not None:
            self.assertLessEqual(snap_after.overall_score, overall_before)


class ObservatoryCDPAIMeasurementIntegrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="obs_meas", email="m@e.com", password="pw")
        self.course = Course.objects.create(
            code="MEAS101",
            title="Meas",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            data={},
        )
        CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json=_bundle(purpose="OWNER_REVIEW", synthesis=creator_review_v3_ok()),
            full_review_text="x",
        )
        self.scope = _unit_scope_one_course(self.course)

    def test_cdp_ai_metrics_on_teaching_learning_pillar(self):
        snap = build_observatory_snapshot(self.scope)
        tl = next(p for p in snap.pillars if p.key == "teaching_learning")
        keys = {m.key for m in tl.metrics}
        self.assertIn("tl_cdp_ai_v3_creator_review_coverage", keys)
        self.assertIn("tl_cdp_ai_v3_any_review_coverage", keys)
        m = next(m for m in tl.metrics if m.key == "tl_cdp_ai_v3_creator_review_coverage")
        self.assertIsNone(m.score)
        self.assertEqual(m.readiness, "evidence_signal")
        self.assertEqual(m.denominator, 1)
        self.assertEqual(m.numerator, 1.0)

    def test_weak_pillars_unaffected_cdp_ai_keys(self):
        pdef = get_pillar_by_key("recognition_visibility")
        self.assertIsNotNone(pdef)
        assert pdef is not None
        self.assertNotIn("tl_cdp_ai_v3_creator_review_coverage", pdef.metric_keys)

    def test_snapshot_serializable(self):
        snap = build_observatory_snapshot(self.scope)
        json.dumps(snap.to_jsonable())
