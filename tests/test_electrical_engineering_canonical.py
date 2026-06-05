"""Electrical Engineering explicit canonical curriculum."""

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.advising.data.electrical_engineering_canonical import (
    ELECTRICAL_ENGINEERING_CANONICAL_ROWS,
    ELECTRICAL_ENGINEERING_SPECIALIZATION,
)
from apps.advising.data.shared_dfy_canonical import SHARED_DIPLOMA_FIRST_YEAR_CE_ECE_CANONICAL_ROWS
from apps.advising.electronics_communication_engineering_canonical_apply import (
    apply_electronics_communication_engineering_canonical_patch,
)
from apps.advising.electrical_engineering_canonical_apply import (
    apply_electrical_engineering_canonical_patch,
    finalize_electrical_engineering_plan_after_workbook_seed,
)
from apps.advising.models import CurriculumPlan, CurriculumPlanCourse as CPC

User = get_user_model()

_ECE_ONLY_BLEED_CODES = (
    "EGEC2230",
    "EGEC3210",
    "EGEC4110",
    "EGEC4120",
    "EGEC4130",
    "EGEC4210",
    "EGEC4220",
    "EGEC4240",
    "EGEC4261",
    "EGEC4262",
)

_CE_ONLY_BLEED_CODES = (
    "EGCO4160",
)


def _pc_row(plan: CurriculumPlan, code: str) -> CPC | None:
    u = code.strip().upper()
    return plan.plan_courses.filter(Q(course__code=u) | Q(planned_course_code=u)).first()


def _count_level_sem(plan: CurriculumPlan, level_bucket: str, semester_key: str) -> int:
    return plan.plan_courses.filter(level_bucket=level_bucket, semester_in_level=semester_key).count()


class ElectricalEngineeringCanonicalTupleTests(TestCase):
    def test_canonical_has_sixty_one_rows(self):
        self.assertEqual(len(ELECTRICAL_ENGINEERING_CANONICAL_ROWS), 61)

    def test_every_row_has_credit_hours(self):
        for r in ELECTRICAL_ENGINEERING_CANONICAL_ROWS:
            self.assertIsNotNone(r.credit_hours, msg=r.code)

    def test_dfy_prefix_matches_shared_tuple(self):
        prefix = ELECTRICAL_ENGINEERING_CANONICAL_ROWS[: len(SHARED_DIPLOMA_FIRST_YEAR_CE_ECE_CANONICAL_ROWS)]
        self.assertEqual(prefix, SHARED_DIPLOMA_FIRST_YEAR_CE_ECE_CANONICAL_ROWS)

    def test_math2110_prerequisite_maps_workbook_math1200_to_math1202(self):
        m = next(r for r in ELECTRICAL_ENGINEERING_CANONICAL_ROWS if r.code == "MATH2110")
        self.assertEqual(m.prerequisite_code, "MATH1202")

    def test_four_credit_rows(self):
        by_code = {r.code: r for r in ELECTRICAL_ENGINEERING_CANONICAL_ROWS}
        self.assertEqual(by_code["EGEL3210"].credit_hours, 4)
        self.assertEqual(by_code["EGEL4210"].credit_hours, 4)

    def test_non_dfy_three_credits_except_four_credit_courses(self):
        over = [
            r
            for r in ELECTRICAL_ENGINEERING_CANONICAL_ROWS
            if r.level_bucket != CPC.LEVEL_BUCKET_DFY and r.credit_hours not in (3, 4)
        ]
        self.assertEqual(over, [])

        four_codes = {r.code for r in ELECTRICAL_ENGINEERING_CANONICAL_ROWS if r.credit_hours == 4}
        self.assertEqual(four_codes, {"CHEM1120", "PHYS1220", "EGEL3210", "EGEL4210"})


class ElectricalEngineeringApplyPersistenceTests(TestCase):
    def setUp(self):
        self.plan = CurriculumPlan.objects.create(
            specialization=ELECTRICAL_ENGINEERING_SPECIALIZATION,
            curriculum_version="ee-unit",
            title="EE unit",
            active=True,
        )
        apply_electrical_engineering_canonical_patch(active_only=True)

    def test_plan_has_sixty_one_rows(self):
        self.assertEqual(self.plan.plan_courses.count(), 61)

    def test_counts_by_level(self):
        qs = self.plan.plan_courses.all()
        self.assertEqual(qs.filter(level_bucket=CPC.LEVEL_BUCKET_DFY).count(), 11)
        self.assertEqual(qs.filter(level_bucket=CPC.LEVEL_BUCKET_DSY).count(), 19)
        self.assertEqual(qs.filter(level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA).count(), 14)
        self.assertEqual(qs.filter(level_bucket=CPC.LEVEL_BUCKET_BACHELOR).count(), 17)

    def test_counts_by_level_and_semester(self):
        p = self.plan
        self.assertEqual(_count_level_sem(p, CPC.LEVEL_BUCKET_DFY, CPC.SEMESTER_IN_LEVEL_1), 6)
        self.assertEqual(_count_level_sem(p, CPC.LEVEL_BUCKET_DFY, CPC.SEMESTER_IN_LEVEL_2), 5)
        self.assertEqual(_count_level_sem(p, CPC.LEVEL_BUCKET_DSY, CPC.SEMESTER_IN_LEVEL_1), 5)
        self.assertEqual(_count_level_sem(p, CPC.LEVEL_BUCKET_DSY, CPC.SEMESTER_IN_LEVEL_2), 14)
        self.assertEqual(_count_level_sem(p, CPC.LEVEL_BUCKET_ADV_DIPLOMA, CPC.SEMESTER_IN_LEVEL_1), 6)
        self.assertEqual(_count_level_sem(p, CPC.LEVEL_BUCKET_ADV_DIPLOMA, CPC.SEMESTER_IN_LEVEL_2), 8)
        self.assertEqual(_count_level_sem(p, CPC.LEVEL_BUCKET_BACHELOR, CPC.SEMESTER_IN_LEVEL_1), 9)
        self.assertEqual(_count_level_sem(p, CPC.LEVEL_BUCKET_BACHELOR, CPC.SEMESTER_IN_LEVEL_2), 8)

    def test_board_credit_hours_on_every_row(self):
        missing = [pc.entry_code for pc in self.plan.plan_courses.all() if pc.board_credit_hours is None]
        self.assertEqual(missing, [])

    def test_dfy_credit_samples(self):
        self.assertEqual(_pc_row(self.plan, "CHEM1120").credit_hours, 4)
        self.assertEqual(_pc_row(self.plan, "EGHS1140").credit_hours, 2)
        self.assertEqual(_pc_row(self.plan, "PHYS1220").credit_hours, 4)
        m2 = _pc_row(self.plan, "MATH1202")
        self.assertEqual(m2.credit_hours, 3)
        self.assertEqual(m2.prerequisite_code, "FPMP0003")
        self.assertEqual(_pc_row(self.plan, "UNEN1203").prerequisite_code, "UNEN1102")

    def test_prerequisite_snapshot_samples(self):
        self.assertEqual(_pc_row(self.plan, "MATH2110").prerequisite_code, "MATH1202")
        self.assertEqual(_pc_row(self.plan, "EGEL2110").prerequisite_code, "PHYS1220")
        self.assertEqual(_pc_row(self.plan, "EGEL2120").prerequisite_code, "PHYS1220")
        self.assertEqual(_pc_row(self.plan, "EGEL2130").prerequisite_code, "PHYS1220")
        self.assertEqual(_pc_row(self.plan, "EGEL2210").prerequisite_code, "EGEL2110")
        self.assertEqual(_pc_row(self.plan, "EGEC2220").prerequisite_code, "EGEL2120")
        self.assertEqual(_pc_row(self.plan, "EGEL2220").prerequisite_code, "EGEL2110")
        self.assertEqual(_pc_row(self.plan, "EGEC2240").prerequisite_code, "EGEL2120")
        self.assertEqual(_pc_row(self.plan, "EGEL2230").prerequisite_code, "EGEL2110")
        self.assertEqual(_pc_row(self.plan, "MATH3121").prerequisite_code, "MATH2110")
        self.assertEqual(_pc_row(self.plan, "EGEL3110").prerequisite_code, "EGEL2110")
        self.assertEqual(_pc_row(self.plan, "EGEL3120").prerequisite_code, "EGEL2220")
        self.assertEqual(_pc_row(self.plan, "EGEL3130").prerequisite_code, "EGEL2210")
        self.assertEqual(_pc_row(self.plan, "EGCO2220").prerequisite_code, "EGEC2220")
        self.assertEqual(_pc_row(self.plan, "EGEL3210").prerequisite_code, "EGEL3120")
        self.assertEqual(_pc_row(self.plan, "EGEL3220").prerequisite_code, "MATH3121")
        self.assertEqual(_pc_row(self.plan, "EGEL3230").prerequisite_code, "EGEL2210")
        self.assertEqual(_pc_row(self.plan, "EGEL3240").prerequisite_code, "EGEL2230")
        self.assertEqual(_pc_row(self.plan, "EGEL3260").prerequisite_code, "EGEL2130")
        self.assertEqual(_pc_row(self.plan, "EGEL3263").prerequisite_code, "EGEC2220")
        self.assertEqual(_pc_row(self.plan, "STAT4130").prerequisite_code, "MATH3121")
        self.assertEqual(_pc_row(self.plan, "EGEL4110").prerequisite_code, "EGEL3230")
        self.assertEqual(_pc_row(self.plan, "EGEL4130").prerequisite_code, "EGEL3240")
        self.assertEqual(_pc_row(self.plan, "EGEL4161").prerequisite_code, "EGEL3230")
        self.assertEqual(_pc_row(self.plan, "EGEL4162").prerequisite_code, "EGEL3230")
        self.assertEqual(_pc_row(self.plan, "EGEL4210").prerequisite_code, "EGEL3230")
        self.assertEqual(_pc_row(self.plan, "EGEL4220").prerequisite_code, "EGEL3230")
        self.assertEqual(_pc_row(self.plan, "EGEL4230").prerequisite_code, "EGEL4130")
        self.assertEqual(_pc_row(self.plan, "EGEL4260").prerequisite_code, "EGEL3230")

    def test_no_ece_specific_codes_on_plan(self):
        for code in _ECE_ONLY_BLEED_CODES:
            self.assertIsNone(_pc_row(self.plan, code), msg=code)

    def test_no_ce_specific_codes_on_plan(self):
        for code in _CE_ONLY_BLEED_CODES:
            self.assertIsNone(_pc_row(self.plan, code), msg=code)


class ElectricalEngineeringSeparatePlanCourseRowsTests(TestCase):
    """EE plan owns its own CurriculumPlanCourse rows (including DFY); not shared with CE."""

    def test_math1202_distinct_from_computer_engineering_plan(self):
        from apps.advising.computer_engineering_canonical_apply import apply_computer_engineering_canonical_patch

        ce_plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="same-v",
            title="CE",
            active=True,
        )
        ee_plan = CurriculumPlan.objects.create(
            specialization=ELECTRICAL_ENGINEERING_SPECIALIZATION,
            curriculum_version="same-v",
            title="EE",
            active=True,
        )
        apply_computer_engineering_canonical_patch(active_only=True)
        apply_electrical_engineering_canonical_patch(active_only=True)

        ce_pc = _pc_row(ce_plan, "MATH1202")
        ee_pc = _pc_row(ee_plan, "MATH1202")
        self.assertIsNotNone(ce_pc)
        self.assertIsNotNone(ee_pc)
        self.assertNotEqual(ce_pc.pk, ee_pc.pk)


class ElectricalEngineeringDoesNotMutateOtherSpecsTests(TestCase):
    def test_ce_and_ece_row_counts_unchanged_after_ee_apply(self):
        from apps.advising.computer_engineering_canonical_apply import apply_computer_engineering_canonical_patch

        ce = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="iso",
            title="CE",
            active=True,
        )
        ece = CurriculumPlan.objects.create(
            specialization="Electronics and Communication Engineering",
            curriculum_version="iso",
            title="ECE",
            active=True,
        )
        apply_computer_engineering_canonical_patch(active_only=True)
        apply_electronics_communication_engineering_canonical_patch(active_only=True)
        self.assertEqual(ce.plan_courses.count(), 61)
        self.assertEqual(ece.plan_courses.count(), 62)

        apply_electrical_engineering_canonical_patch(active_only=True)
        ce.refresh_from_db()
        ece.refresh_from_db()
        self.assertEqual(ce.plan_courses.count(), 61)
        self.assertEqual(ece.plan_courses.count(), 62)
        self.assertIsNotNone(_pc_row(ce, "EGCO4160"))
        self.assertIsNotNone(_pc_row(ece, "EGEC2230"))


class ElectricalEngineeringFinalizeHookTests(TestCase):
    def test_finalize_no_op_wrong_specialization(self):
        from unittest.mock import patch

        with patch(
            "apps.advising.electrical_engineering_canonical_apply.apply_electrical_engineering_canonical_patch"
        ) as mock_apply:
            self.assertIsNone(
                finalize_electrical_engineering_plan_after_workbook_seed(
                    specialization="Computer Engineering",
                    curriculum_version="2026",
                    dry_run=False,
                )
            )
            mock_apply.assert_not_called()

            finalize_electrical_engineering_plan_after_workbook_seed(
                specialization=ELECTRICAL_ENGINEERING_SPECIALIZATION,
                curriculum_version="2026",
                dry_run=False,
            )
            mock_apply.assert_called_once_with(active_only=False, curriculum_version="2026")


class ElectricalEngineeringCurriculumBoardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        manager_role, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.user = User.objects.create_user(username="ee_board_user", password="pass123")
        StaffProfile.objects.create(user=cls.user, name="Mgr", email="mgr@ee.example.com", role=manager_role, branch="MUSCAT", unit="EECE")
        cls.plan = CurriculumPlan.objects.create(
            specialization=ELECTRICAL_ENGINEERING_SPECIALIZATION,
            curriculum_version="2026-ee-board",
            title="EE Board",
            active=True,
            created_by=cls.user,
            updated_by=cls.user,
        )
        apply_electrical_engineering_canonical_patch(active_only=True)

    def test_semester_groups_not_other(self):
        self.client.login(username="ee_board_user", password="pass123")
        resp = self.client.get(reverse("advising_curriculum_management") + f"?plan={self.plan.pk}")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-semester="SEM1"')
        self.assertContains(resp, 'data-semester="SEM2"')

    def test_no_placeholder_credit_pills(self):
        self.client.login(username="ee_board_user", password="pass123")
        resp = self.client.get(reverse("advising_curriculum_management") + f"?plan={self.plan.pk}")
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "— cr")
