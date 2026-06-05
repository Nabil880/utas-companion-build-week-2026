"""Regression: seed_eece_curriculum_plans must not leave Computer Engineering without the canonical patch."""

from __future__ import annotations

from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from django.db.models import Q
from django.test import TestCase

from apps.advising.computer_engineering_canonical_apply import (
    apply_computer_engineering_canonical_patch,
    finalize_computer_engineering_plan_after_workbook_seed,
)
from apps.advising.data.computer_engineering_canonical import COMPUTER_ENGINEERING_CANONICAL_ROWS
from apps.advising.models import CurriculumPlan, CurriculumPlanCourse as CPC


def _pc(plan: CurriculumPlan, code: str) -> CPC | None:
    u = code.strip().upper()
    return plan.plan_courses.filter(Q(course__code=u) | Q(planned_course_code=u)).first()


class FinalizeComputerEngineeringHookTests(TestCase):
    """Unit tests for ``finalize_computer_engineering_plan_after_workbook_seed`` (seed post-step)."""

    @patch("apps.advising.computer_engineering_canonical_apply.apply_computer_engineering_canonical_patch")
    def test_finalize_calls_canonical_apply_for_ce_only(self, mock_apply):
        mock_apply.return_value = {"plans_considered": 1, "rows_written": 61, "rows_removed": 0, "canonical_count": 61}

        self.assertIsNone(
            finalize_computer_engineering_plan_after_workbook_seed(
                specialization="Electrical Engineering",
                curriculum_version="2026",
                dry_run=False,
            )
        )
        mock_apply.assert_not_called()

        self.assertIsNone(
            finalize_computer_engineering_plan_after_workbook_seed(
                specialization="Computer Engineering",
                curriculum_version="2026",
                dry_run=True,
            )
        )
        mock_apply.assert_not_called()

        out = finalize_computer_engineering_plan_after_workbook_seed(
            specialization="Computer Engineering",
            curriculum_version="2026",
            dry_run=False,
        )
        self.assertIsNotNone(out)
        mock_apply.assert_called_once_with(active_only=False, curriculum_version="2026")


class SeedComputerEngineeringCanonicalRegressionTests(TestCase):
    """Exact canonical tuple checks + persisted rows after apply (same outcome as post-seed finalize)."""

    def test_canonical_tuple_uses_math3121_and_four_credit_egco3230(self):
        by_code = {r.code: r for r in COMPUTER_ENGINEERING_CANONICAL_ROWS}
        self.assertIn("MATH3121", by_code)
        self.assertNotIn("MATH3120", by_code)
        self.assertEqual(by_code["MATH3121"].title, "ENGINEERING MATHEMATICS")
        self.assertEqual(by_code["EGCO3230"].credit_hours, 4)

    def test_post_canonical_patch_matches_seed_regression_expectations(self):
        plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="seed-reg-inner",
            title="CE seed regression inner",
            active=True,
        )
        apply_computer_engineering_canonical_patch(active_only=True)

        self.assertEqual(plan.plan_courses.count(), 61)

        for code in ("EGCO4160", "EGCO4161", "EGEC4160", "EGRM4100"):
            row = _pc(plan, code)
            self.assertIsNotNone(row, code)
            self.assertEqual(row.course_type_name, CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II)
            self.assertEqual(row.semester_in_level, CPC.SEMESTER_IN_LEVEL_1)

        for code in ("EGCO4260", "EGCO4261", "EGCO4262", "EGCO4263"):
            row = _pc(plan, code)
            self.assertIsNotNone(row, code)
            self.assertEqual(row.course_type_name, CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_III)
            self.assertEqual(row.semester_in_level, CPC.SEMESTER_IN_LEVEL_2)

        for code in ("UNCS2215", "UNPR2217", "UNGL2215"):
            row = _pc(plan, code)
            self.assertIsNotNone(row, code)
            self.assertEqual(row.course_type_name, CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE)

        m3121 = _pc(plan, "MATH3121")
        self.assertIsNotNone(m3121)
        self.assertEqual(m3121.entry_title, "ENGINEERING MATHEMATICS")

        eg3230 = _pc(plan, "EGCO3230")
        self.assertIsNotNone(eg3230)
        self.assertEqual(eg3230.credit_hours, 4)


EECE_WORKBOOK_DEFAULT = Path(settings.BASE_DIR) / "course details - EECEU.xlsx"


@skipUnless(EECE_WORKBOOK_DEFAULT.is_file(), f"Workbook not found: {EECE_WORKBOOK_DEFAULT}")
class SeedEeceWithWorkbookIntegrationTests(TestCase):
    """Optional: full seed command when the EECE workbook is present (CI may omit the file)."""

    def test_seed_eece_leaves_ce_plan_canonical_for_version(self):
        version = "seed-canonical-hook-test"
        call_command(
            "seed_eece_curriculum_plans",
            str(EECE_WORKBOOK_DEFAULT),
            curriculum_version=version,
            verbosity=0,
        )
        plan = CurriculumPlan.objects.get(specialization="Computer Engineering", curriculum_version=version)
        self.assertEqual(plan.plan_courses.count(), 61)

        eg4160 = _pc(plan, "EGCO4160")
        self.assertIsNotNone(eg4160)
        self.assertEqual(eg4160.course_type_name, CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II)
        eg3230 = _pc(plan, "EGCO3230")
        self.assertIsNotNone(eg3230)
        self.assertEqual(eg3230.credit_hours, 4)
