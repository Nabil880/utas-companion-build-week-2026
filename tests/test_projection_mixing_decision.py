"""Unit tests for mixing cap metadata (transparent GPA sources; rules unchanged)."""

from decimal import Decimal

from django.test import SimpleTestCase, TestCase

from apps.advising.projection_rules_engine import (
    MODE_CURRENT_LEVEL_ONLY,
    MODE_MIXING,
    MODE_PROGRESSION,
    MIXING_GPA_THRESHOLD,
    MIXING_HIGH_GPA_MAX_COURSES,
    MIXING_HIGH_GPA_MAX_CREDITS,
    MIXING_LOW_GPA_MAX_COURSES,
    MIXING_LOW_GPA_MAX_CREDITS,
    PROBATION_MAX_CREDITS,
    TARGET_CREDITS_NORMAL,
    build_mixing_decision_metadata,
    cap_params,
    count_predicted_by_projection_category,
)


class CapParamsTests(SimpleTestCase):
    def test_mixing_below_threshold_cap(self):
        cr, nc = cap_params(mode=MODE_MIXING, probation=False, level_gpa=Decimal("2.99"))
        self.assertEqual(cr, MIXING_LOW_GPA_MAX_CREDITS)
        self.assertEqual(nc, MIXING_LOW_GPA_MAX_COURSES)

    def test_mixing_exactly_three_point_zero_cap(self):
        cr, nc = cap_params(mode=MODE_MIXING, probation=False, level_gpa=Decimal("3.0"))
        self.assertEqual(cr, MIXING_HIGH_GPA_MAX_CREDITS)
        self.assertEqual(nc, MIXING_HIGH_GPA_MAX_COURSES)

    def test_mixing_above_threshold_cap(self):
        cr, nc = cap_params(mode=MODE_MIXING, probation=False, level_gpa=Decimal("3.41"))
        self.assertEqual(cr, MIXING_HIGH_GPA_MAX_CREDITS)
        self.assertEqual(nc, MIXING_HIGH_GPA_MAX_COURSES)

    def test_progression_uses_normal_target(self):
        cr, nc = cap_params(mode=MODE_PROGRESSION, probation=False, level_gpa=Decimal("2.00"))
        self.assertEqual(cr, TARGET_CREDITS_NORMAL)
        self.assertEqual(nc, 6)

    def test_probation_overrides_mixing(self):
        cr, nc = cap_params(mode=MODE_MIXING, probation=True, level_gpa=Decimal("4.0"))
        self.assertEqual(cr, PROBATION_MAX_CREDITS)
        self.assertEqual(nc, 99)


class MixingDecisionMetadataTests(SimpleTestCase):
    def test_displayed_below_optimistic_shows_explanation(self):
        md = build_mixing_decision_metadata(
            mode=MODE_MIXING,
            obligations_before=2,
            included_predictions=[
                {"projection_category": "current_level_required"},
                {"projection_category": "mixing_next_level_required"},
            ],
            displayed_level_gpa=Decimal("2.92"),
            optimistic_level_gpa=Decimal("3.12"),
            mixing_threshold=MIXING_GPA_THRESHOLD,
            max_credits=MIXING_HIGH_GPA_MAX_CREDITS,
            max_courses=MIXING_HIGH_GPA_MAX_COURSES,
            registered_codes_for_optimistic_gpa=["EGCO3120"],
            probation=False,
        )
        self.assertEqual(md["projection_mode"], "mixing")
        self.assertIn("Displayed Level GPA", md["cap_explanation"])
        self.assertIn("3.12", md["cap_explanation"])
        self.assertTrue(md["current_registered_assumed_passed"])

    def test_both_gp_as_low_band(self):
        md = build_mixing_decision_metadata(
            mode=MODE_MIXING,
            obligations_before=3,
            included_predictions=[],
            displayed_level_gpa=Decimal("2.80"),
            optimistic_level_gpa=Decimal("2.85"),
            mixing_threshold=MIXING_GPA_THRESHOLD,
            max_credits=MIXING_LOW_GPA_MAX_CREDITS,
            max_courses=MIXING_LOW_GPA_MAX_COURSES,
            registered_codes_for_optimistic_gpa=[],
            probation=False,
        )
        self.assertEqual(md["cap_reason"], "mixing_low_gpa_band")
        self.assertIn("below", md["cap_explanation"])

    def test_progression_not_mixing(self):
        md = build_mixing_decision_metadata(
            mode=MODE_PROGRESSION,
            obligations_before=0,
            included_predictions=[{"projection_category": "progression_next_level_required"}],
            displayed_level_gpa=Decimal("3.10"),
            optimistic_level_gpa=Decimal("3.10"),
            mixing_threshold=MIXING_GPA_THRESHOLD,
            max_credits=TARGET_CREDITS_NORMAL,
            max_courses=6,
            registered_codes_for_optimistic_gpa=[],
            probation=False,
        )
        self.assertEqual(md["projection_mode"], "progression")
        self.assertEqual(md["cap_reason"], "progression")
        self.assertIn("Progression", md["cap_explanation"])

    def test_current_level_only_focus(self):
        md = build_mixing_decision_metadata(
            mode=MODE_CURRENT_LEVEL_ONLY,
            obligations_before=4,
            included_predictions=[{"projection_category": "current_level_required"}],
            displayed_level_gpa=Decimal("2.50"),
            optimistic_level_gpa=Decimal("2.50"),
            mixing_threshold=MIXING_GPA_THRESHOLD,
            max_credits=TARGET_CREDITS_NORMAL,
            max_courses=6,
            registered_codes_for_optimistic_gpa=[],
            probation=False,
        )
        self.assertEqual(md["projection_mode"], "current_level_only")
        self.assertEqual(md["cap_reason"], "current_level_focus")


class CountPredictedTests(SimpleTestCase):
    def test_counts(self):
        cur, nxt = count_predicted_by_projection_category(
            [
                {"projection_category": "current_level_elective"},
                {"projection_category": "current_level_required"},
                {"projection_category": "mixing_next_level_required"},
                {"projection_category": "progression_next_level_elective"},
            ]
        )
        self.assertEqual(cur, 2)
        self.assertEqual(nxt, 2)


# TestCase with DB left unused — keeps discoverability with rest of suite
class MixingDecisionModuleSmokeTests(TestCase):
    def test_high_band_metadata_matches_caps(self):
        md = build_mixing_decision_metadata(
            mode=MODE_MIXING,
            obligations_before=1,
            included_predictions=[],
            displayed_level_gpa=None,
            optimistic_level_gpa=Decimal("3.0"),
            mixing_threshold=MIXING_GPA_THRESHOLD,
            max_credits=MIXING_HIGH_GPA_MAX_CREDITS,
            max_courses=MIXING_HIGH_GPA_MAX_COURSES,
            registered_codes_for_optimistic_gpa=[],
            probation=False,
        )
        self.assertEqual(md["credit_cap"], str(MIXING_HIGH_GPA_MAX_CREDITS))
        self.assertEqual(md["course_count_cap"], MIXING_HIGH_GPA_MAX_COURSES)
