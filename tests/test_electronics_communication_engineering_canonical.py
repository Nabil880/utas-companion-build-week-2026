"""Electronics and Communication Engineering explicit canonical curriculum."""

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.advising.data.computer_engineering_canonical import COMPUTER_ENGINEERING_CANONICAL_ROWS
from apps.advising.data.electronics_communication_engineering_canonical import (
    ELECTRONICS_COMMUNICATION_ENGINEERING_CANONICAL_ROWS,
)
from apps.advising.data.shared_dfy_canonical import SHARED_DIPLOMA_FIRST_YEAR_CE_ECE_CANONICAL_ROWS
from apps.advising.electronics_communication_engineering_canonical_apply import (
    apply_electronics_communication_engineering_canonical_patch,
)
from apps.advising.electronics_communication_engineering_canonical_apply import (
    finalize_electronics_communication_engineering_plan_after_workbook_seed as finalize_ece,
)
from apps.advising.models import CurriculumPlan, CurriculumPlanCourse as CPC

User = get_user_model()


def _pc_row(plan: CurriculumPlan, code: str) -> CPC | None:
    u = code.strip().upper()
    return plan.plan_courses.filter(Q(course__code=u) | Q(planned_course_code=u)).first()


def _dfy_sem_credit_sum(plan: CurriculumPlan, semester_key: str) -> int:
    return sum(
        pc.credit_hours or 0
        for pc in plan.plan_courses.filter(
            level_bucket=CPC.LEVEL_BUCKET_DFY,
            semester_in_level=semester_key,
        )
    )


class SharedDfyConsistencyTests(TestCase):
    def test_shared_dfy_prefix_matches_computer_engineering(self):
        ce_prefix = COMPUTER_ENGINEERING_CANONICAL_ROWS[: len(SHARED_DIPLOMA_FIRST_YEAR_CE_ECE_CANONICAL_ROWS)]
        self.assertEqual(ce_prefix, SHARED_DIPLOMA_FIRST_YEAR_CE_ECE_CANONICAL_ROWS)


class DFYCanonicalCreditTotalsTests(TestCase):
    """Explicit DFY semester credit totals from shared canonical tuples."""

    def test_shared_dfy_semester_credit_totals_and_row_count(self):
        dfy = SHARED_DIPLOMA_FIRST_YEAR_CE_ECE_CANONICAL_ROWS
        self.assertEqual(len(dfy), 11)
        sem1 = sum(r.credit_hours for r in dfy if r.semester_in_level == CPC.SEMESTER_IN_LEVEL_1)
        sem2 = sum(r.credit_hours for r in dfy if r.semester_in_level == CPC.SEMESTER_IN_LEVEL_2)
        self.assertEqual(sem1, 18)
        self.assertEqual(sem2, 16)
        self.assertEqual(sem1 + sem2, 34)


class DFYPersistenceOnECEPlanTests(TestCase):
    """Canonical apply persists corrected DFY credits and prerequisites on the ECE plan."""

    def test_dfy_totals_and_sample_fields_after_apply(self):
        plan = CurriculumPlan.objects.create(
            specialization="Electronics and Communication Engineering",
            curriculum_version="ece-dfy-persist",
            title="ECE DFY",
            active=True,
        )
        apply_electronics_communication_engineering_canonical_patch(active_only=True)
        self.assertEqual(plan.plan_courses.count(), 62)

        self.assertEqual(_dfy_sem_credit_sum(plan, CPC.SEMESTER_IN_LEVEL_1), 18)
        self.assertEqual(_dfy_sem_credit_sum(plan, CPC.SEMESTER_IN_LEVEL_2), 16)
        self.assertEqual(_dfy_sem_credit_sum(plan, CPC.SEMESTER_IN_LEVEL_1) + _dfy_sem_credit_sum(plan, CPC.SEMESTER_IN_LEVEL_2), 34)

        self.assertEqual(_pc_row(plan, "EGCP1130").credit_hours, 3)

        chem = _pc_row(plan, "CHEM1120")
        self.assertIsNotNone(chem)
        self.assertEqual(chem.credit_hours, 4)

        eghs = _pc_row(plan, "EGHS1140")
        self.assertIsNotNone(eghs)
        self.assertEqual(eghs.credit_hours, 2)

        phys = _pc_row(plan, "PHYS1220")
        self.assertIsNotNone(phys)
        self.assertEqual(phys.credit_hours, 4)
        self.assertEqual(phys.prerequisite_code, "PHYS1110")

        math = _pc_row(plan, "MATH1202")
        self.assertIsNotNone(math)
        self.assertEqual(math.credit_hours, 3)
        self.assertEqual(math.prerequisite_code, "FPMP0003")

        self.assertEqual(_pc_row(plan, "UNEN1203").prerequisite_code, "UNEN1102")

        workshop = _pc_row(plan, "EGEW1210")
        self.assertIsNotNone(workshop)
        self.assertEqual(workshop.entry_title, "ENGINEERING WORKSHOP")


class ECEVsCESeparatePlanCourseRowsTests(TestCase):
    """Each specialization plan owns its own CurriculumPlanCourse rows (no shared persisted rows)."""

    def test_dfy_math1202_rows_are_distinct_instances_per_plan(self):
        ce_plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="sep-rows",
            title="CE",
            active=True,
        )
        ece_plan = CurriculumPlan.objects.create(
            specialization="Electronics and Communication Engineering",
            curriculum_version="sep-rows",
            title="ECE",
            active=True,
        )
        from apps.advising.computer_engineering_canonical_apply import apply_computer_engineering_canonical_patch

        apply_computer_engineering_canonical_patch(active_only=True)
        apply_electronics_communication_engineering_canonical_patch(active_only=True)

        ce_pc = _pc_row(ce_plan, "MATH1202")
        ece_pc = _pc_row(ece_plan, "MATH1202")
        self.assertIsNotNone(ce_pc)
        self.assertIsNotNone(ece_pc)
        self.assertNotEqual(ce_pc.pk, ece_pc.pk)
        self.assertEqual(ce_pc.plan_id, ce_plan.pk)
        self.assertEqual(ece_pc.plan_id, ece_plan.pk)


class ECECanonicalTupleTests(TestCase):
    def test_tuple_length(self):
        self.assertEqual(len(ELECTRONICS_COMMUNICATION_ENGINEERING_CANONICAL_ROWS), 62)

    def test_mapping_samples(self):
        by_code = {r.code: r for r in ELECTRONICS_COMMUNICATION_ENGINEERING_CANONICAL_ROWS}
        m = by_code["MATH2110"]
        self.assertEqual(m.level_bucket, CPC.LEVEL_BUCKET_DSY)
        self.assertEqual(m.semester_in_level, CPC.SEMESTER_IN_LEVEL_1)
        self.assertEqual(m.course_type_name, CPC.COURSE_TYPE_NAME_COLLEGE)
        self.assertEqual(m.title, "CALCULUS II")
        self.assertEqual(m.prerequisite_code, "MATH1202")
        self.assertEqual(m.corequisite_code, "")

        e2120 = by_code["EGEC2120"]
        self.assertEqual(e2120.prerequisite_code, "PHYS1220")
        self.assertEqual(e2120.corequisite_code, "EGEC2110")

        self.assertEqual(
            by_code["EGEC2240"].prerequisite_code,
            "EGEC2120 and EGEC2130",
        )

        self.assertEqual(by_code["MATH3121"].prerequisite_code, "MATH2110")

        self.assertEqual(by_code["EGEC3210"].prerequisite_code, "EGEC3130")

        stat = by_code["STAT4130"]
        self.assertEqual(stat.level_bucket, CPC.LEVEL_BUCKET_BACHELOR)
        self.assertEqual(stat.semester_in_level, CPC.SEMESTER_IN_LEVEL_1)
        self.assertEqual(stat.course_type_name, CPC.COURSE_TYPE_NAME_COLLEGE)
        self.assertEqual(stat.prerequisite_code, "MATH3121")

        self.assertEqual(by_code["EGEC4161"].course_type_name, CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II)
        self.assertEqual(by_code["EGEC4161"].title, "WIRELESS SENSOR NETWORKS")

        self.assertEqual(by_code["EGEL3263"].course_type_name, CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_III)


class ECECanonicalAllCreditsTests(TestCase):
    """Full ECE table defines credit_hours on every row; workbook MATH1200 → stored MATH1202."""

    def test_all_sixty_two_rows_have_credit_hours(self):
        rows = ELECTRONICS_COMMUNICATION_ENGINEERING_CANONICAL_ROWS
        self.assertEqual(len(rows), 62)
        for r in rows:
            self.assertIsNotNone(r.credit_hours, msg=r.code)

    def test_math2110_workbook_prerequisite_math1200_maps_to_math1202(self):
        m = next(r for r in ELECTRONICS_COMMUNICATION_ENGINEERING_CANONICAL_ROWS if r.code == "MATH2110")
        self.assertEqual(m.prerequisite_code, "MATH1202")

    def test_dfy_credit_samples(self):
        by_code = {r.code: r for r in ELECTRONICS_COMMUNICATION_ENGINEERING_CANONICAL_ROWS}
        self.assertEqual(by_code["CHEM1120"].credit_hours, 4)
        self.assertEqual(by_code["EGCP1130"].credit_hours, 3)
        self.assertEqual(by_code["EGHS1140"].credit_hours, 2)
        self.assertEqual(by_code["PHYS1220"].credit_hours, 4)

    def test_non_dfy_credit_samples_for_board_fixes(self):
        by_code = {r.code: r for r in ELECTRONICS_COMMUNICATION_ENGINEERING_CANONICAL_ROWS}
        self.assertEqual(by_code["MATH2110"].credit_hours, 3)
        self.assertEqual(by_code["EGEC2230"].credit_hours, 4)
        self.assertEqual(by_code["EGEC2250"].credit_hours, 3)
        self.assertEqual(by_code["MATH3121"].credit_hours, 3)
        self.assertEqual(by_code["EGEC3210"].credit_hours, 4)
        self.assertEqual(by_code["EGEC3240"].credit_hours, 3)
        self.assertEqual(by_code["EGEC3260"].credit_hours, 3)
        self.assertEqual(by_code["EGEC4130"].credit_hours, 3)
        self.assertEqual(by_code["EGEC4161"].credit_hours, 3)
        self.assertEqual(by_code["EGEC4240"].credit_hours, 3)
        self.assertEqual(by_code["EGEC4261"].credit_hours, 3)
        self.assertEqual(by_code["EGEC4262"].credit_hours, 3)
        self.assertEqual(by_code["EGEL3263"].credit_hours, 3)


class ECEUniversityElectivesNotPlainUniversityTests(TestCase):
    def test_ds_y_un_cs_is_university_elective(self):
        by_code = {r.code: r for r in ELECTRONICS_COMMUNICATION_ENGINEERING_CANONICAL_ROWS}
        self.assertEqual(by_code["UNCS2215"].course_type_name, CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE)


class ECEApplyPersistenceTests(TestCase):
    def test_apply_sets_rows_and_semester_buckets(self):
        plan = CurriculumPlan.objects.create(
            specialization="Electronics and Communication Engineering",
            curriculum_version="ece-unit",
            title="ECE unit",
            active=True,
        )
        apply_electronics_communication_engineering_canonical_patch(active_only=True)
        self.assertEqual(plan.plan_courses.count(), 62)

        m2110 = _pc_row(plan, "MATH2110")
        self.assertIsNotNone(m2110)
        self.assertEqual(m2110.semester_in_level, CPC.SEMESTER_IN_LEVEL_1)
        self.assertEqual(m2110.course_type_name, CPC.COURSE_TYPE_NAME_COLLEGE)

        eg4240 = _pc_row(plan, "EGEC2240")
        self.assertIsNotNone(eg4240)
        self.assertEqual(eg4240.prerequisite_code, "EGEC2120 and EGEC2130")

    def test_apply_removes_computer_engineering_only_rows_and_aligns_table(self):
        """ECE plans must not retain CE-specific codes after canonical finalization."""
        plan = CurriculumPlan.objects.create(
            specialization="Electronics and Communication Engineering",
            curriculum_version="ece-clean",
            title="ECE clean",
            active=True,
        )
        CPC.objects.create(
            plan=plan,
            course=None,
            planned_course_code="EGCO4160",
            planned_course_title="CLOUD COMPUTING",
            level_bucket=CPC.LEVEL_BUCKET_BACHELOR,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
            credit_hours=3,
            prerequisite_code="",
            corequisite_code="",
            course_type_category=CPC.derive_course_type_category(
                course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
                course_code="EGCO4160",
            ),
            requirement_type=CPC.derive_requirement_type(
                course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
                course_code="EGCO4160",
            ),
            display_order=0,
            active=True,
            available_for_next_projection_cycle=True,
        )
        apply_electronics_communication_engineering_canonical_patch(active_only=True)
        plan.refresh_from_db()
        self.assertFalse(plan.plan_courses.filter(planned_course_code="EGCO4160").exists())
        eg4110 = _pc_row(plan, "EGEC4110")
        self.assertIsNotNone(eg4110)
        self.assertEqual(eg4110.course_type_name, CPC.COURSE_TYPE_NAME_DEPARTMENT)


class ECESeedFinalizeEquivalenceTests(TestCase):
    """Mirror workbook finalize hook: same specialization/version hard-alignment as apply."""

    def test_finalize_matches_apply_for_version(self):
        plan = CurriculumPlan.objects.create(
            specialization="Electronics and Communication Engineering",
            curriculum_version="2026-seed",
            title="ECE",
            active=True,
        )
        finalize_ece(
            specialization="Electronics and Communication Engineering",
            curriculum_version="2026-seed",
            dry_run=False,
        )
        m = _pc_row(plan, "MATH2110")
        self.assertIsNotNone(m)
        self.assertEqual(m.prerequisite_code, "MATH1202")
        self.assertEqual(m.corequisite_code, "")


class ComputerEngineeringUnchangedAfterECEApplyTests(TestCase):
    def test_ce_plan_not_mutated_by_ece_apply(self):
        ce_plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="iso-ce",
            title="CE",
            active=True,
        )
        from apps.advising.computer_engineering_canonical_apply import apply_computer_engineering_canonical_patch

        apply_computer_engineering_canonical_patch(active_only=True)
        self.assertEqual(ce_plan.plan_courses.count(), 61)
        self.assertIsNotNone(_pc_row(ce_plan, "EGCO4160"))

        apply_electronics_communication_engineering_canonical_patch(active_only=True)
        ce_plan.refresh_from_db()
        self.assertEqual(ce_plan.plan_courses.count(), 61)
        egco4160 = _pc_row(ce_plan, "EGCO4160")
        self.assertIsNotNone(egco4160)
        self.assertEqual(egco4160.course_type_name, CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II)
        self.assertFalse(ce_plan.plan_courses.filter(planned_course_code="EGEC4110").exists())
        self.assertFalse(ce_plan.plan_courses.filter(course__code="EGEC4110").exists())


class ECESeedFinalizeHookTests(TestCase):
    def test_finalize_calls_apply_only_for_ece_specialization(self):
        from unittest.mock import patch

        with patch(
            "apps.advising.electronics_communication_engineering_canonical_apply.apply_electronics_communication_engineering_canonical_patch"
        ) as mock_apply:
            mock_apply.return_value = {"plans_considered": 1}
            self.assertIsNone(finalize_ece(specialization="Computer Engineering", curriculum_version="2026", dry_run=False))
            mock_apply.assert_not_called()

            finalize_ece(specialization="Electronics and Communication Engineering", curriculum_version="2026", dry_run=False)
            mock_apply.assert_called_once_with(active_only=False, curriculum_version="2026")


class ECECurriculumBoardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        manager_role, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.user = User.objects.create_user(username="ece_board_mgr", password="pass123")
        StaffProfile.objects.create(user=cls.user, name="Mgr", email="mgr@example.com", role=manager_role, branch="MUSCAT", unit="EECE")
        cls.plan = CurriculumPlan.objects.create(
            specialization="Electronics and Communication Engineering",
            curriculum_version="2026-board",
            title="ECE Board",
            active=True,
            created_by=cls.user,
            updated_by=cls.user,
        )
        apply_electronics_communication_engineering_canonical_patch(active_only=True)

    def test_board_semesters_not_other(self):
        self.client.login(username="ece_board_mgr", password="pass123")
        resp = self.client.get(reverse("advising_curriculum_management") + f"?plan={self.plan.pk}")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-semester="SEM1"')
        self.assertContains(resp, 'data-semester="SEM2"')

    def test_board_has_no_placeholder_dash_credit_pills(self):
        self.client.login(username="ece_board_mgr", password="pass123")
        resp = self.client.get(reverse("advising_curriculum_management") + f"?plan={self.plan.pk}")
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "— cr")

    def test_every_row_has_board_credit_hours(self):
        missing = [pc.entry_code for pc in self.plan.plan_courses.all() if pc.board_credit_hours is None]
        self.assertEqual(missing, [])
