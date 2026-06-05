from django.test import TestCase

from apps.advising.models import CurriculumPlan, CurriculumPlanCourse
from apps.advising.forms import CurriculumPlanCourseForm
from apps.catalog.eece_workbook import canonical_workbook_course_type_name, normalize_semester_in_level
from apps.catalog.models import Course


class CurriculumPlanDegreeAuditStructureTests(TestCase):
    def test_workbook_course_type_name_is_preserved_verbatim(self):
        plan = CurriculumPlan.objects.create(specialization="Computer Engineering", curriculum_version="2026", title="CE 2026", active=True)
        course = Course.objects.create(code="EGCO9999", title="Test Course", specialization="Computer Engineering", unit="EECE")
        pc = CurriculumPlanCourse.objects.create(
            plan=plan,
            course=course,
            level_bucket="Bachelor",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            course_type_name="Department Elective II",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ELECTIVE,
            active=True,
        )
        self.assertEqual(pc.course_type_name, "Department Elective II")

    def test_semester_1_and_2_are_distinguishable(self):
        plan = CurriculumPlan.objects.create(specialization="Computer Engineering", curriculum_version="2026", title="CE 2026", active=True)
        c1 = Course.objects.create(code="EGCO1001", title="S1", specialization="Computer Engineering", unit="EECE")
        c2 = Course.objects.create(code="EGCO1002", title="S2", specialization="Computer Engineering", unit="EECE")
        CurriculumPlanCourse.objects.create(
            plan=plan,
            course=c1,
            level_bucket="Bachelor",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            course_type_name="Department",
            course_type_category="DEPARTMENT",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            active=True,
        )
        CurriculumPlanCourse.objects.create(
            plan=plan,
            course=c2,
            level_bucket="Bachelor",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_2,
            recommended_semester="Semester 2",
            course_type_name="Department",
            course_type_category="DEPARTMENT",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            active=True,
        )
        self.assertEqual(plan.plan_courses.filter(semester_in_level="SEM1").count(), 1)
        self.assertEqual(plan.plan_courses.filter(semester_in_level="SEM2").count(), 1)

    def test_rules_first_form_hides_transitional_type_fields(self):
        form = CurriculumPlanCourseForm()
        visible = {f.name for f in form.visible_fields()}
        self.assertIn("course_type_name", visible)
        self.assertNotIn("course_type_category", visible)
        self.assertNotIn("requirement_type", visible)
        self.assertNotIn("recommended_semester", visible)

    def test_rules_first_form_has_strict_course_type_taxonomy(self):
        form = CurriculumPlanCourseForm()
        choices = [c[0] for c in form.fields["course_type_name"].choices if c[0]]
        self.assertEqual(
            choices,
            [
                "University",
                "College",
                "Department",
                "Department Elective I",
                "Department Elective II",
                "Department Elective III",
                "University Elective",
            ],
        )

    def test_rules_first_form_has_strict_level_bucket_choices(self):
        form = CurriculumPlanCourseForm()
        choices = [c[0] for c in form.fields["level_bucket"].choices if c[0]]
        self.assertEqual(
            choices,
            [
                "Diploma First Year",
                "Diploma Second Year",
                "Advanced Diploma",
                "Bachelor",
            ],
        )

    def test_available_for_next_projection_cycle_defaults_true(self):
        plan = CurriculumPlan.objects.create(specialization="Computer Engineering", curriculum_version="2026", title="CE 2026", active=True)
        course = Course.objects.create(code="EGCO7777", title="Any", specialization="Computer Engineering", unit="EECE")
        pc = CurriculumPlanCourse.objects.create(
            plan=plan,
            course=course,
            level_bucket="Bachelor",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            active=True,
        )
        self.assertTrue(pc.available_for_next_projection_cycle)

    def test_equivalent_and_replacement_remain_supported(self):
        plan = CurriculumPlan.objects.create(specialization="Computer Engineering", curriculum_version="2026", title="CE 2026", active=True)
        primary = Course.objects.create(code="EGCO7001", title="Primary", specialization="Computer Engineering", unit="EECE")
        equivalent = Course.objects.create(code="EGCO7001X", title="Eq", specialization="Computer Engineering", unit="EECE")
        replacement = Course.objects.create(code="EGCO7001R", title="Rep", specialization="Computer Engineering", unit="EECE")
        pc = CurriculumPlanCourse.objects.create(
            plan=plan,
            course=primary,
            level_bucket="Bachelor",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            equivalent_course=equivalent,
            replacement_course=replacement,
            active=True,
        )
        self.assertEqual(pc.equivalent_course.code, "EGCO7001X")
        self.assertEqual(pc.replacement_course.code, "EGCO7001R")

    def test_semester_normalization_handles_workbook_headers(self):
        self.assertEqual(normalize_semester_in_level("Semester 1"), "SEM1")
        self.assertEqual(normalize_semester_in_level("Semester 2"), "SEM2")

    def test_course_type_name_canonicalizes_workbook_casing_without_changing_semantics(self):
        self.assertEqual(canonical_workbook_course_type_name("UNIVERSITY"), "University")
        self.assertEqual(canonical_workbook_course_type_name("DEPARTMENT ELECTIVE II"), "Department Elective II")

