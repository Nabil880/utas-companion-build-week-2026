from django.core.management import call_command
from django.test import TestCase

from apps.advising.models import CurriculumPlan, CurriculumPlanCourse
from apps.catalog.models import Course


class CurriculumPlanStubCourseLinkingTests(TestCase):
    def test_management_command_creates_stub_course_and_links_plan_row(self):
        plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="2026",
            title="Test plan",
            active=True,
        )
        pc = CurriculumPlanCourse.objects.create(
            plan=plan,
            course=None,
            planned_course_code="UNEN1102",
            planned_course_title="English for Engineers",
            level_bucket="Diploma",
            recommended_semester="",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_ENGLISH,
            display_order=1,
            active=True,
        )
        self.assertFalse(Course.objects.filter(code="UNEN1102").exists())

        call_command("link_curriculum_plan_courses_to_catalog")

        self.assertTrue(Course.objects.filter(code="UNEN1102").exists())
        c = Course.objects.get(code="UNEN1102")
        # Workbook-based fields should populate when the default workbook exists.
        self.assertEqual(c.credit_hours, 3)
        self.assertEqual(c.hours_theory, 2)
        self.assertEqual(c.hours_practical, 2)
        self.assertEqual(c.pass_mark, 50)
        self.assertEqual(c.course_level, "Diploma")
        pc.refresh_from_db()
        self.assertIsNotNone(pc.course_id)
        self.assertEqual(pc.course.code, "UNEN1102")
        self.assertEqual(pc.planned_course_code, "")
        self.assertEqual(pc.planned_course_title, "")

