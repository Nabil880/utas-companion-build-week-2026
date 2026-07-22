"""COURSE-WORKSPACE-H2A: Semester QA Compliance shell."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.models import CDPDocument
from apps.course_workspace.models import CourseStaffAssignment
from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class SemesterQaComplianceH2ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        today = timezone.localdate()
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
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None, end_date=None
        )
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

        cls.course = Course.objects.create(
            code="H2A100",
            title="QA Shell Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.other_course = Course.objects.create(
            code="H2A200",
            title="Other Staff Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="h2a_super", email="h2a.super@example.com", password="pass"
        )
        cls.coord = User.objects.create_user(
            username="h2a_coord", email="h2a.coord@example.com", password="pass"
        )
        cls.lecturer = User.objects.create_user(
            username="h2a_lect", email="h2a.lect@example.com", password="pass"
        )
        cls.instructor = User.objects.create_user(
            username="h2a_inst", email="h2a.inst@example.com", password="pass"
        )
        cls.unassigned = User.objects.create_user(
            username="h2a_none", email="h2a.none@example.com", password="pass"
        )
        cls.other_staff = User.objects.create_user(
            username="h2a_other", email="h2a.other@example.com", password="pass"
        )

        for user, name in (
            (cls.coord, "Coord"),
            (cls.lecturer, "Lecturer"),
            (cls.instructor, "Instructor"),
            (cls.unassigned, "Unassigned"),
            (cls.other_staff, "Other"),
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
            actor=cls.superuser,
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        assign_course_staff(
            actor=cls.superuser,
            offering=cls.offering,
            staff_profile=cls.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
        )
        assign_course_staff(
            actor=cls.superuser,
            offering=cls.offering,
            staff_profile=cls.lecturer.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
        )
        assign_course_staff(
            actor=cls.superuser,
            offering=cls.offering,
            staff_profile=cls.instructor.staff_profile,
            role=CourseStaffAssignment.Role.INSTRUCTOR,
        )

        cls.other_offering, _ = create_or_get_course_offering(
            actor=cls.superuser,
            course=cls.other_course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        assign_course_staff(
            actor=cls.superuser,
            offering=cls.other_offering,
            staff_profile=cls.other_staff.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
        )

        cls.qa_url = reverse("course_workspace:semester_qa_compliance")
        cls.my_courses_url = reverse("course_workspace:my_courses")
        cls.home_url = reverse("dashboard_home")

    def test_requires_login(self):
        response = Client().get(self.qa_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login", response.url)

    def test_coordinator_can_access(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        response = client.get(self.qa_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Courses QA Compliance")
        self.assertContains(response, self.course.code)

    def test_lecturer_can_access(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_lect", password="pass"))
        response = client.get(self.qa_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.code)

    def test_instructor_can_access(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_inst", password="pass"))
        response = client.get(self.qa_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.code)

    def test_unassigned_cannot_see_unrelated_courses(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_none", password="pass"))
        response = client.get(self.qa_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.course.code)
        self.assertNotContains(response, self.other_course.code)

    def test_staff_timetable_section(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        response = client.get(self.qa_url)
        self.assertContains(response, "Staff Timetable")
        self.assertContains(response, "Not started")
        self.assertContains(response, "Create timetable")
        # Submit / Generate appear only after a timetable exists (H2B-C / H2B-E).
        self.assertNotContains(response, "Submit for approval")
        self.assertNotContains(response, "Generate official timetable")

    def test_shows_assigned_current_semester_courses(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        response = client.get(self.qa_url)
        self.assertContains(response, "Current semester courses")
        self.assertContains(response, self.course.code)
        self.assertNotContains(response, self.other_course.code)

    def test_course_file_audit_fixed_rows(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        response = client.get(self.qa_url)
        self.assertContains(response, "Staff Timetable")
        self.assertContains(response, "Approved CDP")
        # H2C-A-D: item 8 / cf16 is hidden from the staff-facing Courses QA table.
        self.assertNotContains(
            response, "Satisfactory Organization &amp; Presentation of Course File"
        )
        self.assertContains(response, "Course Delivery Follow-up")
        self.assertContains(response, "Attendance Record")

    def test_no_course_workflow_cards_on_qa_page(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        response = client.get(self.qa_url)
        self.assertNotContains(response, "Open CDP Builder")
        self.assertNotContains(response, "Open Course Audit")
        self.assertNotContains(response, "Open Exam Moderation")
        self.assertNotContains(response, "Open Course Grade Analysis")

    def test_course_workflows_remain_on_my_courses(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        response = client.get(self.my_courses_url)
        self.assertContains(response, "Course workflows")
        self.assertContains(response, "Open CDP Builder")
        self.assertContains(response, "Open Courses QA Compliance")

    def test_my_courses_section_order(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        response = client.get(self.my_courses_url)
        html = response.content.decode()
        idx_current = html.find(self.course.code)
        idx_workflows = html.find("Course workflows")
        idx_archives = html.find(">Archives<")
        if idx_archives < 0:
            idx_archives = html.find("Archives")
        self.assertGreater(idx_current, 0)
        self.assertGreater(idx_workflows, idx_current)
        self.assertGreater(idx_archives, idx_workflows)

    def test_approved_cdp_status_hint(self):
        CDPDocument.objects.create(
            owner=self.coord,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={"semester_term": "Spring"},
        )
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        response = client.get(self.qa_url)
        self.assertContains(response, "Approved CDP")
        self.assertContains(response, "Available")
        self.assertContains(response, "CDP Builder")

    def test_no_legacy_course_file_audit_upload_actions(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        response = client.get(self.qa_url)
        self.assertContains(response, "Course File Audit evidence checklist")
        self.assertContains(response, "System evidence")
        self.assertNotContains(response, "Upload evidence")
        self.assertNotContains(response, "Approve evidence")
        self.assertNotContains(response, "Submit Course File Audit")

    def test_opening_page_does_not_create_audit(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        before = AuditLog.objects.count()
        self.assertEqual(client.get(self.qa_url).status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before)

    def test_dashboard_home_still_renders(self):
        client = Client()
        self.assertTrue(client.login(username="h2a_coord", password="pass"))
        response = client.get(self.home_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My Courses")
