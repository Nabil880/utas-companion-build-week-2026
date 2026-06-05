"""Unit tests for rules-first projection helpers (no legacy staging assumptions)."""

from decimal import Decimal
from unittest.mock import MagicMock

from django.test import SimpleTestCase

from apps.advising.models import CurriculumPlanCourse as CPC
from apps.advising.projection_rules_engine import (
    MODE_CURRENT_LEVEL_ONLY,
    MODE_MIXING,
    MODE_PROGRESSION,
    MIXING_HIGH_GPA_MAX_COURSES,
    MIXING_HIGH_GPA_MAX_CREDITS,
    MIXING_LOW_GPA_MAX_COURSES,
    MIXING_LOW_GPA_MAX_CREDITS,
    TARGET_CREDITS_NORMAL,
    cap_params,
    determine_mode,
    elective_bucket_key,
    is_required_curriculum_row,
    max_elective_slots_for_normalized_level,
    prerequisites_relaxed_for_ordered_row,
    prerequisites_satisfied_from_snapshot,
    remaining_obligation_count,
    unconsumed_buckets,
)


class ProjectionRulesEngineHelpersTests(SimpleTestCase):
    def test_determine_mode_spec_thresholds(self):
        self.assertEqual(determine_mode(0), MODE_PROGRESSION)
        self.assertEqual(determine_mode(1), MODE_MIXING)
        self.assertEqual(determine_mode(3), MODE_MIXING)
        self.assertEqual(determine_mode(4), MODE_CURRENT_LEVEL_ONLY)

    def test_elective_bucket_key_workbook_types(self):
        pc = MagicMock()
        pc.course_type_name = CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE
        pc.level_bucket = CPC.LEVEL_BUCKET_DSY
        pc.semester_in_level = CPC.SEMESTER_IN_LEVEL_1
        self.assertEqual(elective_bucket_key(pc), "DSY_UE")

    def test_requirement_type_only_elective_infer_ds_y_bucket(self):
        pc = MagicMock(spec=CPC)
        pc.course_type_name = ""
        pc.level_bucket = CPC.LEVEL_BUCKET_DSY
        pc.semester_in_level = CPC.SEMESTER_IN_LEVEL_1
        pc.requirement_type = CPC.REQUIREMENT_ELECTIVE
        self.assertEqual(elective_bucket_key(pc), "DSY_UE")
        self.assertFalse(is_required_curriculum_row(pc))


class ProjectionRulesPhase1PolicyTests(SimpleTestCase):
    def test_cap_params_mixing_gpa_threshold_inclusive_at_three(self):
        mx, nc = cap_params(mode=MODE_MIXING, probation=False, level_gpa=Decimal("2.99"))
        self.assertEqual(mx, MIXING_LOW_GPA_MAX_CREDITS)
        self.assertEqual(nc, MIXING_LOW_GPA_MAX_COURSES)
        mx, nc = cap_params(mode=MODE_MIXING, probation=False, level_gpa=Decimal("3.00"))
        self.assertEqual(mx, MIXING_HIGH_GPA_MAX_CREDITS)
        self.assertEqual(nc, MIXING_HIGH_GPA_MAX_COURSES)
        mx, nc = cap_params(mode=MODE_MIXING, probation=False, level_gpa=Decimal("3.50"))
        self.assertEqual(mx, MIXING_HIGH_GPA_MAX_CREDITS)
        self.assertEqual(nc, MIXING_HIGH_GPA_MAX_COURSES)

    def test_cap_params_normal_mode_uses_eighteen_credit_target(self):
        mx, nc = cap_params(mode=MODE_PROGRESSION, probation=False, level_gpa=Decimal("3.00"))
        self.assertEqual(mx, TARGET_CREDITS_NORMAL)
        self.assertEqual(nc, 6)

    def test_diploma_first_year_university_elective_has_no_bucket(self):
        pc = MagicMock(spec=CPC)
        pc.course_type_name = CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE
        pc.level_bucket = CPC.LEVEL_BUCKET_DFY
        pc.semester_in_level = CPC.SEMESTER_IN_LEVEL_1
        pc.requirement_type = CPC.REQUIREMENT_ELECTIVE
        self.assertIsNone(elective_bucket_key(pc))

    def test_max_elective_slots_by_level(self):
        self.assertEqual(max_elective_slots_for_normalized_level("DIPLOMA"), 0)
        self.assertEqual(max_elective_slots_for_normalized_level("DSY"), 1)
        self.assertEqual(max_elective_slots_for_normalized_level("ADVANCED_DIPLOMA"), 1)
        self.assertEqual(max_elective_slots_for_normalized_level("BACHELOR"), 2)

    def _row(
        self,
        *,
        level_bucket: str,
        course_type_name: str,
        semester_in_level: str = CPC.SEMESTER_IN_LEVEL_1,
        requirement_type: str = CPC.REQUIREMENT_SPECIALIZATION,
        active: bool = True,
        available_for_next_projection_cycle: bool = True,
        display_order: int = 0,
        pk: int = 0,
    ):
        m = MagicMock(spec=CPC)
        m.level_bucket = level_bucket
        m.course_type_name = course_type_name
        m.semester_in_level = semester_in_level
        m.requirement_type = requirement_type
        m.active = active
        m.available_for_next_projection_cycle = available_for_next_projection_cycle
        m.display_order = display_order
        m.pk = pk
        return m

    def test_remaining_obligation_bachelor_two_elective_buckets_two_obligations(self):
        rows = [
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_BACHELOR,
                course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
                semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
                display_order=1,
                pk=1,
            ),
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_BACHELOR,
                course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_III,
                semester_in_level=CPC.SEMESTER_IN_LEVEL_2,
                display_order=2,
                pk=2,
            ),
        ]
        n = remaining_obligation_count(rows, passed_codes=set(), registered_codes=set())
        self.assertEqual(n, 2)

    def test_advanced_diploma_multiple_elective_rows_one_slot(self):
        rows = [
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
                course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
                semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
                display_order=1,
                pk=50,
            ),
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
                course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
                semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
                display_order=2,
                pk=51,
            ),
        ]
        n = remaining_obligation_count(rows, passed_codes=set(), registered_codes=set())
        self.assertEqual(n, 1)

    def test_remaining_obligation_required_plus_elective_slots(self):
        rows = [
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_BACHELOR,
                course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
                display_order=1,
                pk=10,
            ),
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_BACHELOR,
                course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
                display_order=2,
                pk=11,
            ),
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_BACHELOR,
                course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
                semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
                display_order=3,
                pk=12,
            ),
        ]
        n = remaining_obligation_count(rows, passed_codes=set(), registered_codes=set())
        self.assertEqual(n, 3)

    def test_elective_passed_does_not_add_obligation(self):
        rows = [
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_DSY,
                course_type_name=CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
                display_order=1,
                pk=20,
            ),
        ]
        m = rows[0]
        m.entry_code = "UE101"
        n = remaining_obligation_count(rows, passed_codes={"UE101"}, registered_codes=set())
        self.assertEqual(n, 0)

    def test_elective_registered_does_not_add_obligation(self):
        rows = [
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_DSY,
                course_type_name=CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
                display_order=1,
                pk=21,
            ),
        ]
        rows[0].entry_code = "UE102"
        n = remaining_obligation_count(rows, passed_codes=set(), registered_codes={"UE102"})
        self.assertEqual(n, 0)

    def test_mixing_trigger_four_or_more_current_level_obligations(self):
        rows = [
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_BACHELOR,
                course_type_name=CPC.COURSE_TYPE_NAME_COLLEGE,
                display_order=i,
                pk=30 + i,
            )
            for i in range(4)
        ]
        n = remaining_obligation_count(rows, passed_codes=set(), registered_codes=set())
        self.assertEqual(n, 4)
        self.assertEqual(determine_mode(n), MODE_CURRENT_LEVEL_ONLY)
        rows3 = rows[:3]
        n3 = remaining_obligation_count(rows3, passed_codes=set(), registered_codes=set())
        self.assertEqual(n3, 3)
        self.assertEqual(determine_mode(n3), MODE_MIXING)

    def test_unconsumed_buckets_advanced_diploma_at_most_one_slot(self):
        rows = [
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
                course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
                display_order=1,
                pk=60,
            ),
            self._row(
                level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
                course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
                display_order=2,
                pk=61,
            ),
        ]
        rows[0].entry_code = "ADEL1"
        rows[1].entry_code = "ADEL2"
        u = unconsumed_buckets(rows, passed_codes=set(), registered_codes=set())
        self.assertEqual(len(u), 1)

    def test_prerequisite_satisfied_from_snapshot_passed(self):
        pc = MagicMock()
        pc.prerequisite_code = "MATH1000"
        ok, missing = prerequisites_satisfied_from_snapshot(pc, {"MATH1000"})
        self.assertTrue(ok)
        self.assertEqual(missing, [])

    def test_prerequisite_missing_from_snapshot(self):
        pc = MagicMock()
        pc.prerequisite_code = "PHYS2000"
        ok, missing = prerequisites_satisfied_from_snapshot(pc, set())
        self.assertFalse(ok)
        self.assertEqual(missing, ["PHYS2000"])

    def test_prerequisite_relaxed_corequisite_later_in_order(self):
        pc = MagicMock()
        pc.prerequisite_code = "LAB1000"
        pc.corequisite_code = "LAB1000"
        ok, missing, same = prerequisites_relaxed_for_ordered_row(
            pc,
            satisfied_base=set(),
            future_ordered_codes={"LAB1000"},
            policy_flags={"same_semester_exception_allowed": False},
        )
        self.assertTrue(ok)
        self.assertTrue(same)
        self.assertEqual(missing, [])
