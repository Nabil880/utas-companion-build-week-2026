"""Phase 4B: Observatory term / filter context helpers (no DB-heavy tests)."""

from __future__ import annotations

from types import SimpleNamespace

from django.contrib.auth.models import User
from django.test import TestCase

from apps.catalog.leadership_course_scope import (
    LeadershipCourseScope,
    LeadershipScopeType,
    resolve_leadership_course_scope,
)
from apps.observatory.services.filter_context import (
    WARN_SCOPE_EMPTY_COURSE_SET,
    WARN_TERM_ACADEMIC_OPERATIONS_METADATA_ABSENT,
    WARN_TERM_ACADEMIC_YEAR_UNPARSEABLE,
    WARN_TERM_ADVISING_TERM_LABEL_EMPTY,
    WARN_TERM_ALL_TIME,
    WARN_TERM_COURSE_AUDIT_FROM_SNAPSHOT_JSON,
    WARN_TERM_COURSE_AUDIT_UNKNOWN_SOURCE,
    WARN_TERM_MAPPING_ASSUMPTION_S1_FALL,
    WARN_TERM_MISSING_ACADEMIC_YEAR,
    WARN_TERM_MISSING_SEMESTER,
    WARN_TERM_PARTIAL_CONTEXT,
    WARN_TERM_SEMESTER_UNPARSEABLE,
    ObservatoryFilterContext,
    build_canonical_term_label,
    build_observatory_term_context,
    extract_academic_operations_term_metadata,
    extract_course_audit_term,
    normalize_advising_term_label,
    normalize_certificate_term,
    normalize_cdp_term,
    normalize_observatory_academic_year,
    normalize_observatory_semester,
    observatory_term_context_all_time,
)


class AcademicYearNormalizationTests(TestCase):
    def test_common_formats(self):
        self.assertEqual(normalize_observatory_academic_year("2025-26"), "2025-26")
        self.assertEqual(normalize_observatory_academic_year("2025/26"), "2025-26")
        self.assertEqual(normalize_observatory_academic_year("2025–26"), "2025-26")
        self.assertEqual(normalize_observatory_academic_year("2025 - 2026"), "2025-26")
        self.assertEqual(normalize_observatory_academic_year("2025/2026"), "2025-26")
        self.assertEqual(normalize_observatory_academic_year("2025  2026"), "2025-26")

    def test_invalid_and_blank(self):
        self.assertIsNone(normalize_observatory_academic_year("not a year"))
        self.assertIsNone(normalize_observatory_academic_year("2025-2027"))
        self.assertIsNone(normalize_observatory_academic_year(""))
        self.assertIsNone(normalize_observatory_academic_year(None))


class SemesterNormalizationTests(TestCase):
    def test_direct_buckets(self):
        self.assertEqual(normalize_observatory_semester("Fall")[0], "Fall")
        self.assertEqual(normalize_observatory_semester("spring")[0], "Spring")
        self.assertEqual(normalize_observatory_semester("SUMMER")[0], "Summer")

    def test_mapping_s1_s2_s3(self):
        for raw, expected in (
            ("S1", "Fall"),
            ("S2", "Spring"),
            ("S3", "Summer"),
            ("Semester 1", "Fall"),
            ("Semester 2", "Spring"),
            ("Semester 3", "Summer"),
            ("SEMESTER_1", "Fall"),
            ("SEMESTER_2", "Spring"),
            ("1", "Fall"),
            ("2", "Spring"),
            ("3", "Summer"),
        ):
            sem, w = normalize_observatory_semester(raw)
            self.assertEqual(sem, expected, msg=raw)
            self.assertIn(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL, w, msg=raw)

    def test_certificate_enum_summer_no_s123_warning(self):
        sem, w = normalize_observatory_semester("SUMMER")
        self.assertEqual(sem, "Summer")
        self.assertNotIn(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL, w)

    def test_invalid_blank(self):
        self.assertEqual(normalize_observatory_semester("maybe-fall"), (None, ()))
        self.assertEqual(normalize_observatory_semester(""), (None, ()))
        self.assertEqual(normalize_observatory_semester(None), (None, ()))


class CanonicalTermLabelTests(TestCase):
    def test_known_pairs(self):
        self.assertEqual(build_canonical_term_label("2025-26", "Fall"), "2025-26 Fall")
        self.assertEqual(build_canonical_term_label("2025-26", "Spring"), "2025-26 Spring")
        self.assertEqual(build_canonical_term_label("2025-26", "Summer"), "2025-26 Summer")

    def test_missing_parts(self):
        self.assertEqual(build_canonical_term_label(None, "Fall"), "")
        self.assertEqual(build_canonical_term_label("2025-26", None), "")
        self.assertEqual(build_canonical_term_label("", "Fall"), "")


class ObservatoryTermContextTests(TestCase):
    def test_all_time(self):
        ctx = observatory_term_context_all_time()
        self.assertTrue(ctx.is_all_time)
        self.assertIn(WARN_TERM_ALL_TIME, ctx.warnings)
        self.assertEqual(ctx.canonical_term_label, "")

    def test_valid_term(self):
        ctx = build_observatory_term_context(academic_year="2025-26", semester="Fall")
        self.assertFalse(ctx.is_all_time)
        self.assertEqual(ctx.normalized_academic_year, "2025-26")
        self.assertEqual(ctx.normalized_semester, "Fall")
        self.assertEqual(ctx.canonical_term_label, "2025-26 Fall")
        self.assertNotIn(WARN_TERM_PARTIAL_CONTEXT, ctx.warnings)

    def test_partial_missing_semester(self):
        ctx = build_observatory_term_context(academic_year="2025-26", semester="")
        self.assertIn(WARN_TERM_MISSING_SEMESTER, ctx.warnings)
        self.assertIn(WARN_TERM_PARTIAL_CONTEXT, ctx.warnings)

    def test_invalid_semester(self):
        ctx = build_observatory_term_context(academic_year="2025-26", semester="not-a-term")
        self.assertIn(WARN_TERM_SEMESTER_UNPARSEABLE, ctx.warnings)
        self.assertIn(WARN_TERM_PARTIAL_CONTEXT, ctx.warnings)


class ObservatoryFilterContextTests(TestCase):
    def setUp(self):
        self.scope = LeadershipCourseScope(
            scope_type=LeadershipScopeType.GLOBAL,
            branch=None,
            department=None,
            unit=None,
            specialization=None,
            display_label="Global",
            warnings=(),
            confidence="high",
            course_ids=(1, 2),
            course_codes=("B", "A"),
        )

    def test_to_jsonable_stable_shape(self):
        ctx = ObservatoryFilterContext.from_leadership_scope(
            self.scope,
            build_observatory_term_context(academic_year="2025-26", semester="Spring"),
        )
        d = ctx.to_jsonable()
        self.assertEqual(
            list(d.keys()),
            [
                "term",
                "scope_type",
                "scope_label",
                "branch",
                "department",
                "unit",
                "specialization",
                "course_codes",
                "course_codes_count",
                "course_ids",
                "course_ids_count",
                "warnings",
            ],
        )
        self.assertEqual(d["course_codes"], ["A", "B"])
        self.assertEqual(d["course_codes_count"], 2)

    def test_empty_course_set_warning(self):
        empty = LeadershipCourseScope(
            scope_type=LeadershipScopeType.UNIT,
            branch="Muscat",
            department="Eng",
            unit="X",
            specialization=None,
            display_label="Unit",
            warnings=(),
            confidence="low",
            course_ids=tuple(),
            course_codes=tuple(),
        )
        fc = ObservatoryFilterContext.from_leadership_scope(empty)
        self.assertIn(WARN_SCOPE_EMPTY_COURSE_SET, fc.warnings)


class ModuleSpecificHelperTests(TestCase):
    def test_normalize_cdp(self):
        ctx = normalize_cdp_term("2025-26", "S1")
        self.assertEqual(ctx.canonical_term_label, "2025-26 Fall")
        self.assertIn(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL, ctx.warnings)

    def test_normalize_certificate_enum(self):
        ctx = normalize_certificate_term("2025-26", "SEMESTER_2")
        self.assertEqual(ctx.normalized_semester, "Spring")
        self.assertIn(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL, ctx.warnings)

    def test_normalize_advising_catalog_alignment(self):
        r = normalize_advising_term_label("2025 Fall")
        self.assertEqual(r.catalog_normalized_label, "2025 Fall")

    def test_normalize_advising_empty(self):
        r = normalize_advising_term_label("")
        self.assertIn(WARN_TERM_ADVISING_TERM_LABEL_EMPTY, r.warnings)

    def test_extract_course_audit_from_cdp(self):
        doc = SimpleNamespace(academic_year="2025-26", semester="Spring")
        req = SimpleNamespace(cdp_document=doc, audit_input_snapshot_json={}, audit_truth_snapshot_json={})
        ext = extract_course_audit_term(req)
        self.assertEqual(ext.source, "cdp_link")
        self.assertEqual(ext.canonical_term_label, "2025-26 Spring")

    def test_extract_course_audit_from_snapshot(self):
        req = SimpleNamespace(
            cdp_document=None,
            audit_input_snapshot_json={"doc": {"academic_year": "2025-26", "semester": "Fall"}},
            audit_truth_snapshot_json={},
        )
        ext = extract_course_audit_term(req)
        self.assertEqual(ext.source, "snapshot_json")
        self.assertIn(WARN_TERM_COURSE_AUDIT_FROM_SNAPSHOT_JSON, ext.warnings)

    def test_extract_course_audit_unknown(self):
        req = SimpleNamespace(cdp_document=None, audit_input_snapshot_json={}, audit_truth_snapshot_json={})
        ext = extract_course_audit_term(req)
        self.assertEqual(ext.source, "unknown")
        self.assertIn(WARN_TERM_COURSE_AUDIT_UNKNOWN_SOURCE, ext.warnings)

    def test_academic_operations_missing_metadata(self):
        task = SimpleNamespace(generation_metadata_json=None)
        h = extract_academic_operations_term_metadata(task)
        self.assertFalse(h.has_metadata)
        self.assertIn(WARN_TERM_ACADEMIC_OPERATIONS_METADATA_ABSENT, h.warnings)

    def test_academic_operations_with_label(self):
        task = SimpleNamespace(
            generation_metadata_json={"academic_term_label": "2025 Fall"},
        )
        h = extract_academic_operations_term_metadata(task)
        self.assertTrue(h.has_metadata)
        self.assertEqual(h.academic_term_label, "2025 Fall")
        self.assertEqual(h.catalog_normalized_term_label, "2025 Fall")


class ResolveLeadershipScopeSmokeTests(TestCase):
    """Ensure filter_context imports leadership_course_scope without breaking resolve."""

    def test_superuser_global_scope_for_filter_context(self):
        u = User.objects.create_superuser("obs_fc_su", "obs_fc_su@example.com", "x")
        scope = resolve_leadership_course_scope(u)
        fc = ObservatoryFilterContext.from_leadership_scope(scope)
        self.assertEqual(fc.scope_type, "GLOBAL")
        self.assertIsInstance(fc.course_codes, tuple)
