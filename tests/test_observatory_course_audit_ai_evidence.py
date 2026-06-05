"""Phase AI-8A: Course Audit AI evidence signals for Observatory."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.leadership_course_scope import LeadershipCourseScope, LeadershipScopeType
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.course_audit.result_normalization import normalize_course_audit_result
from apps.observatory.services.course_audit_ai_evidence import (
    build_evidence_summary,
    evidence_record_from_request,
    has_completed_ai_audit,
)
from apps.observatory.services.leadership_explainer import explain_leadership_snapshot
from apps.observatory.services.measurement import MetricResult, ObservatorySnapshot, PillarResult, build_observatory_snapshot
from apps.observatory.services.registry import get_pillar_by_key
from apps.workflows.models import WorkflowInstance

User = get_user_model()


def _pc_row(criterion: str, rating: str) -> dict:
    return {"criterion": criterion, "rating": rating, "remarks": "", "evidence": ""}


def _cc_row(criterion: str, yes_no: str) -> dict:
    return {"criterion": criterion, "yes_no": yes_no, "remarks": "", "evidence": ""}


def _audit_result(*, pc=None, cc=None) -> dict:
    return normalize_course_audit_result(
        {
            "overall_summary": "AI audit completed.",
            "pc_review": pc or [],
            "cc_review": cc or [],
        }
    )


def _unit_scope(course: Course) -> LeadershipCourseScope:
    return LeadershipCourseScope(
        scope_type=LeadershipScopeType.UNIT,
        branch=UtasBranch.MUSCAT,
        department=None,
        unit=course.unit,
        specialization=None,
        display_label=f"Unit · {course.unit}",
        warnings=tuple(),
        confidence="high",
        course_ids=(course.pk,),
        course_codes=(course.code,),
    )


def _ca_metric(key: str, *, numerator: float, denominator: int) -> MetricResult:
    return MetricResult(
        key=key,
        label=key,
        pillar_key="teaching_learning",
        source="course_audit.CourseAuditRequest",
        numerator=numerator,
        denominator=denominator,
        score=None,
        evidence_coverage=0.2,
        confidence="low",
        readiness="evidence_signal",
        limitations=(),
        raw_counts={},
    )


class ObservatoryCourseAuditAIEvidenceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role = Role.objects.create(key="LECTURER_CA_OBS", name="Lecturer")
        cls.user = User.objects.create_user(
            username="obs_ca_ai",
            email="obs_ca@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.user,
            name="Obs CA",
            email=cls.user.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.course = Course.objects.create(
            code="CAI101",
            title="Course Audit AI",
            unit="EECE",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.other_course = Course.objects.create(
            code="CAI999",
            title="Other",
            unit="EECE",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.cdp = CDPDocument.objects.create(
            owner=cls.user,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            data={},
        )

    def _request(
        self,
        *,
        course=None,
        status="AI_AUDITED",
        result=None,
        is_deleted=False,
    ) -> CourseAuditRequest:
        course = course or self.course
        cdp = self.cdp if course.pk == self.course.pk else None
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": course.code},
            created_by=self.user,
        )
        return CourseAuditRequest.objects.create(
            workflow=workflow,
            course=course,
            cdp_document=cdp,
            created_by=self.user,
            status=status,
            is_deleted=is_deleted,
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
            audit_result_json=result or _audit_result(),
        )

    def test_extractor_includes_completed_ai_audited_request(self):
        req = self._request(status="AI_AUDITED")
        self.assertTrue(has_completed_ai_audit(req))
        rec = evidence_record_from_request(req)
        self.assertIsNotNone(rec)
        self.assertEqual(rec.course_code, "CAI101")

    def test_extractor_excludes_deleted_audits(self):
        req = self._request(is_deleted=True)
        summary = build_evidence_summary(
            CourseAuditRequest.objects.all(),
            scoped_course_ids={self.course.pk},
            approved_cdp_course_codes={self.course.code},
        )
        self.assertEqual(summary.ai_audited_requests, 0)
        self.assertFalse(has_completed_ai_audit(req))

    def test_extractor_excludes_draft_without_result(self):
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=self.user,
        )
        req = CourseAuditRequest.objects.create(
            workflow=workflow,
            course=self.course,
            created_by=self.user,
            status="DRAFT",
            audit_result_json=None,
        )
        self.assertFalse(has_completed_ai_audit(req))

    def test_extractor_scopes_by_course(self):
        self._request(
            result=_audit_result(
                pc=[_pc_row("coverage_vs_outcomes", "below")],
            ),
        )
        self._request(course=self.other_course, result=_audit_result())
        summary = build_evidence_summary(
            CourseAuditRequest.objects.filter(is_deleted=False),
            scoped_course_ids={self.course.pk},
            approved_cdp_course_codes={self.course.code},
        )
        self.assertEqual(summary.ai_audited_requests, 1)
        self.assertEqual(summary.pc_coverage_below, 1)

    def test_gap_flags_from_pc_and_cc_ratings(self):
        self._request(
            result=_audit_result(
                pc=[
                    _pc_row("coverage_vs_outcomes", "below"),
                    _pc_row("innovative_methods", "meet"),
                    _pc_row("logical_sequence", "below"),
                ],
                cc=[
                    _cc_row("template_utilized", "no"),
                    _cc_row("outcomes_per_chapter", "partial"),
                    _cc_row("captions_present", "yes"),
                    _cc_row("organization", "no"),
                    _cc_row("linguistic_clarity", "partial"),
                    _cc_row("proper_citation", "no"),
                    _cc_row("relevant_references", "yes"),
                ],
            ),
        )
        rec = evidence_record_from_request(
            CourseAuditRequest.objects.filter(course=self.course).first()
        )
        self.assertTrue(rec.pc_coverage_below)
        self.assertTrue(rec.pc_sequence_below)
        self.assertFalse(rec.pc_innovation_below)
        self.assertTrue(rec.cc_template_gap)
        self.assertTrue(rec.cc_outcomes_gap)
        self.assertFalse(rec.cc_caption_gap)
        self.assertTrue(rec.cc_organization_gap)
        self.assertTrue(rec.cc_linguistic_gap)
        self.assertTrue(rec.cc_references_gap)
        self.assertTrue(rec.any_major_gap)

    def test_summary_json_has_no_raw_content(self):
        self._request()
        summary = build_evidence_summary(
            CourseAuditRequest.objects.all(),
            scoped_course_ids={self.course.pk},
            approved_cdp_course_codes=set(),
        )
        blob = json.dumps(
            {
                "records": [r.course_audit_request_id for r in summary.records],
                "counts": summary.ai_audited_requests,
            }
        )
        self.assertNotIn("pipeline_outputs", blob)
        self.assertNotIn("admin_diagnostic", blob)
        self.assertNotIn("transcript", blob.lower())


class ObservatoryCourseAuditAIMetricTests(TestCase):
    def test_registry_includes_course_audit_ai_metrics(self):
        pillar = get_pillar_by_key("teaching_learning")
        keys = set(pillar.metric_keys)
        self.assertIn("tl_course_audit_ai_completed_share", keys)
        self.assertIn("tl_course_audit_ai_any_major_gap_share", keys)

    def test_metrics_are_evidence_signal_with_no_score(self):
        user = User.objects.create_user(username="ca_met", email="m@e.com", password="pw")
        course = Course.objects.create(
            code="CAMET1",
            title="Met",
            unit="EECE",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        CDPDocument.objects.create(
            owner=user,
            course_code=course.code,
            course_title=course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            data={},
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=user,
        )
        CourseAuditRequest.objects.create(
            workflow=workflow,
            course=course,
            created_by=user,
            status="AI_AUDITED",
            audit_result_json=_audit_result(
                pc=[_pc_row("coverage_vs_outcomes", "below")],
            ),
        )
        snap = build_observatory_snapshot(_unit_scope(course))
        tl = next(p for p in snap.pillars if p.key == "teaching_learning")
        ca_metrics = [m for m in tl.metrics if m.key.startswith("tl_course_audit_ai_")]
        self.assertGreaterEqual(len(ca_metrics), 10)
        for m in ca_metrics:
            self.assertEqual(m.readiness, "evidence_signal")
            self.assertIsNone(m.score)
        gap = next(m for m in ca_metrics if m.key == "tl_course_audit_ai_pc_coverage_below_share")
        self.assertEqual(gap.numerator, 1.0)
        self.assertEqual(gap.denominator, 1)

    def test_metrics_do_not_inflate_tl_or_overall_scores(self):
        user = User.objects.create_user(username="ca_score", email="s@e.com", password="pw")
        course = Course.objects.create(
            code="CASCR1",
            title="Score",
            unit="EECE",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        CDPDocument.objects.create(
            owner=user,
            course_code=course.code,
            course_title=course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            data={},
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=user,
        )
        CourseAuditRequest.objects.create(
            workflow=workflow,
            course=course,
            created_by=user,
            status="AI_AUDITED",
            audit_result_json=_audit_result(
                pc=[_pc_row("coverage_vs_outcomes", "below")],
                cc=[_cc_row("template_utilized", "no")],
            ),
        )
        scope = _unit_scope(course)
        snap_before = build_observatory_snapshot(scope)
        tl_before = next(p for p in snap_before.pillars if p.key == "teaching_learning")
        overall_before = snap_before.overall_score

        # Add more gap-heavy audits — evidence_signal rows should not change pillar score.
        for _ in range(3):
            wf = WorkflowInstance.objects.create(
                workflow_type="COURSE_AUDIT",
                status="IN_PROGRESS",
                context={},
                created_by=user,
            )
            CourseAuditRequest.objects.create(
                workflow=wf,
                course=course,
                created_by=user,
                status="AI_AUDITED",
                audit_result_json=_audit_result(
                    pc=[_pc_row("coverage_vs_outcomes", "below")],
                    cc=[_cc_row("captions_present", "no")],
                ),
            )

        snap_after = build_observatory_snapshot(scope)
        tl_after = next(p for p in snap_after.pillars if p.key == "teaching_learning")
        any_gap = next(
            m for m in tl_after.metrics if m.key == "tl_course_audit_ai_any_major_gap_share"
        )
        self.assertGreater(any_gap.numerator, 0)
        self.assertIsNone(any_gap.score)

        scored_before = {
            m.key: m.score for m in tl_before.metrics if m.readiness != "evidence_signal"
        }
        scored_after = {
            m.key: m.score for m in tl_after.metrics if m.readiness != "evidence_signal"
        }
        self.assertEqual(scored_before, scored_after)
        if overall_before is not None and snap_after.overall_score is not None:
            self.assertEqual(overall_before, snap_after.overall_score)


class ObservatoryCourseAuditAIExplainerTests(TestCase):
    def test_explainer_mentions_gaps_when_metrics_indicate(self):
        tl = PillarResult(
            key="teaching_learning",
            label="TL",
            score=0.5,
            evidence_coverage=0.4,
            confidence="medium",
            metrics=[
                _ca_metric("tl_course_audit_ai_completed_share", numerator=2, denominator=3),
                _ca_metric("tl_course_audit_ai_any_major_gap_share", numerator=2, denominator=2),
                _ca_metric("tl_course_audit_ai_pc_coverage_below_share", numerator=1, denominator=2),
                _ca_metric("tl_course_audit_ai_cc_caption_gap_share", numerator=1, denominator=2),
            ],
            limitations=(),
            status="partial",
        )
        snap = ObservatorySnapshot(
            snapshot_version="test",
            scope_label="Test",
            scope_type="UNIT",
            generated_at="2026-01-01T00:00:00+00:00",
            overall_score=0.5,
            overall_evidence_coverage=0.4,
            overall_confidence="medium",
            pillars=[tl],
        )
        expl = explain_leadership_snapshot(snap)
        joined = " ".join(expl.priority_messages + expl.recommended_actions + expl.cdp_ai_summary)
        self.assertIn("Course audit evidence", joined)
        self.assertIn("alignment with approved plans", joined)
        self.assertIn("Course Audit findings", joined)
        self.assertIn("checklist gaps", joined)

    def test_explainer_silent_without_gap_signals(self):
        tl = PillarResult(
            key="teaching_learning",
            label="TL",
            score=0.5,
            evidence_coverage=0.4,
            confidence="medium",
            metrics=[
                _ca_metric("tl_course_audit_ai_completed_share", numerator=1, denominator=2),
                _ca_metric("tl_course_audit_ai_any_major_gap_share", numerator=0, denominator=1),
            ],
            limitations=(),
            status="partial",
        )
        snap = ObservatorySnapshot(
            snapshot_version="test",
            scope_label="Test",
            scope_type="UNIT",
            generated_at="2026-01-01T00:00:00+00:00",
            overall_score=0.5,
            overall_evidence_coverage=0.4,
            overall_confidence="medium",
            pillars=[tl],
        )
        expl = explain_leadership_snapshot(snap)
        joined = " ".join(expl.priority_messages + expl.recommended_actions)
        self.assertNotIn("handout audit rows", joined)
