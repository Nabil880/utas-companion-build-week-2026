from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.advising.models import CurriculumPlan, CurriculumPlanCourse
from apps.catalog.models import Course


User = get_user_model()


class CurriculumBoardPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        manager_role, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.user = User.objects.create_user(username="curr_board_mgr", password="pass123")
        StaffProfile.objects.create(user=cls.user, name="Mgr", email="mgr@example.com", role=manager_role, branch="MUSCAT", unit="EECE")

        cls.plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="2026",
            title="CE 2026",
            active=True,
            created_by=cls.user,
            updated_by=cls.user,
        )
        c1 = Course.objects.create(code="EGCO5101", title="Bachelor Sem1", specialization="Computer Engineering", unit="EECE")
        c2 = Course.objects.create(code="EGCO5201", title="Bachelor Sem2", specialization="Computer Engineering", unit="EECE")
        CurriculumPlanCourse.objects.create(
            plan=cls.plan,
            course=c1,
            level_bucket=CurriculumPlanCourse.LEVEL_BUCKET_BACHELOR,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPARTMENT,
            credit_hours=3,
            prerequisite_code="NONE",
            corequisite_code="NONE",
            active=True,
            available_for_next_projection_cycle=True,
            requirement_type=CurriculumPlanCourse.derive_requirement_type(course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPARTMENT, course_code=c1.code),
            course_type_category=CurriculumPlanCourse.derive_course_type_category(course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPARTMENT, course_code=c1.code),
            recommended_semester="Semester 1",
            display_order=1,
        )
        CurriculumPlanCourse.objects.create(
            plan=cls.plan,
            course=c2,
            level_bucket=CurriculumPlanCourse.LEVEL_BUCKET_BACHELOR,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_2,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
            credit_hours=2,
            prerequisite_code="EGCO5101",
            corequisite_code="NONE",
            active=False,
            available_for_next_projection_cycle=False,
            requirement_type=CurriculumPlanCourse.derive_requirement_type(course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE, course_code=c2.code),
            course_type_category=CurriculumPlanCourse.derive_course_type_category(course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE, course_code=c2.code),
            recommended_semester="Semester 2",
            display_order=2,
        )
        cls.c_catalog_credits = Course.objects.create(
            code="EGCO5300",
            title="Credits from catalog only",
            specialization="Computer Engineering",
            unit="EECE",
            credit_hours=7,
        )
        CurriculumPlanCourse.objects.create(
            plan=cls.plan,
            course=cls.c_catalog_credits,
            level_bucket=CurriculumPlanCourse.LEVEL_BUCKET_BACHELOR,
            semester_in_level="",
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPARTMENT,
            credit_hours=None,
            prerequisite_code="NONE",
            corequisite_code="NONE",
            active=True,
            available_for_next_projection_cycle=True,
            requirement_type=CurriculumPlanCourse.derive_requirement_type(
                course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPARTMENT,
                course_code=cls.c_catalog_credits.code,
            ),
            course_type_category=CurriculumPlanCourse.derive_course_type_category(
                course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPARTMENT,
                course_code=cls.c_catalog_credits.code,
            ),
            recommended_semester="Semester 1",
            display_order=3,
        )

    def test_curriculum_board_groups_by_level_and_semester(self):
        self.client.login(username="curr_board_mgr", password="pass123")
        resp = self.client.get(reverse("advising_curriculum_management") + f"?plan={self.plan.pk}")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-testid="curriculum-board"')
        self.assertContains(resp, 'data-level="Bachelor"')
        self.assertContains(resp, 'data-semester="SEM1"')
        self.assertContains(resp, 'data-semester="SEM2"')
        self.assertContains(resp, 'data-semester="SEM1"')

    def test_course_cards_show_type_credits_prereq_coreq_and_indicators(self):
        self.client.login(username="curr_board_mgr", password="pass123")
        resp = self.client.get(reverse("advising_curriculum_management") + f"?plan={self.plan.pk}")
        self.assertEqual(resp.status_code, 200)
        # Type badge
        self.assertContains(resp, "Department")
        self.assertContains(resp, "University Elective")
        # Credits + prereq/coreq snapshot fields
        self.assertContains(resp, "3 cr")
        self.assertContains(resp, "2 cr")
        self.assertContains(resp, "7 cr")
        self.assertContains(resp, "Prereq: EGCO5101")
        # Indicators
        self.assertContains(resp, "Active in curriculum")
        self.assertContains(resp, "Not available next cycle")
        # Edit panels exist (collapsed by default)
        self.assertContains(resp, 'data-testid="curriculum-edit-details"')

    def test_bachelor_semester_labels_and_department_electives(self):
        plan = CurriculumPlan.objects.create(
            specialization="Electrical Engineering",
            curriculum_version="wb-test",
            title="EE WB",
            active=True,
            created_by=self.__class__.user,
            updated_by=self.__class__.user,
        )
        ce1 = Course.objects.create(code="WB4160", title="B S1 elective", specialization="Electrical Engineering", unit="EECE")
        ce2 = Course.objects.create(code="WB4260", title="B S2 elective", specialization="Electrical Engineering", unit="EECE")
        CurriculumPlanCourse.objects.create(
            plan=plan,
            course=ce1,
            level_bucket=CurriculumPlanCourse.LEVEL_BUCKET_BACHELOR,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
            credit_hours=3,
            prerequisite_code="NONE",
            corequisite_code="NONE",
            active=True,
            available_for_next_projection_cycle=True,
            requirement_type=CurriculumPlanCourse.derive_requirement_type(
                course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
                course_code=ce1.code,
            ),
            course_type_category=CurriculumPlanCourse.derive_course_type_category(
                course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
                course_code=ce1.code,
            ),
            recommended_semester="Semester 1",
            display_order=0,
        )
        CurriculumPlanCourse.objects.create(
            plan=plan,
            course=ce2,
            level_bucket=CurriculumPlanCourse.LEVEL_BUCKET_BACHELOR,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_2,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPT_ELECTIVE_III,
            credit_hours=3,
            prerequisite_code="NONE",
            corequisite_code="NONE",
            active=True,
            available_for_next_projection_cycle=True,
            requirement_type=CurriculumPlanCourse.derive_requirement_type(
                course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPT_ELECTIVE_III,
                course_code=ce2.code,
            ),
            course_type_category=CurriculumPlanCourse.derive_course_type_category(
                course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_DEPT_ELECTIVE_III,
                course_code=ce2.code,
            ),
            recommended_semester="Semester 2",
            display_order=1,
        )
        self.client.login(username="curr_board_mgr", password="pass123")
        resp = self.client.get(reverse("advising_curriculum_management") + f"?plan={plan.pk}")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Department Elective II")
        self.assertContains(resp, "Department Elective III")
        content = resp.content.decode()
        sem1_idx = content.find('data-semester="SEM1"')
        sem2_idx = content.find('data-semester="SEM2"')
        self.assertGreater(sem1_idx, -1)
        self.assertGreater(sem2_idx, -1)

    def test_dsy_university_elective_label_on_board(self):
        plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="dsy-test",
            title="DSY test",
            active=True,
            created_by=self.__class__.user,
            updated_by=self.__class__.user,
        )
        c = Course.objects.create(code="UNCS2299", title="Lang elective", specialization="Computer Engineering", unit="EECE")
        CurriculumPlanCourse.objects.create(
            plan=plan,
            course=c,
            level_bucket=CurriculumPlanCourse.LEVEL_BUCKET_DSY,
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
            credit_hours=2,
            prerequisite_code="NONE",
            corequisite_code="NONE",
            active=True,
            available_for_next_projection_cycle=True,
            requirement_type=CurriculumPlanCourse.derive_requirement_type(
                course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
                course_code=c.code,
            ),
            course_type_category=CurriculumPlanCourse.derive_course_type_category(
                course_type_name=CurriculumPlanCourse.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
                course_code=c.code,
            ),
            recommended_semester="Semester 1",
            display_order=0,
        )
        self.client.login(username="curr_board_mgr", password="pass123")
        resp = self.client.get(reverse("advising_curriculum_management") + f"?plan={plan.pk}")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "University Elective")

