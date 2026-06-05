"""Phase AI-8B: privacy-safe aggregate advising evidence for Observatory."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.advising.models import (
    AdvisingAIJob,
    AdvisingAIOutput,
    AdvisingStudentProfile,
    StudentCurrentRegistration,
    StudentRuleEvaluationItem,
    StudentRuleEvaluationRun,
)
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
from apps.artifacts.models import Artifact
from apps.catalog.leadership_course_scope import LeadershipCourseScope, LeadershipScopeType
from apps.catalog.models import Course
from apps.observatory.services.advising_evidence import (
    build_evidence_summary,
    scoped_advising_profiles,
)
from apps.observatory.services.leadership_explainer import explain_leadership_snapshot
from apps.observatory.services.measurement import MetricResult, ObservatorySnapshot, PillarResult, build_observatory_snapshot
from apps.observatory.services.registry import get_pillar_by_key

User = get_user_model()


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


def _adv_metric(key: str, *, numerator: float, denominator: int) -> MetricResult:
    return MetricResult(
        key=key,
        label=key,
        pillar_key="teaching_learning",
        source="advising.AdvisingStudentProfile",
        numerator=numerator,
        denominator=denominator,
        score=None,
        evidence_coverage=0.2,
        confidence="low",
        readiness="evidence_signal",
        limitations=(),
        raw_counts={},
    )


class ObservatoryAdvisingEvidenceExtractorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role = Role.objects.create(key="LECTURER_OBS_ADV", name="Lecturer")
        cls.advisor = User.objects.create_user(
            username="obs_adv_ev",
            email="obs_adv@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Obs Advisor",
            email=cls.advisor.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.course = Course.objects.create(
            code="ADV101",
            title="Advising Scope",
            unit="EECE",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.policy = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        cls.artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(b"%PDF-1.4", name="t.pdf"),
            original_name="transcript.pdf",
        )

    def _profile(self, *, student_id="12J8001", name="Hidden Name", on_probation=False):
        return AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id=student_id,
            student_name=name,
            specialization="Computer Engineering",
            latest_transcript_artifact=self.artifact,
            is_on_probation=on_probation,
            analysis_status="READY",
        )

    def _link(self, profile: AdvisingStudentProfile, course_code: str = "ADV101"):
        StudentCurrentRegistration.objects.create(
            profile=profile,
            course_code=course_code,
            course_title="Advising Scope",
            term_label="2026 Spring",
        )

    def _evaluation(self, profile, *, items, overall="WARNING"):
        run = StudentRuleEvaluationRun.objects.create(
            student=profile,
            policy_version=self.policy,
            snapshot_fingerprint="fp-test",
            overall_status=overall,
            top_issues=[],
            top_recommendations=[],
        )
        for index, item in enumerate(items, start=1):
            StudentRuleEvaluationItem.objects.create(
                run=run,
                order_index=index,
                rule_code=item["rule_code"],
                rule_label=item["rule_code"],
                category=item.get("category", "general"),
                status=item["status"],
                allowed=item.get("allowed"),
                data_used=item.get("data_used", {}),
            )
        return run

    def test_extractor_returns_aggregates_only(self):
        p1 = self._profile(student_id="12J8001", name="Aisha Test")
        p2 = self._profile(student_id="12J8002", name="Omar Test", on_probation=True)
        self._link(p1)
        self._link(p2)
        self._evaluation(
            p1,
            items=[{"rule_code": "progression_eligibility", "status": "PASS", "allowed": True}],
            overall="CLEAR",
        )
        self._evaluation(
            p2,
            items=[
                {
                    "rule_code": "study_duration",
                    "status": "WARN",
                    "data_used": {"study_duration_status": "WARNING"},
                }
            ],
        )
        AdvisingAIJob.objects.create(profile=p1, status=AdvisingAIJob.Status.COMPLETED)

        summary = build_evidence_summary(scoped_advising_profiles(course_codes={"ADV101"}))
        public = summary.to_public_counts()
        self.assertEqual(public["total_profiles"], 2)
        self.assertEqual(public["evaluation_completed"], 2)
        self.assertEqual(public["ai_analysis_completed"], 2)
        self.assertEqual(public["probation_risk"], 1)
        self.assertEqual(public["study_duration_warning"], 1)
        self.assertEqual(public["any_academic_risk"], 1)

    def test_extractor_excludes_profiles_outside_scope(self):
        p = self._profile()
        self._link(p, course_code="OTHER999")
        summary = build_evidence_summary(scoped_advising_profiles(course_codes={"ADV101"}))
        self.assertEqual(summary.total_profiles, 0)

    def test_no_student_identifiers_in_summary_output(self):
        p = self._profile(student_id="12J9001", name="Secret Student")
        self._link(p)
        self._evaluation(p, items=[{"rule_code": "english_requirement", "status": "BLOCK"}])
        AdvisingAIOutput.objects.create(
            student=p,
            output_type=AdvisingAIOutput.TYPE_STUDENT_INSIGHT,
            status=AdvisingAIOutput.STATUS_READY,
            content_json={
                "insight_summary": "Secret Student should improve MATH1202.",
                "student_name": "Secret Student",
            },
            error_message="admin only diagnostic for 12J9001",
        )
        AdvisingAIJob.objects.create(
            profile=p,
            status=AdvisingAIJob.Status.FAILED,
            user_message="failed",
            admin_diagnostic_json={"transcript_evidence": "Secret Student transcript"},
        )

        summary = build_evidence_summary(scoped_advising_profiles(course_codes={"ADV101"}))
        blob = json.dumps(summary.to_public_counts())
        self.assertNotIn("Secret Student", blob)
        self.assertNotIn("12J9001", blob)
        self.assertIn("profiles_with_transcript", blob)
        self.assertNotIn("admin_diagnostic", blob)
        self.assertNotIn("insight_summary", blob)

    def test_missing_timetable_is_evidence_gap_only(self):
        p = self._profile()
        anchor = self._profile(student_id="12J8000", name="Anchor")
        self._link(anchor)
        # Transcript present for same advisor cohort, but no timetable registration row on p.
        summary = build_evidence_summary(scoped_advising_profiles(course_codes={"ADV101"}))
        self.assertGreaterEqual(summary.total_profiles, 1)
        self.assertEqual(summary.missing_timetable_evidence, 1)

        self._link(p)
        summary_linked = build_evidence_summary(scoped_advising_profiles(course_codes={"ADV101"}))
        self.assertEqual(summary_linked.missing_timetable_evidence, 0)


class ObservatoryAdvisingEvidenceMetricTests(TestCase):
    def test_registry_lists_advising_evidence_metrics(self):
        keys = set(get_pillar_by_key("teaching_learning").metric_keys)
        self.assertIn("tl_advising_any_academic_risk_share", keys)
        self.assertIn("tl_advising_analysis_ready_share", keys)

    def test_metrics_evidence_signal_no_score(self):
        user = User.objects.create_user(username="adv_met_u", email="m@e.com", password="pw")
        course = Course.objects.create(
            code="ADVMET1",
            title="Met",
            unit="EECE",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=user,
            file=ContentFile(b"%PDF", name="t.pdf"),
            original_name="t.pdf",
        )
        profile = AdvisingStudentProfile.objects.create(
            advisor=user,
            student_id="12J7001",
            student_name="Met Student",
            latest_transcript_artifact=artifact,
            analysis_status="READY",
            is_on_probation=True,
        )
        StudentCurrentRegistration.objects.create(
            profile=profile,
            course_code=course.code,
            course_title=course.title,
        )
        snap = build_observatory_snapshot(_unit_scope(course))
        tl = next(p for p in snap.pillars if p.key == "teaching_learning")
        adv_metrics = [
            m
            for m in tl.metrics
            if m.key.startswith("tl_advising_") and m.key != "tl_advising_analysis_ready_share"
        ]
        self.assertGreaterEqual(len(adv_metrics), 8)
        for m in adv_metrics:
            self.assertEqual(m.readiness, "evidence_signal")
            self.assertIsNone(m.score)

    def test_metrics_do_not_change_scored_tl_or_overall(self):
        user = User.objects.create_user(username="adv_score_u", email="s@e.com", password="pw")
        course = Course.objects.create(
            code="ADVSCR1",
            title="Score",
            unit="EECE",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=user,
            file=ContentFile(b"%PDF", name="t.pdf"),
            original_name="t.pdf",
        )
        profile = AdvisingStudentProfile.objects.create(
            advisor=user,
            student_id="12J7101",
            student_name="Score Student",
            latest_transcript_artifact=artifact,
            analysis_status="READY",
            is_on_probation=True,
        )
        StudentCurrentRegistration.objects.create(
            profile=profile,
            course_code=course.code,
            course_title=course.title,
        )
        scope = _unit_scope(course)
        snap_before = build_observatory_snapshot(scope)
        tl_before = next(p for p in snap_before.pillars if p.key == "teaching_learning")
        overall_before = snap_before.overall_score

        profile2 = AdvisingStudentProfile.objects.create(
            advisor=user,
            student_id="12J7102",
            student_name="Risk Two",
            latest_transcript_artifact=artifact,
            analysis_status="ERROR",
            is_on_probation=True,
        )
        StudentCurrentRegistration.objects.create(
            profile=profile2,
            course_code=course.code,
            course_title=course.title,
        )
        run = StudentRuleEvaluationRun.objects.create(
            student=profile2,
            policy_version=get_active_policy_version(DEFAULT_POLICY_PACK_CODE),
            snapshot_fingerprint="fp2",
            overall_status=StudentRuleEvaluationRun.OVERALL_BLOCKED,
        )
        StudentRuleEvaluationItem.objects.create(
            run=run,
            order_index=1,
            rule_code="level_mixing",
            rule_label="Level mixing",
            category="mixing",
            status=StudentRuleEvaluationItem.STATUS_BLOCK,
            data_used={"level_mixing_status": "NOT_ALLOWED"},
        )

        snap_after = build_observatory_snapshot(scope)
        tl_after = next(p for p in snap_after.pillars if p.key == "teaching_learning")
        any_risk = next(m for m in tl_after.metrics if m.key == "tl_advising_any_academic_risk_share")
        self.assertGreater(any_risk.numerator, 0)

        exclude = {"tl_advising_analysis_ready_share"}
        scored_before = {
            m.key: m.score
            for m in tl_before.metrics
            if m.readiness != "evidence_signal" and m.key not in exclude
        }
        scored_after = {
            m.key: m.score
            for m in tl_after.metrics
            if m.readiness != "evidence_signal" and m.key not in exclude
        }
        self.assertEqual(scored_before, scored_after)
        for m in tl_after.metrics:
            if m.key.startswith("tl_advising_") and m.key != "tl_advising_analysis_ready_share":
                self.assertIsNone(m.score)


class ObservatoryAdvisingEvidenceExplainerTests(TestCase):
    def test_explainer_mentions_advising_when_risk_present(self):
        tl = PillarResult(
            key="teaching_learning",
            label="TL",
            score=0.5,
            evidence_coverage=0.4,
            confidence="medium",
            metrics=[
                _adv_metric("tl_advising_profiles_covered_share", numerator=4, denominator=5),
                _adv_metric("tl_advising_any_academic_risk_share", numerator=2, denominator=4),
                _adv_metric("tl_advising_missing_timetable_share", numerator=1, denominator=4),
            ],
            limitations=(),
            status="partial",
        )
        expl = explain_leadership_snapshot(
            ObservatorySnapshot(
                snapshot_version="test",
                scope_label="Test",
                scope_type="UNIT",
                generated_at="2026-01-01T00:00:00+00:00",
                overall_score=0.5,
                overall_evidence_coverage=0.4,
                overall_confidence="medium",
                pillars=[tl],
            )
        )
        joined = " ".join(
            expl.priority_messages + expl.recommended_actions + expl.cdp_ai_summary
        )
        self.assertIn("closer academic follow-up", joined)
        self.assertIn("support planning", joined)
        self.assertIn("not automatically as inactivity", joined)

    def test_explainer_silent_without_advising_risk(self):
        tl = PillarResult(
            key="teaching_learning",
            label="TL",
            score=0.5,
            evidence_coverage=0.4,
            confidence="medium",
            metrics=[
                _adv_metric("tl_advising_profiles_covered_share", numerator=3, denominator=3),
                _adv_metric("tl_advising_any_academic_risk_share", numerator=0, denominator=3),
            ],
            limitations=(),
            status="partial",
        )
        expl = explain_leadership_snapshot(
            ObservatorySnapshot(
                snapshot_version="test",
                scope_label="Test",
                scope_type="UNIT",
                generated_at="2026-01-01T00:00:00+00:00",
                overall_score=0.5,
                overall_evidence_coverage=0.4,
                overall_confidence="medium",
                pillars=[tl],
            )
        )
        joined = " ".join(expl.priority_messages + expl.recommended_actions)
        self.assertNotIn("closer academic follow-up", joined)
