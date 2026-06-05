"""Computer Engineering canonical workbook alignment (explicit table, no heuristics)."""

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.advising.computer_engineering_canonical_apply import apply_computer_engineering_canonical_patch
from apps.advising.data.computer_engineering_canonical import COMPUTER_ENGINEERING_CANONICAL_ROWS
from apps.advising.models import CurriculumPlan, CurriculumPlanCourse as CPC

User = get_user_model()


def _pc(plan: CurriculumPlan, code: str) -> CPC:
    u = code.strip().upper()
    return (
        plan.plan_courses.filter(Q(course__code=u) | Q(planned_course_code=u)).select_related("course").first()
    )


class ComputerEngineeringCanonicalTests(TestCase):
    def test_canonical_table_has_sixty_one_rows(self):
        self.assertEqual(len(COMPUTER_ENGINEERING_CANONICAL_ROWS), 61)

    def test_math2110_is_calculus_ii_not_math2100(self):
        codes = {r.code for r in COMPUTER_ENGINEERING_CANONICAL_ROWS}
        self.assertIn("MATH2110", codes)
        self.assertNotIn("MATH2100", codes)
        m = next(r for r in COMPUTER_ENGINEERING_CANONICAL_ROWS if r.code == "MATH2110")
        self.assertEqual(m.title, "CALCULUS II")
        self.assertEqual(m.course_type_name, CPC.COURSE_TYPE_NAME_COLLEGE)
        self.assertEqual(m.credit_hours, 3)
        m3121 = next(r for r in COMPUTER_ENGINEERING_CANONICAL_ROWS if r.code == "MATH3121")
        self.assertNotIn("MATH2100", (m3121.prerequisite_code or "").upper())
        self.assertIn("MATH2110", (m3121.prerequisite_code or "").upper())

    def test_apply_patch_matches_table_for_sample_codes(self):
        plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="ce-canonical-unit",
            title="CE canonical unit test",
            active=True,
        )
        apply_computer_engineering_canonical_patch(active_only=True)

        self.assertEqual(plan.plan_courses.count(), 61)

        unc = _pc(plan, "UNCS2215")
        self.assertIsNotNone(unc)
        self.assertEqual(unc.course_type_name, CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE)
        self.assertEqual(unc.level_bucket, CPC.LEVEL_BUCKET_DSY)
        self.assertEqual(unc.semester_in_level, CPC.SEMESTER_IN_LEVEL_2)
        self.assertEqual(unc.credit_hours, 3)
        self.assertEqual(unc.entry_title, "COMMUNICATION SKILLS")

        eg4160 = _pc(plan, "EGCO4160")
        self.assertIsNotNone(eg4160)
        self.assertEqual(eg4160.course_type_name, CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II)
        self.assertEqual(eg4160.semester_in_level, CPC.SEMESTER_IN_LEVEL_1)

        eg4260 = _pc(plan, "EGCO4260")
        self.assertIsNotNone(eg4260)
        self.assertEqual(eg4260.course_type_name, CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_III)
        self.assertEqual(eg4260.semester_in_level, CPC.SEMESTER_IN_LEVEL_2)

        adv = _pc(plan, "EGCO3260")
        self.assertIsNotNone(adv)
        self.assertEqual(adv.course_type_name, CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I)

        math = _pc(plan, "MATH1202")
        self.assertIsNotNone(math)
        self.assertEqual(math.prerequisite_code, "FPMP0003")
        self.assertEqual(math.credit_hours, 3)

        chem = _pc(plan, "CHEM1120")
        self.assertIsNotNone(chem)
        self.assertEqual(chem.credit_hours, 4)

        eghs = _pc(plan, "EGHS1140")
        self.assertIsNotNone(eghs)
        self.assertEqual(eghs.credit_hours, 2)

        phys2 = _pc(plan, "PHYS1220")
        self.assertIsNotNone(phys2)
        self.assertEqual(phys2.credit_hours, 4)
        self.assertEqual(phys2.prerequisite_code, "PHYS1110")

        unen = _pc(plan, "UNEN1203")
        self.assertIsNotNone(unen)
        self.assertEqual(unen.prerequisite_code, "UNEN1102")


class ComputerEngineeringCanonicalBoardTests(TestCase):
    """Curriculum Board renders canonical CE rows (semester buckets + workbook labels)."""

    @classmethod
    def setUpTestData(cls):
        manager_role, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.user = User.objects.create_user(username="ce_board_canon", password="pass123")
        StaffProfile.objects.create(user=cls.user, name="Mgr", email="mgr@example.com", role=manager_role, branch="MUSCAT", unit="EECE")
        cls.plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="2026-board-canonical",
            title="CE Board Canon",
            active=True,
            created_by=cls.user,
            updated_by=cls.user,
        )
        apply_computer_engineering_canonical_patch(active_only=True)

    def test_board_semester_buckets_and_badges(self):
        self.client.login(username="ce_board_canon", password="pass123")
        resp = self.client.get(reverse("advising_curriculum_management") + f"?plan={self.plan.pk}")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-semester="SEM1"')
        self.assertContains(resp, 'data-semester="SEM2"')
        self.assertContains(resp, "University Elective")
        self.assertContains(resp, "Department Elective II")
        self.assertContains(resp, "Department Elective III")
        self.assertContains(resp, "COMMUNICATION SKILLS")
        self.assertContains(resp, "EGCO4160 — CLOUD COMPUTING")
