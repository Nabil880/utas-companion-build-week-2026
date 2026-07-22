"""COURSE-WORKSPACE-H1C: My Courses page and dashboard entry."""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.models import CourseOffering, CourseStaffAssignment
from apps.course_workspace.services import (
    assign_course_staff,
    create_or_get_course_offering,
)
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"
EMPTY_MSG = (
    "No courses are currently assigned to you. Assigned courses will appear here "
    "once they are added by the Program Coordinator."
)


class MyCoursesH1CFixtures(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.term, _ = AcademicTermSequence.objects.get_or_create(
            term_label="2026 Spring",
            defaults={
                "year": 2026,
                "term_code": AcademicTermSequence.TERM_SPRING,
                "semester_number": 69,
                "sort_order": 69,
                "is_active": True,
            },
        )

        cls.course = Course.objects.create(
            code="CW1C100",
            title="My Courses Test Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.other_course = Course.objects.create(
            code="CW1C200",
            title="Other Staff Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="h1c_super",
            email="h1c.super@example.com",
            password="pass",
        )
        cls.pc = User.objects.create_user(
            username="h1c_pc",
            email="h1c.pc@example.com",
            password="pass",
        )
        cls.coordinator = User.objects.create_user(
            username="h1c_coord",
            email="h1c.coord@example.com",
            password="pass",
        )
        cls.lecturer = User.objects.create_user(
            username="h1c_lecturer",
            email="h1c.lecturer@example.com",
            password="pass",
        )
        cls.instructor = User.objects.create_user(
            username="h1c_instructor",
            email="h1c.instructor@example.com",
            password="pass",
        )
        cls.unassigned = User.objects.create_user(
            username="h1c_unassigned",
            email="h1c.unassigned@example.com",
            password="pass",
        )
        cls.other_staff = User.objects.create_user(
            username="h1c_other",
            email="h1c.other@example.com",
            password="pass",
        )

        StaffProfile.objects.create(
            user=cls.pc,
            name="PC",
            email=cls.pc.email,
            role=cls.role_pc,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        for user, name in (
            (cls.coordinator, "Coordinator"),
            (cls.lecturer, "Lecturer"),
            (cls.instructor, "Instructor"),
            (cls.unassigned, "Unassigned"),
            (cls.other_staff, "Other Staff"),
        ):
            StaffProfile.objects.create(
                user=user,
                name=name,
                email=user.email,
                role=cls.role_lecturer,
                branch=UtasBranch.MUSCAT,
                unit=UNIT,
                department=DEPT,
                specialization=SPEC,
            )

        cls.offering, _ = create_or_get_course_offering(
            actor=cls.pc,
            course=cls.course,
            term=cls.term,
        )
        cls.other_offering, _ = create_or_get_course_offering(
            actor=cls.pc,
            course=cls.other_course,
            term=cls.term,
        )
        assign_course_staff(
            actor=cls.pc,
            offering=cls.offering,
            staff_profile=cls.coordinator.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
        )
        assign_course_staff(
            actor=cls.pc,
            offering=cls.offering,
            staff_profile=cls.lecturer.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
        )
        assign_course_staff(
            actor=cls.pc,
            offering=cls.offering,
            staff_profile=cls.instructor.staff_profile,
            role=CourseStaffAssignment.Role.INSTRUCTOR,
        )
        assign_course_staff(
            actor=cls.pc,
            offering=cls.other_offering,
            staff_profile=cls.other_staff.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
        )

        cls.url = reverse("course_workspace:my_courses")
        cls.home_url = reverse("dashboard_home")


class MyCoursesAccessTests(MyCoursesH1CFixtures):
    def test_my_courses_requires_login(self):
        client = Client()
        response = client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login", response.url)

    def test_superuser_can_access_my_courses(self):
        client = Client()
        self.assertTrue(client.login(username="h1c_super", password="pass"))
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My Courses")


class MyCoursesAssignmentDisplayTests(MyCoursesH1CFixtures):
    def test_unassigned_staff_sees_empty_state(self):
        client = Client()
        self.assertTrue(client.login(username="h1c_unassigned", password="pass"))
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, EMPTY_MSG)
        self.assertNotContains(response, self.course.code)

    def test_coordinator_sees_course_and_badge(self):
        client = Client()
        self.assertTrue(client.login(username="h1c_coord", password="pass"))
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.code)
        self.assertContains(response, self.course.title)
        self.assertContains(response, "Coordinator")
        self.assertNotContains(response, self.other_course.code)

    def test_lecturer_sees_course_and_badge(self):
        client = Client()
        self.assertTrue(client.login(username="h1c_lecturer", password="pass"))
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.code)
        self.assertContains(response, "Lecturer")
        self.assertNotContains(response, self.other_course.code)

    def test_instructor_sees_course_and_badge(self):
        client = Client()
        self.assertTrue(client.login(username="h1c_instructor", password="pass"))
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.code)
        self.assertContains(response, "Instructor")
        self.assertNotContains(response, self.other_course.code)

    def test_user_does_not_see_unrelated_assignment(self):
        client = Client()
        self.assertTrue(client.login(username="h1c_lecturer", password="pass"))
        response = client.get(self.url)
        self.assertNotContains(response, self.other_course.code)
        self.assertNotContains(response, "Other Staff Course")


class MyCoursesDashboardAndLinksTests(MyCoursesH1CFixtures):
    def test_dashboard_includes_my_courses_tile(self):
        client = Client()
        self.assertTrue(client.login(username="h1c_lecturer", password="pass"))
        response = client.get(self.home_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My Courses")
        self.assertContains(response, "Open My Courses")
        self.assertContains(response, reverse("course_workspace:my_courses"))

    def test_dashboard_home_still_renders_existing_module_cards(self):
        client = Client()
        self.assertTrue(client.login(username="h1c_lecturer", password="pass"))
        response = client.get(self.home_url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("CDP Builder", content)
        self.assertIn("Course Grade Analysis", content)
        self.assertIn("Exam Moderation", content)
        self.assertIn(reverse("cdp_list"), content)
        self.assertIn(reverse("final_results_list"), content)
        self.assertIn(reverse("exam_moderation_list"), content)
        self.assertIn(reverse("course_audit_list"), content)

    def test_my_courses_workflow_tiles_point_to_existing_routes(self):
        client = Client()
        self.assertTrue(client.login(username="h1c_lecturer", password="pass"))
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("cdp_list"))
        self.assertContains(response, reverse("course_audit_list"))
        self.assertContains(response, reverse("exam_moderation_list"))
        self.assertContains(response, reverse("final_results_list"))
        # Order: CDP, Course Audit, Exam Moderation, CGA
        content = response.content.decode()
        cdp_i = content.index("Open CDP Builder")
        audit_i = content.index("Open Course Audit")
        em_i = content.index("Open Exam Moderation")
        cga_i = content.index("Open Course Grade Analysis")
        self.assertLess(cdp_i, audit_i)
        self.assertLess(audit_i, em_i)
        self.assertLess(em_i, cga_i)

    def test_opening_my_courses_does_not_create_audit_log(self):
        client = Client()
        self.assertTrue(client.login(username="h1c_lecturer", password="pass"))
        before = AuditLog.objects.count()
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before)
