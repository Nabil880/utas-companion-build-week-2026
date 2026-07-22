"""COURSE-WORKSPACE-H1D: PC course coordinator assignment (branch + unit scope)."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.models import CourseOffering, CourseStaffAssignment
from apps.course_workspace.services import (
    create_or_get_course_offering,
    list_assignable_courses_for_user,
    list_assignable_staff_for_user,
    user_can_assign_course_coordinators,
    user_can_manage_course_offering,
)
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
OTHER_UNIT = "Mechanical & Industrial Engineering"
SPEC_A = "Computer Engineering"
SPEC_B = "Electronics Engineering"
DEPT = "Engineering & Technology"


class CourseWorkspaceH1DFixtures(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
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
        # Make this the resolved current term for assignment UI.
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None,
            end_date=None,
        )
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(
            update_fields=["start_date", "end_date", "is_active"]
        )

        cls.course_spec_a = Course.objects.create(
            code="CW1D100",
            title="Course Spec A",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC_A,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.course_spec_b = Course.objects.create(
            code="CW1D200",
            title="Course Spec B",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC_B,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.course_other_unit = Course.objects.create(
            code="CW1D300",
            title="Other Unit Course",
            department=DEPT,
            unit=OTHER_UNIT,
            specialization="Mechanical Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.course_other_branch = Course.objects.create(
            code="CW1D400",
            title="Sohar Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC_A,
            branch=UtasBranch.SOHAR,
            active=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="h1d_super",
            email="h1d.super@example.com",
            password="pass",
        )
        cls.pc = User.objects.create_user(
            username="h1d_pc",
            email="h1d.pc@example.com",
            password="pass",
        )
        cls.lecturer = User.objects.create_user(
            username="h1d_lecturer",
            email="h1d.lecturer@example.com",
            password="pass",
        )
        cls.staff_spec_a = User.objects.create_user(
            username="h1d_staff_a",
            email="h1d.staff.a@example.com",
            password="pass",
        )
        cls.staff_spec_b = User.objects.create_user(
            username="h1d_staff_b",
            email="h1d.staff.b@example.com",
            password="pass",
        )
        cls.staff_other_unit = User.objects.create_user(
            username="h1d_other_unit",
            email="h1d.other.unit@example.com",
            password="pass",
        )
        cls.staff_other_branch = User.objects.create_user(
            username="h1d_other_branch",
            email="h1d.other.branch@example.com",
            password="pass",
        )

        StaffProfile.objects.create(
            user=cls.pc,
            name="PC Comp",
            email=cls.pc.email,
            role=cls.role_pc,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC_A,
        )
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="Lecturer",
            email=cls.lecturer.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC_A,
        )
        StaffProfile.objects.create(
            user=cls.staff_spec_a,
            name="Staff Spec A",
            email=cls.staff_spec_a.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC_A,
        )
        StaffProfile.objects.create(
            user=cls.staff_spec_b,
            name="Staff Spec B",
            email=cls.staff_spec_b.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC_B,
        )
        StaffProfile.objects.create(
            user=cls.staff_other_unit,
            name="Other Unit Staff",
            email=cls.staff_other_unit.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=OTHER_UNIT,
            department=DEPT,
            specialization="Mechanical Engineering",
        )
        StaffProfile.objects.create(
            user=cls.staff_other_branch,
            name="Sohar Staff",
            email=cls.staff_other_branch.email,
            role=cls.role_lecturer,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC_A,
        )

        cls.assign_url = reverse("course_workspace:assign_coordinators")
        cls.my_courses_url = reverse("course_workspace:my_courses")
        cls.home_url = reverse("dashboard_home")
        cls.cdp_new_url = reverse("cdp_new")


class AssignCoordinatorsAccessTests(CourseWorkspaceH1DFixtures):
    def test_assignment_page_requires_login(self):
        client = Client()
        response = client.get(self.assign_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login", response.url)

    def test_normal_staff_cannot_access_assignment_page(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_lecturer", password="pass"))
        response = client.get(self.assign_url)
        self.assertEqual(response.status_code, 403)

    def test_lecturer_cannot_see_assign_button(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_lecturer", password="pass"))
        response = client.get(self.my_courses_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Assign Course Coordinators")
        self.assertFalse(user_can_assign_course_coordinators(self.lecturer))

    def test_pc_can_see_assign_button(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        response = client.get(self.my_courses_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Assign Course Coordinators")
        self.assertContains(response, self.assign_url)
        self.assertTrue(user_can_assign_course_coordinators(self.pc))

    def test_superuser_can_access_assignment_page(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_super", password="pass"))
        response = client.get(self.assign_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Assign Course Coordinators")


class AssignCoordinatorsScopeTests(CourseWorkspaceH1DFixtures):
    def test_pc_course_dropdown_includes_same_unit_different_specialization(self):
        codes = set(
            list_assignable_courses_for_user(self.pc).values_list("code", flat=True)
        )
        self.assertIn(self.course_spec_a.code, codes)
        self.assertIn(self.course_spec_b.code, codes)

    def test_pc_staff_dropdown_includes_same_unit_different_specialization(self):
        ids = set(list_assignable_staff_for_user(self.pc).values_list("pk", flat=True))
        self.assertIn(self.staff_spec_a.staff_profile.pk, ids)
        self.assertIn(self.staff_spec_b.staff_profile.pk, ids)

    def test_pc_course_dropdown_excludes_other_branch(self):
        codes = set(
            list_assignable_courses_for_user(self.pc).values_list("code", flat=True)
        )
        self.assertNotIn(self.course_other_branch.code, codes)

    def test_pc_staff_dropdown_excludes_other_branch(self):
        ids = set(list_assignable_staff_for_user(self.pc).values_list("pk", flat=True))
        self.assertNotIn(self.staff_other_branch.staff_profile.pk, ids)

    def test_pc_course_dropdown_excludes_other_unit(self):
        codes = set(
            list_assignable_courses_for_user(self.pc).values_list("code", flat=True)
        )
        self.assertNotIn(self.course_other_unit.code, codes)

    def test_pc_staff_dropdown_excludes_other_unit(self):
        ids = set(list_assignable_staff_for_user(self.pc).values_list("pk", flat=True))
        self.assertNotIn(self.staff_other_unit.staff_profile.pk, ids)

    def test_assignment_page_renders_cross_specialization_choices(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        response = client.get(self.assign_url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn(self.course_spec_a.code, content)
        self.assertIn(self.course_spec_b.code, content)
        self.assertIn("Staff Spec A", content)
        self.assertIn("Staff Spec B", content)
        self.assertNotIn(self.course_other_branch.code, content)
        self.assertNotIn(self.course_other_unit.code, content)
        self.assertNotIn("Sohar Staff", content)
        self.assertNotIn("Other Unit Staff", content)


class AssignCoordinatorsActionTests(CourseWorkspaceH1DFixtures):
    def test_pc_can_assign_coordinator_from_different_specialization(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        response = client.post(
            self.assign_url,
            {
                "action": "assign",
                "course_id": str(self.course_spec_a.pk),
                "staff_profile_id": str(self.staff_spec_b.staff_profile.pk),
                "note": "cross-spec ok",
            },
        )
        self.assertEqual(response.status_code, 302)
        offering = CourseOffering.objects.get(
            course=self.course_spec_a,
            term=self.term,
            branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(offering.specialization, SPEC_A)
        self.assertEqual(offering.unit, UNIT)
        assignment = CourseStaffAssignment.objects.get(
            offering=offering,
            role=CourseStaffAssignment.Role.COORDINATOR,
            is_active=True,
        )
        self.assertEqual(assignment.staff_profile_id, self.staff_spec_b.staff_profile.pk)

    def test_assigned_coordinator_sees_course_on_my_courses(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        client.post(
            self.assign_url,
            {
                "action": "assign",
                "course_id": str(self.course_spec_b.pk),
                "staff_profile_id": str(self.staff_spec_a.staff_profile.pk),
            },
        )
        client.logout()
        self.assertTrue(client.login(username="h1d_staff_a", password="pass"))
        response = client.get(self.my_courses_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course_spec_b.code)
        self.assertContains(response, "Coordinator")

    def test_assignment_creates_or_gets_offering(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        client.post(
            self.assign_url,
            {
                "action": "assign",
                "course_id": str(self.course_spec_a.pk),
                "staff_profile_id": str(self.staff_spec_a.staff_profile.pk),
            },
        )
        self.assertEqual(
            CourseOffering.objects.filter(
                course=self.course_spec_a, term=self.term, branch=UtasBranch.MUSCAT
            ).count(),
            1,
        )
        client.post(
            self.assign_url,
            {
                "action": "assign",
                "course_id": str(self.course_spec_a.pk),
                "staff_profile_id": str(self.staff_spec_b.staff_profile.pk),
            },
        )
        self.assertEqual(
            CourseOffering.objects.filter(
                course=self.course_spec_a, term=self.term, branch=UtasBranch.MUSCAT
            ).count(),
            1,
        )

    def test_only_one_active_coordinator_after_change(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        client.post(
            self.assign_url,
            {
                "action": "assign",
                "course_id": str(self.course_spec_a.pk),
                "staff_profile_id": str(self.staff_spec_a.staff_profile.pk),
            },
        )
        offering = CourseOffering.objects.get(course=self.course_spec_a, term=self.term)
        client.post(
            self.assign_url,
            {
                "action": "change",
                "offering_id": str(offering.pk),
                "staff_profile_id": str(self.staff_spec_b.staff_profile.pk),
            },
        )
        active = CourseStaffAssignment.objects.filter(
            offering=offering,
            role=CourseStaffAssignment.Role.COORDINATOR,
            is_active=True,
        )
        self.assertEqual(active.count(), 1)
        self.assertEqual(active.get().staff_profile_id, self.staff_spec_b.staff_profile.pk)
        self.assertEqual(
            CourseStaffAssignment.objects.filter(
                offering=offering,
                role=CourseStaffAssignment.Role.COORDINATOR,
                is_active=False,
            ).count(),
            1,
        )

    def test_remove_deactivates_assignment(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        client.post(
            self.assign_url,
            {
                "action": "assign",
                "course_id": str(self.course_spec_a.pk),
                "staff_profile_id": str(self.staff_spec_a.staff_profile.pk),
            },
        )
        assignment = CourseStaffAssignment.objects.get(
            offering__course=self.course_spec_a,
            role=CourseStaffAssignment.Role.COORDINATOR,
            is_active=True,
        )
        response = client.post(
            self.assign_url,
            {"action": "remove", "assignment_id": str(assignment.pk)},
        )
        self.assertEqual(response.status_code, 302)
        assignment.refresh_from_db()
        self.assertFalse(assignment.is_active)

    def test_assign_and_remove_write_central_audit(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        before = AuditLog.objects.count()
        client.post(
            self.assign_url,
            {
                "action": "assign",
                "course_id": str(self.course_spec_a.pk),
                "staff_profile_id": str(self.staff_spec_a.staff_profile.pk),
            },
        )
        self.assertTrue(
            AuditLog.objects.filter(action="COURSE_OFFERING_CREATED").exists()
            or AuditLog.objects.filter(
                action="COURSE_OFFERING_COORDINATOR_ASSIGNED"
            ).exists()
        )
        self.assertGreater(AuditLog.objects.count(), before)
        assignment = CourseStaffAssignment.objects.get(
            offering__course=self.course_spec_a,
            role=CourseStaffAssignment.Role.COORDINATOR,
            is_active=True,
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="COURSE_OFFERING_COORDINATOR_ASSIGNED",
                entity_type="CourseStaffAssignment",
                entity_id=str(assignment.pk),
            ).exists()
        )
        client.post(
            self.assign_url,
            {"action": "remove", "assignment_id": str(assignment.pk)},
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="COURSE_OFFERING_STAFF_REMOVED",
                entity_type="CourseStaffAssignment",
                entity_id=str(assignment.pk),
            ).exists()
        )

    def test_opening_assignment_page_does_not_create_audit(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        before = AuditLog.objects.count()
        response = client.get(self.assign_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before)

    def test_pc_can_manage_cross_specialization_offering_same_unit(self):
        offering, _ = create_or_get_course_offering(
            actor=self.pc,
            course=self.course_spec_b,
            term=self.term,
        )
        self.assertTrue(user_can_manage_course_offering(self.pc, offering))


class AssignCoordinatorsRegressionTests(CourseWorkspaceH1DFixtures):
    def test_dashboard_home_still_renders(self):
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        response = client.get(self.home_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My Courses")
        self.assertContains(response, "CDP Builder")

    def test_cdp_create_lists_only_assigned_coordinator_courses(self):
        from apps.course_workspace.models import CourseStaffAssignment
        from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering

        offering, _ = create_or_get_course_offering(
            course=self.course_spec_a,
            term=self.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC_A,
            actor=self.superuser,
        )
        assign_course_staff(
            offering=offering,
            staff_profile=self.pc.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            actor=self.superuser,
        )
        client = Client()
        self.assertTrue(client.login(username="h1d_pc", password="pass"))
        response = client.get(self.cdp_new_url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn(self.course_spec_a.code, content)
        self.assertNotIn(self.course_other_unit.code, content)
