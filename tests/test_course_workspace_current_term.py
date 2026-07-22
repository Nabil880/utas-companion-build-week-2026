"""COURSE-WORKSPACE-H1D-B: current-term resolution must not pick far-future terms."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.display import build_my_courses_term_sections
from apps.course_workspace.models import CourseStaffAssignment
from apps.course_workspace.services import (
    CURRENT_TERM_NOT_CONFIGURED,
    assign_course_staff,
    create_or_get_course_offering,
    resolve_current_term,
    resolve_current_term_result,
)

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class CurrentTermResolutionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        # Clear date windows so month-rule / config paths are testable.
        AcademicTermSequence.objects.all().update(start_date=None, end_date=None)

        cls.spring_2026, _ = AcademicTermSequence.objects.get_or_create(
            term_label="2026 Spring",
            defaults={
                "year": 2026,
                "term_code": AcademicTermSequence.TERM_SPRING,
                "semester_number": 69,
                "sort_order": 69,
                "is_active": True,
            },
        )
        cls.spring_2026.year = 2026
        cls.spring_2026.term_code = AcademicTermSequence.TERM_SPRING
        cls.spring_2026.semester_number = 69
        cls.spring_2026.is_active = True
        cls.spring_2026.start_date = None
        cls.spring_2026.end_date = None
        cls.spring_2026.save()

        cls.future_2036, _ = AcademicTermSequence.objects.get_or_create(
            term_label="2036 Fall",
            defaults={
                "year": 2036,
                "term_code": AcademicTermSequence.TERM_FALL,
                "semester_number": 9999,
                "sort_order": 9999,
                "is_active": True,
            },
        )
        cls.future_2036.year = 2036
        cls.future_2036.term_code = AcademicTermSequence.TERM_FALL
        cls.future_2036.semester_number = 9999
        cls.future_2036.sort_order = 9999
        cls.future_2036.is_active = True
        cls.future_2036.start_date = None
        cls.future_2036.end_date = None
        cls.future_2036.save()

        cls.pc = User.objects.create_user(
            username="cw_term_pc",
            email="cw.term.pc@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="Term PC",
            email=cls.pc.email,
            role=cls.role_pc,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        cls.coord = User.objects.create_user(
            username="cw_term_coord",
            email="cw.term.coord@example.com",
            password="pass",
        )
        StaffProfile.objects.create(
            user=cls.coord,
            name="Term Coord",
            email=cls.coord.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        cls.course = Course.objects.create(
            code="CWTERM1",
            title="Term Fix Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.assign_url = reverse("course_workspace:assign_coordinators")
        cls.my_courses_url = reverse("course_workspace:my_courses")
        cls.home_url = reverse("dashboard_home")

    @override_settings(FYP_CURRENT_SEMESTER_NUMBER=None)
    def test_resolver_does_not_select_far_future_when_valid_current_exists(self):
        # Mid-Spring calendar window → institutional month rule → 2026 Spring.
        today = date(2026, 4, 15)
        term = resolve_current_term(today=today)
        self.assertIsNotNone(term)
        self.assertEqual(term.term_label, "2026 Spring")
        self.assertNotEqual(term.term_label, "2036 Fall")

    @override_settings(FYP_CURRENT_SEMESTER_NUMBER=None)
    def test_future_term_not_current_just_because_it_sorts_last(self):
        today = date(2026, 4, 15)
        highest = (
            AcademicTermSequence.objects.filter(is_active=True)
            .order_by("-semester_number")
            .first()
        )
        self.assertEqual(highest.term_label, "2036 Fall")
        current = resolve_current_term(today=today)
        self.assertIsNotNone(current)
        self.assertNotEqual(current.pk, highest.pk)
        self.assertEqual(current.term_label, "2026 Spring")

    @override_settings(FYP_CURRENT_SEMESTER_NUMBER=69)
    def test_assignment_page_displays_corrected_current_term(self):
        client = Client()
        self.assertTrue(client.login(username="cw_term_pc", password="pass"))
        response = client.get(self.assign_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Current term:")
        self.assertContains(response, "2026 Spring")
        self.assertNotContains(response, "2036 Fall")

    @override_settings(FYP_CURRENT_SEMESTER_NUMBER=None)
    def test_no_valid_current_term_shows_fallback_and_disables_assignment(self):
        # Leave only a far-future Fall active; deactivate all Spring rows so
        # April 2026 month-rule cannot resolve a current term.
        AcademicTermSequence.objects.filter(
            term_code=AcademicTermSequence.TERM_SPRING
        ).update(is_active=False, start_date=None, end_date=None)
        AcademicTermSequence.objects.filter(
            term_code=AcademicTermSequence.TERM_FALL
        ).exclude(pk=self.future_2036.pk).update(
            is_active=False, start_date=None, end_date=None
        )
        self.future_2036.is_active = True
        self.future_2036.start_date = None
        self.future_2036.end_date = None
        self.future_2036.save()

        today = date(2026, 4, 15)
        term, err = resolve_current_term_result(today=today)
        self.assertIsNone(term)
        self.assertEqual(err, CURRENT_TERM_NOT_CONFIGURED)

        client = Client()
        self.assertTrue(client.login(username="cw_term_pc", password="pass"))
        # Patch localdate used by the view path.
        from unittest import mock

        with mock.patch(
            "apps.course_workspace.services.timezone.localdate",
            return_value=today,
        ):
            with mock.patch(
                "apps.final_year_projects.term_resolution.timezone.localdate",
                return_value=today,
            ):
                response = client.get(self.assign_url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, CURRENT_TERM_NOT_CONFIGURED)
                self.assertNotContains(response, "Assign coordinator")
                self.assertFalse(response.context["assignment_enabled"])

                before = CourseStaffAssignment.objects.count()
                response = client.post(
                    self.assign_url,
                    {
                        "action": "assign",
                        "course_id": str(self.course.pk),
                        "staff_profile_id": str(self.coord.staff_profile.pk),
                    },
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(CourseStaffAssignment.objects.count(), before)

    @override_settings(FYP_CURRENT_SEMESTER_NUMBER=69)
    def test_my_courses_current_section_uses_corrected_term(self):
        offering, _ = create_or_get_course_offering(
            actor=self.pc,
            course=self.course,
            term=self.spring_2026,
        )
        assign_course_staff(
            actor=self.pc,
            offering=offering,
            staff_profile=self.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
        )
        sections = build_my_courses_term_sections(self.coord)
        self.assertTrue(sections)
        current_sections = [s for s in sections if s.is_current]
        self.assertEqual(len(current_sections), 1)
        self.assertEqual(current_sections[0].term.term_label, "2026 Spring")

    def test_dashboard_home_still_renders(self):
        client = Client()
        self.assertTrue(client.login(username="cw_term_pc", password="pass"))
        response = client.get(self.home_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My Courses")
