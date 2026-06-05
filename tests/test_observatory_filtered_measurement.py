"""Phase 4D: optional filtered measurement preview (Measurement Engine + lab)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.leadership_course_scope import LeadershipCourseScope, LeadershipScopeType
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.observatory.models import ObservatoryAnalysisRun, ObservatoryMetricSnapshot
from apps.observatory.services.filter_context import (
    WARN_SCOPE_EMPTY_COURSE_SET,
    ObservatoryFilterContext,
    build_observatory_term_context,
    observatory_term_context_all_time,
)
from apps.observatory.services.filter_preview import (
    PREVIEW_ACADEMIC_YEAR,
    PREVIEW_SEMESTER,
    PREVIEW_SCOPE_TYPE,
    observatory_preview_filters_active,
)
from apps.observatory.services.measurement import (
    build_observatory_snapshot,
    leadership_scope_from_observatory_filter_context,
)

User = get_user_model()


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


class ObservatoryFilteredMeasurementEngineTests(TestCase):
    def test_unfiltered_snapshot_has_no_filter_context_json_key(self):
        scope = LeadershipCourseScope(
            scope_type=LeadershipScopeType.NONE,
            branch=None,
            department=None,
            unit=None,
            specialization=None,
            display_label="None",
            warnings=("t",),
            confidence="low",
            course_ids=tuple(),
            course_codes=tuple(),
        )
        snap = build_observatory_snapshot(scope)
        blob = snap.to_jsonable()
        self.assertNotIn("filter_context", blob)
        self.assertIsNone(snap.filter_context)

    def test_filtered_snapshot_includes_filter_context_blob(self):
        u = User.objects.create_user("fm_u1", "fm_u1@t.invalid", "pass")
        c = Course.objects.create(
            code="FM-ENG-1",
            title="Filtered measurement course",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        ls = _unit_scope_one_course(c)
        tc = build_observatory_term_context(academic_year="2025-26", semester="Fall")
        fc = ObservatoryFilterContext.from_leadership_scope(ls, tc)
        snap = build_observatory_snapshot(ls, filter_context=fc)
        self.assertIsNotNone(snap.filter_context)
        blob = snap.to_jsonable()
        self.assertIn("filter_context", blob)
        self.assertEqual(blob["filter_context"]["canonical_term_label"], "2025-26 Fall")
        self.assertIn("observatory_filtered_measurement_preview_v1", snap.warnings)

    def test_cdp_term_strict_filters_denominator(self):
        u = User.objects.create_user("fm_u2", "fm_u2@t.invalid", "pass")
        c = Course.objects.create(
            code="FM-CDP-1",
            title="CDP term course",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        CDPDocument.objects.create(
            course_code=c.code,
            course_title=c.title,
            academic_year="2025-26",
            semester="Fall",
            status="APPROVED",
            owner=u,
        )
        CDPDocument.objects.create(
            course_code=c.code,
            course_title=c.title,
            academic_year="2024-25",
            semester="Fall",
            status="APPROVED",
            owner=u,
        )
        ls = _unit_scope_one_course(c)
        tc = build_observatory_term_context(academic_year="2025-26", semester="Fall")
        fc = ObservatoryFilterContext.from_leadership_scope(ls, tc)
        unfiltered = build_observatory_snapshot(ls)
        filtered = build_observatory_snapshot(ls, filter_context=fc)
        tl_u = next(p for p in unfiltered.pillars if p.key == "teaching_learning")
        tl_f = next(p for p in filtered.pillars if p.key == "teaching_learning")
        m_u = next(m for m in tl_u.metrics if m.key == "tl_cdp_approved_share")
        m_f = next(m for m in tl_f.metrics if m.key == "tl_cdp_approved_share")
        self.assertEqual(m_u.raw_counts.get("cdp_total"), 2)
        self.assertEqual(m_f.raw_counts.get("cdp_total"), 1)

    def test_all_time_filter_context_does_not_crash(self):
        u = User.objects.create_user("fm_u3", "fm_u3@t.invalid", "pass")
        c = Course.objects.create(
            code="FM-AT-1",
            title="All-time",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        ls = _unit_scope_one_course(c)
        tc = observatory_term_context_all_time()
        fc = ObservatoryFilterContext.from_leadership_scope(ls, tc)
        snap = build_observatory_snapshot(ls, filter_context=fc)
        self.assertIsNotNone(snap.overall_confidence)
        self.assertIn("observatory_snapshot_no_term_semester_window_v1", snap.warnings)

    def test_partial_term_adds_warnings_not_crash(self):
        u = User.objects.create_user("fm_u4", "fm_u4@t.invalid", "pass")
        c = Course.objects.create(
            code="FM-PT-1",
            title="Partial term",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        CDPDocument.objects.create(
            course_code=c.code,
            course_title=c.title,
            academic_year="2025-26",
            semester="Fall",
            status="APPROVED",
            owner=u,
        )
        ls = _unit_scope_one_course(c)
        tc = build_observatory_term_context(academic_year="not-a-year", semester="Fall")
        fc = ObservatoryFilterContext.from_leadership_scope(ls, tc)
        snap = build_observatory_snapshot(ls, filter_context=fc)
        self.assertTrue(snap.warnings)
        tl = next(p for p in snap.pillars if p.key == "teaching_learning")
        m = next(x for x in tl.metrics if x.key == "tl_cdp_approved_share")
        self.assertIn("observatory_filtered_cdp_term_partial_denominator_not_strictly_filtered", m.limitations)

    def test_empty_course_set_warning(self):
        ls = LeadershipCourseScope(
            scope_type=LeadershipScopeType.UNIT,
            branch=UtasBranch.MUSCAT,
            department=None,
            unit="__no_such_unit__",
            specialization=None,
            display_label="Empty",
            warnings=(WARN_SCOPE_EMPTY_COURSE_SET,),
            confidence="low",
            course_ids=tuple(),
            course_codes=tuple(),
        )
        tc = build_observatory_term_context(academic_year="2025-26", semester="Fall")
        fc = ObservatoryFilterContext.from_leadership_scope(ls, tc)
        snap = build_observatory_snapshot(ls, filter_context=fc)
        self.assertIn(WARN_SCOPE_EMPTY_COURSE_SET, fc.warnings)
        self.assertIsNotNone(snap.generated_at)

    def test_leadership_scope_roundtrip_from_filter_context(self):
        u = User.objects.create_user("fm_u5", "fm_u5@t.invalid", "pass")
        c = Course.objects.create(
            code="FM-RT-1",
            title="Roundtrip",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        ls = _unit_scope_one_course(c)
        fc = ObservatoryFilterContext.from_leadership_scope(ls, observatory_term_context_all_time())
        ls2 = leadership_scope_from_observatory_filter_context(fc)
        self.assertEqual(ls2.course_codes, ls.course_codes)


class ObservatoryFilteredMeasurementPreviewActiveTests(TestCase):
    def test_preview_filters_active_helpers(self):
        self.assertFalse(observatory_preview_filters_active({}))
        self.assertFalse(observatory_preview_filters_active({"preview_scope_type": "GLOBAL"}))
        self.assertTrue(observatory_preview_filters_active({PREVIEW_ACADEMIC_YEAR: "2025-26"}))
        self.assertTrue(observatory_preview_filters_active({PREVIEW_SEMESTER: "Fall"}))
        self.assertTrue(observatory_preview_filters_active({PREVIEW_SCOPE_TYPE: "UNIT"}))


class ObservatoryFilteredMeasurementLabUITests(TestCase):
    """Phase 5A: dropdown lab removed; measurement engine + filter_context tests above unchanged."""

    def setUp(self):
        self.su = User.objects.create_superuser("fm_su", "fm_su@t.invalid", "x")
        self.client = Client()
        self.url = reverse("observatory:overview")

    def test_overview_shows_scope_constellation_not_filter_lab(self):
        Course.objects.create(
            code="FM-LAB-1",
            title="Lab course",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        self.client.force_login(self.su)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Scope Constellation", html=False)
        self.assertNotContains(r, "Observatory Filter Validation Lab", html=False)
        self.assertNotContains(r, "Filtered Measurement Preview", html=False)

    def test_get_with_old_preview_params_does_not_create_metric_snapshot_or_analysis_run(self):
        before_s = ObservatoryMetricSnapshot.objects.count()
        before_r = ObservatoryAnalysisRun.objects.count()
        self.client.force_login(self.su)
        self.client.get(
            self.url,
            {PREVIEW_ACADEMIC_YEAR: "2025-26", PREVIEW_SEMESTER: "Spring", PREVIEW_SCOPE_TYPE: "GLOBAL"},
        )
        self.assertEqual(ObservatoryMetricSnapshot.objects.count(), before_s)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), before_r)
