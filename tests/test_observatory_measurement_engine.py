"""Phase 1A: Observatory Measurement Engine (read-only)."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.leadership_course_scope import (
    LeadershipCourseScope,
    LeadershipScopeType,
    get_courses_for_branch,
    resolve_leadership_course_scope,
)
from apps.catalog.models import Course
from apps.certificates.models import CertificateRequest
from apps.cdp_builder.models import CDPDocument
from apps.observatory.services.measurement import build_observatory_snapshot
from apps.observatory.services.registry import PILLARS, all_pillar_keys

User = get_user_model()


def _none_scope() -> LeadershipCourseScope:
    return LeadershipCourseScope(
        scope_type=LeadershipScopeType.NONE,
        branch=None,
        department=None,
        unit=None,
        specialization=None,
        display_label="No scope",
        warnings=("test_fixture",),
        confidence="low",
        course_ids=tuple(),
        course_codes=tuple(),
    )


def _scope_from_courses_qs(qs, *, label: str = "Test subset") -> LeadershipCourseScope:
    ids = tuple(qs.values_list("pk", flat=True))
    codes = tuple(qs.values_list("code", flat=True))
    return LeadershipCourseScope(
        scope_type=LeadershipScopeType.UNIT,
        branch=UtasBranch.MUSCAT,
        department=None,
        unit="Test Unit",
        specialization=None,
        display_label=label,
        warnings=tuple(),
        confidence="high",
        course_ids=ids,
        course_codes=codes,
    )


class ObservatoryMeasurementEngineTests(TestCase):
    def test_registry_has_five_pillars(self):
        self.assertEqual(len(PILLARS), 5)
        self.assertEqual(
            set(all_pillar_keys()),
            {
                "teaching_learning",
                "research_knowledge",
                "industry_employability",
                "innovation_entrepreneurship",
                "recognition_visibility",
            },
        )

    def test_snapshot_five_pillars_and_serializable(self):
        snap = build_observatory_snapshot(_none_scope())
        self.assertEqual(len(snap.pillars), 5)
        blob = snap.to_jsonable()
        json.dumps(blob)
        self.assertEqual(blob["snapshot_version"], snap.snapshot_version)
        for p in snap.pillars:
            pj = p.to_jsonable()
            self.assertIn("evidence_coverage", pj)
            self.assertIn("confidence", pj)
            self.assertTrue(pj["metrics"])

    def test_empty_scope_no_crash(self):
        snap = build_observatory_snapshot(_none_scope())
        self.assertIsNotNone(snap.generated_at)
        self.assertIn("leadership_scope_type_none_no_course_cohort", snap.missing_data)

    def test_future_pillar_represented(self):
        snap = build_observatory_snapshot(_none_scope())
        research = next(p for p in snap.pillars if p.key == "research_knowledge")
        keys = {m.key for m in research.metrics}
        self.assertIn("rs_research_index_future", keys)
        fut = next(m for m in research.metrics if m.key == "rs_research_index_future")
        self.assertEqual(fut.readiness, "future_module_required")

    def test_teaching_learning_from_cdp_and_exam(self):
        u = User.objects.create_user("obs_tl", "obs_tl@t.invalid", "pass")
        c = Course.objects.create(
            code="OBS-TL-1",
            title="TL course",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        CDPDocument.objects.create(
            course_code=c.code,
            course_title=c.title,
            semester="1",
            academic_year="2026",
            status="APPROVED",
            owner=u,
        )
        from apps.exam_moderation.models import ExamModerationRequest

        ExamModerationRequest.objects.create(
            created_by=u,
            owner=u,
            source_type="MANUAL",
            semester="1",
            academic_year="2026",
            unit=c.unit,
            course_code=c.code,
            course_title=c.title,
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
        )
        scope = _scope_from_courses_qs(Course.objects.filter(pk=c.pk))
        snap = build_observatory_snapshot(scope)
        tl = next(p for p in snap.pillars if p.key == "teaching_learning")
        by_key = {m.key: m for m in tl.metrics}
        self.assertEqual(by_key["tl_cdp_approved_share"].denominator, 1)
        self.assertEqual(by_key["tl_cdp_approved_share"].numerator, 1.0)
        self.assertEqual(by_key["tl_exam_moderation_approved_share"].denominator, 1)
        self.assertEqual(by_key["tl_exam_moderation_approved_share"].numerator, 1.0)

    def test_branch_scoped_courses_subset(self):
        """Narrow scope excludes other-branch course from TL CDP counts."""
        u = User.objects.create_user("obs_br", "obs_br@t.invalid", "pass")
        Course.objects.create(
            code="OBS-BR-M",
            title="Muscat",
            unit="U",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        c_s = Course.objects.create(
            code="OBS-BR-S",
            title="Sohar",
            unit="U",
            branch=UtasBranch.SOHAR,
            active=True,
        )
        CDPDocument.objects.create(
            course_code="OBS-BR-M",
            course_title="Muscat",
            semester="1",
            academic_year="2026",
            status="APPROVED",
            owner=u,
        )
        CDPDocument.objects.create(
            course_code=c_s.code,
            course_title=c_s.title,
            semester="1",
            academic_year="2026",
            status="DRAFT",
            owner=u,
        )
        muscat_only = get_courses_for_branch(UtasBranch.MUSCAT)
        scope = _scope_from_courses_qs(muscat_only, label="Muscat branch courses")
        snap = build_observatory_snapshot(scope)
        tl = next(p for p in snap.pillars if p.key == "teaching_learning")
        cdp = next(m for m in tl.metrics if m.key == "tl_cdp_approved_share")
        self.assertEqual(cdp.raw_counts.get("cdp_total"), 1)

    def test_global_superuser_scope(self):
        Course.objects.create(code="OBS-G-1", title="G", active=True)
        su = User.objects.create_superuser("obs_su", "obs_su@t.invalid", "x")
        scope = resolve_leadership_course_scope(su)
        self.assertEqual(scope.scope_type, LeadershipScopeType.GLOBAL)
        snap = build_observatory_snapshot(scope)
        self.assertGreaterEqual(len(snap.pillars), 5)

    def test_certificates_recognition_metrics(self):
        hr_role, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        u = User.objects.create_user("obs_cr", "obs_cr@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HR",
            email=u.email,
            role=hr_role,
            unit="Computer Engineering",
            department="Engineering & Technology",
        )
        CertificateRequest.objects.create(
            created_by=u,
            unit_snapshot="Computer Engineering",
            department_snapshot="Engineering & Technology",
            status=CertificateRequest.Status.COMPLETED,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            external_organization="ACME Corp",
        )
        scope = LeadershipCourseScope(
            scope_type=LeadershipScopeType.UNIT,
            branch=UtasBranch.MUSCAT,
            department="Engineering & Technology",
            unit="Computer Engineering",
            specialization=None,
            display_label="CE",
            warnings=tuple(),
            confidence="high",
            course_ids=tuple(),
            course_codes=tuple(),
        )
        snap = build_observatory_snapshot(scope)
        rec = next(p for p in snap.pillars if p.key == "recognition_visibility")
        completed = next(m for m in rec.metrics if m.key == "rec_cert_completed_share")
        self.assertGreaterEqual(completed.denominator, 1)

    def test_future_metric_never_positive_score(self):
        snap = build_observatory_snapshot(_none_scope())
        for p in snap.pillars:
            for m in p.metrics:
                if m.readiness == "future_module_required":
                    self.assertIsNone(m.score)

    def test_count_metric_zero_has_no_fake_score(self):
        snap = build_observatory_snapshot(_none_scope())
        for p in snap.pillars:
            for m in p.metrics:
                if m.denominator == 0 and m.key.startswith("rs_cert"):
                    self.assertIsNone(m.score)

    def test_research_pillar_not_inflated_by_certificate_proxies(self):
        hr_role, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        u = User.objects.create_user("obs_rs", "obs_rs@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HR",
            email=u.email,
            role=hr_role,
            unit="Computer Engineering",
            department="Engineering & Technology",
        )
        CertificateRequest.objects.create(
            created_by=u,
            unit_snapshot="Computer Engineering",
            department_snapshot="Engineering & Technology",
            status=CertificateRequest.Status.COMPLETED,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
        )
        su = User.objects.create_superuser("obs_rs_su", "obs_rs_su@t.invalid", "x")
        scope = resolve_leadership_course_scope(su)
        snap = build_observatory_snapshot(scope)
        rs = next(p for p in snap.pillars if p.key == "research_knowledge")
        self.assertIsNone(rs.score)
        self.assertLessEqual(rs.evidence_coverage, 0.4)
        self.assertIn(rs.status, ("weakly_instrumented", "future_required", "partial"))

    def test_industry_pillar_not_inflated_by_partial_proxy_only(self):
        u = User.objects.create_user("obs_ie", "obs_ie@t.invalid", "pass")
        c = Course.objects.create(
            code="OBS-IE-1",
            title="Hybrid only",
            unit="U",
            branch=UtasBranch.MUSCAT,
            active=True,
            course_delivery_mode=Course.CourseDeliveryMode.HYBRID,
        )
        scope = _scope_from_courses_qs(Course.objects.filter(pk=c.pk))
        snap = build_observatory_snapshot(scope)
        ie = next(p for p in snap.pillars if p.key == "industry_employability")
        self.assertIsNone(ie.score)
        hybrid = next(m for m in ie.metrics if m.key == "ie_course_delivery_hybrid_online_share")
        self.assertIsNotNone(hybrid.score)
        self.assertEqual(hybrid.readiness, "partial_proxy")

    def test_pillar_status_values_are_defined(self):
        snap = build_observatory_snapshot(_none_scope())
        allowed = {
            "measured",
            "partial",
            "weakly_instrumented",
            "future_required",
            "not_instrumented",
        }
        for p in snap.pillars:
            self.assertIn(p.status, allowed, msg=p.key)

    def test_snapshot_warnings_include_calibration_hints(self):
        snap = build_observatory_snapshot(_none_scope())
        self.assertIn("observatory_snapshot_no_term_semester_window_v1", snap.warnings)
        self.assertTrue(
            any("certificate_or_catalog_proxies" in w for w in snap.warnings),
            msg=snap.warnings,
        )

    def test_overall_serializable_and_coverage_present(self):
        snap = build_observatory_snapshot(_none_scope())
        blob = snap.to_jsonable()
        self.assertIn("overall_evidence_coverage", blob)
        self.assertIn("overall_confidence", blob)
        json.dumps(blob)

    def test_queries_are_read_only(self):
        """Snapshot generation should not emit INSERT/UPDATE/DELETE."""
        snap = build_observatory_snapshot(_none_scope())
        with CaptureQueriesContext(connection) as ctx:
            build_observatory_snapshot(_none_scope())
        sql_blob = " ".join(q["sql"].upper() for q in ctx.captured_queries)
        self.assertNotIn("INSERT INTO", sql_blob)
        self.assertNotIn("UPDATE ", sql_blob)
        self.assertNotIn("DELETE FROM", sql_blob)
        _ = snap  # use variable
