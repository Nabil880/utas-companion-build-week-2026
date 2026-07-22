"""COURSE-WORKSPACE-H1E: CDP create restricted to current-term Course Coordinators."""

from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.course_workspace_create import (
    CDP_NO_ACTIVE_TERM,
    CDP_NO_COORDINATOR_ASSIGNMENT,
    academic_year_from_offering_term,
    cdp_workspace_term_inherited,
    semester_term_from_offering,
)
from apps.cdp_builder.models import CDPDocument
from apps.course_workspace.models import CourseOffering, CourseStaffAssignment
from apps.course_workspace.services import (
    assign_course_staff,
    create_or_get_course_offering,
)
from apps.workflows.models import AuditLog
from tests.cdp_test_helpers import ensure_cdp_creator_staff_profile

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class CDPCourseWorkspaceRestrictionTests(TestCase):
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
        cls.term.year = 2026
        cls.term.term_code = AcademicTermSequence.TERM_SPRING
        cls.term.semester_number = 69
        cls.term.is_active = True
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.save()

        cls.prev_term, _ = AcademicTermSequence.objects.get_or_create(
            term_label="2025 Fall",
            defaults={
                "year": 2025,
                "term_code": AcademicTermSequence.TERM_FALL,
                "semester_number": 68,
                "sort_order": 68,
                "is_active": True,
            },
        )
        cls.prev_term.start_date = None
        cls.prev_term.end_date = None
        cls.prev_term.is_active = True
        cls.prev_term.save()

        cls.future_term, _ = AcademicTermSequence.objects.get_or_create(
            term_label="2036 Fall",
            defaults={
                "year": 2036,
                "term_code": AcademicTermSequence.TERM_FALL,
                "semester_number": 9999,
                "sort_order": 9999,
                "is_active": True,
            },
        )
        cls.future_term.start_date = None
        cls.future_term.end_date = None
        cls.future_term.is_active = True
        cls.future_term.save()

        cls.course = Course.objects.create(
            code="H1E100",
            title="H1E Assigned Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.other_course = Course.objects.create(
            code="H1E200",
            title="H1E Other Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )

        cls.coord = User.objects.create_user(
            username="h1e_coord",
            email="h1e.coord@example.com",
            password="pass",
        )
        ensure_cdp_creator_staff_profile(cls.coord, branch=UtasBranch.MUSCAT, name="H1E Coord")
        cls.coord.staff_profile.role = cls.role_lecturer
        cls.coord.staff_profile.unit = UNIT
        cls.coord.staff_profile.department = DEPT
        cls.coord.staff_profile.specialization = SPEC
        cls.coord.staff_profile.save()

        cls.other_coord = User.objects.create_user(
            username="h1e_other_coord",
            email="h1e.other@example.com",
            password="pass",
        )
        ensure_cdp_creator_staff_profile(
            cls.other_coord, branch=UtasBranch.MUSCAT, name="H1E Other"
        )
        cls.other_coord.staff_profile.role = cls.role_lecturer
        cls.other_coord.staff_profile.unit = UNIT
        cls.other_coord.staff_profile.department = DEPT
        cls.other_coord.staff_profile.specialization = SPEC
        cls.other_coord.staff_profile.save()

        cls.lecturer = User.objects.create_user(
            username="h1e_lecturer",
            email="h1e.lecturer@example.com",
            password="pass",
        )
        ensure_cdp_creator_staff_profile(
            cls.lecturer, branch=UtasBranch.MUSCAT, name="H1E Lecturer"
        )
        cls.lecturer.staff_profile.role = cls.role_lecturer
        cls.lecturer.staff_profile.unit = UNIT
        cls.lecturer.staff_profile.department = DEPT
        cls.lecturer.staff_profile.specialization = SPEC
        cls.lecturer.staff_profile.save()

        cls.instructor = User.objects.create_user(
            username="h1e_instructor",
            email="h1e.instructor@example.com",
            password="pass",
        )
        ensure_cdp_creator_staff_profile(
            cls.instructor, branch=UtasBranch.MUSCAT, name="H1E Instructor"
        )
        cls.instructor.staff_profile.role = cls.role_lecturer
        cls.instructor.staff_profile.unit = UNIT
        cls.instructor.staff_profile.department = DEPT
        cls.instructor.staff_profile.specialization = SPEC
        cls.instructor.staff_profile.save()

        cls.unassigned = User.objects.create_user(
            username="h1e_unassigned",
            email="h1e.unassigned@example.com",
            password="pass",
        )
        ensure_cdp_creator_staff_profile(
            cls.unassigned, branch=UtasBranch.MUSCAT, name="H1E Unassigned"
        )

        cls.pc_assigner = User.objects.create_superuser(
            username="h1e_pc",
            email="h1e.pc@example.com",
            password="pass",
        )

        cls.offering, _ = create_or_get_course_offering(
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            actor=cls.pc_assigner,
        )
        assign_course_staff(
            offering=cls.offering,
            staff_profile=cls.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            actor=cls.pc_assigner,
        )
        assign_course_staff(
            offering=cls.offering,
            staff_profile=cls.lecturer.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
            actor=cls.pc_assigner,
        )
        assign_course_staff(
            offering=cls.offering,
            staff_profile=cls.instructor.staff_profile,
            role=CourseStaffAssignment.Role.INSTRUCTOR,
            actor=cls.pc_assigner,
        )

        cls.other_offering, _ = create_or_get_course_offering(
            course=cls.other_course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            actor=cls.pc_assigner,
        )
        assign_course_staff(
            offering=cls.other_offering,
            staff_profile=cls.other_coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            actor=cls.pc_assigner,
        )

        cls.prev_offering, _ = create_or_get_course_offering(
            course=cls.course,
            term=cls.prev_term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            actor=cls.pc_assigner,
        )
        # Separate coordinator assignment on previous term (same staff).
        assign_course_staff(
            offering=cls.prev_offering,
            staff_profile=cls.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            actor=cls.pc_assigner,
        )

        cls.cdp_new_url = reverse("cdp_new")
        cls.home_url = reverse("dashboard_home")

    def test_cdp_create_requires_login(self):
        response = Client().get(self.cdp_new_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login", response.url)

    def test_unassigned_user_sees_no_course_message(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_unassigned", password="pass"))
        response = client.get(self.cdp_new_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, CDP_NO_COORDINATOR_ASSIGNMENT)
        self.assertNotContains(response, "Create draft")

    def test_unassigned_user_cannot_create_cdp(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_unassigned", password="pass"))
        before = CDPDocument.objects.count()
        response = client.post(
            self.cdp_new_url, {"offering_id": str(self.offering.pk)}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(CDPDocument.objects.count(), before)

    def test_coordinator_sees_assigned_course_in_dropdown(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_coord", password="pass"))
        response = client.get(self.cdp_new_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.code)
        self.assertContains(response, self.term.term_label)
        self.assertNotContains(response, self.other_course.code)
        self.assertNotContains(response, "2036 Fall")

    def test_lecturer_assignment_does_not_grant_create(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_lecturer", password="pass"))
        response = client.get(self.cdp_new_url)
        self.assertContains(response, CDP_NO_COORDINATOR_ASSIGNMENT)
        before = CDPDocument.objects.count()
        client.post(self.cdp_new_url, {"offering_id": str(self.offering.pk)})
        self.assertEqual(CDPDocument.objects.count(), before)

    def test_instructor_assignment_does_not_grant_create(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_instructor", password="pass"))
        response = client.get(self.cdp_new_url)
        self.assertContains(response, CDP_NO_COORDINATOR_ASSIGNMENT)
        before = CDPDocument.objects.count()
        client.post(self.cdp_new_url, {"offering_id": str(self.offering.pk)})
        self.assertEqual(CDPDocument.objects.count(), before)

    def test_cannot_create_for_another_coordinators_course(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_coord", password="pass"))
        before = CDPDocument.objects.count()
        response = client.post(
            self.cdp_new_url, {"offering_id": str(self.other_offering.pk)}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(CDPDocument.objects.count(), before)

    def test_cannot_create_for_archived_offering(self):
        self.offering.status = CourseOffering.Status.ARCHIVED
        self.offering.save(update_fields=["status"])
        client = Client()
        self.assertTrue(client.login(username="h1e_coord", password="pass"))
        response = client.get(self.cdp_new_url)
        self.assertContains(response, CDP_NO_COORDINATOR_ASSIGNMENT)
        before = CDPDocument.objects.count()
        client.post(self.cdp_new_url, {"offering_id": str(self.offering.pk)})
        self.assertEqual(CDPDocument.objects.count(), before)
        self.offering.status = CourseOffering.Status.ACTIVE
        self.offering.save(update_fields=["status"])

    def test_cannot_create_for_previous_term_offering(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_coord", password="pass"))
        response = client.get(self.cdp_new_url)
        choices = response.context["course_choices_json"]
        self.assertIn(f'"id": "{self.offering.pk}"', choices)
        self.assertNotIn(f'"id": "{self.prev_offering.pk}"', choices)
        before = CDPDocument.objects.count()
        client.post(self.cdp_new_url, {"offering_id": str(self.prev_offering.pk)})
        self.assertEqual(CDPDocument.objects.count(), before)

    def test_draft_inherits_course_term_and_year(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_coord", password="pass"))
        response = client.post(
            self.cdp_new_url, {"offering_id": str(self.offering.pk)}
        )
        self.assertEqual(response.status_code, 302)
        doc = CDPDocument.objects.get(owner=self.coord)
        self.assertEqual(doc.course_code, self.course.code)
        self.assertEqual(doc.course_title, self.course.title)
        expected_sem = semester_term_from_offering(self.offering)
        expected_year = academic_year_from_offering_term(self.offering)
        self.assertEqual(doc.semester, expected_sem)
        self.assertEqual(doc.academic_year, expected_year)
        self.assertEqual(doc.data.get("semester_term"), expected_sem)
        self.assertEqual(doc.branch, UtasBranch.MUSCAT)
        self.assertTrue(cdp_workspace_term_inherited(doc))
        self.assertEqual(expected_year, "2025-26")

    def test_edit_page_locks_inherited_term_year(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_coord", password="pass"))
        client.post(self.cdp_new_url, {"offering_id": str(self.offering.pk)})
        doc = CDPDocument.objects.get(owner=self.coord)
        edit_url = reverse("cdp_edit", args=[doc.pk])
        response = client.get(edit_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Semester and academic year are inherited from the assigned course offering.",
        )
        self.assertTrue(response.context["workspace_term_locked"])

        original_year = doc.academic_year
        original_sem = doc.data.get("semester_term")
        from tests.test_cdp_catalog_edit_lock import _build_save_post

        response = client.post(
            edit_url,
            _build_save_post(doc, academic_year="2099-00", semester_term="Summer"),
        )
        self.assertEqual(response.status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(doc.academic_year, original_year)
        self.assertEqual(doc.data.get("semester_term"), original_sem)
        self.assertNotEqual(doc.academic_year, "2099-00")

    def test_opening_create_page_does_not_create_audit(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_coord", password="pass"))
        before = AuditLog.objects.count()
        response = client.get(self.cdp_new_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before)

    @override_settings(FYP_CURRENT_SEMESTER_NUMBER=None)
    def test_far_future_term_not_used_for_cdp_create(self):
        # Clear date windows; month rule in April → Spring 2026, not 2036 Fall.
        AcademicTermSequence.objects.all().update(start_date=None, end_date=None)
        self.term.is_active = True
        self.term.save(update_fields=["is_active"])
        today = date(2026, 4, 15)
        future_offering, _ = create_or_get_course_offering(
            course=self.other_course,
            term=self.future_term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            actor=self.pc_assigner,
        )
        assign_course_staff(
            offering=future_offering,
            staff_profile=self.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            actor=self.pc_assigner,
        )
        client = Client()
        self.assertTrue(client.login(username="h1e_coord", password="pass"))
        with mock.patch(
            "apps.course_workspace.services.timezone.localdate",
            return_value=today,
        ):
            with mock.patch(
                "apps.final_year_projects.term_resolution.timezone.localdate",
                return_value=today,
            ):
                response = client.get(self.cdp_new_url)
                content = response.content.decode()
                choices = response.context["course_choices_json"]
                self.assertIn(self.course.code, content)
                self.assertNotIn("2036 Fall", content)
                self.assertNotIn(f'"id": "{future_offering.pk}"', choices)

    @override_settings(FYP_CURRENT_SEMESTER_NUMBER=None)
    def test_no_active_term_shows_cdp_fallback(self):
        AcademicTermSequence.objects.filter(
            term_code=AcademicTermSequence.TERM_SPRING
        ).update(is_active=False, start_date=None, end_date=None)
        AcademicTermSequence.objects.filter(
            term_code=AcademicTermSequence.TERM_FALL
        ).exclude(pk=self.future_term.pk).update(
            is_active=False, start_date=None, end_date=None
        )
        today = date(2026, 4, 15)
        client = Client()
        self.assertTrue(client.login(username="h1e_coord", password="pass"))
        with mock.patch(
            "apps.course_workspace.services.timezone.localdate",
            return_value=today,
        ):
            with mock.patch(
                "apps.final_year_projects.term_resolution.timezone.localdate",
                return_value=today,
            ):
                response = client.get(self.cdp_new_url)
                self.assertContains(response, CDP_NO_ACTIVE_TERM)
                self.assertNotContains(response, "Create draft")

    def test_dashboard_home_still_renders(self):
        client = Client()
        self.assertTrue(client.login(username="h1e_coord", password="pass"))
        response = client.get(self.home_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "CDP Builder")
