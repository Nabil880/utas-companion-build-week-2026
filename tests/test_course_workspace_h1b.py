"""COURSE-WORKSPACE-H1B: CourseOffering and CourseStaffAssignment foundation."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.models import CourseOffering, CourseStaffAssignment
from apps.course_workspace.services import (
    assign_course_staff,
    change_course_coordinator,
    create_or_get_course_offering,
    list_offerings_for_user,
    user_can_manage_course_offering,
    user_can_view_course_offering,
)
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
OTHER_UNIT = "Mechanical & Industrial Engineering"
SPEC = "Computer Engineering"
OTHER_SPEC = "Mechanical Engineering"
DEPT = "Engineering & Technology"


class CourseWorkspaceH1BFixtures(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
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
        cls.other_term, _ = AcademicTermSequence.objects.get_or_create(
            term_label="2026 Fall",
            defaults={
                "year": 2026,
                "term_code": AcademicTermSequence.TERM_FALL,
                "semester_number": 71,
                "sort_order": 71,
                "is_active": True,
            },
        )

        cls.course = Course.objects.create(
            code="CW3140",
            title="Data Structures",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.other_spec_course = Course.objects.create(
            code="CW2100",
            title="Mechanics I",
            department=DEPT,
            unit=OTHER_UNIT,
            specialization=OTHER_SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.sohar_course = Course.objects.create(
            code="CW3140S",
            title="Data Structures Sohar",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.SOHAR,
            active=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="cw_super",
            email="cw.super@example.com",
            password="pass",
        )
        cls.pc = User.objects.create_user(
            username="cw_pc",
            email="cw.pc@example.com",
            password="pass",
        )
        cls.hou = User.objects.create_user(
            username="cw_hou",
            email="cw.hou@example.com",
            password="pass",
        )
        cls.sohar_pc = User.objects.create_user(
            username="cw_sohar_pc",
            email="cw.sohar.pc@example.com",
            password="pass",
        )
        cls.other_unit_hou = User.objects.create_user(
            username="cw_other_hou",
            email="cw.other.hou@example.com",
            password="pass",
        )
        cls.lecturer = User.objects.create_user(
            username="cw_lecturer",
            email="cw.lecturer@example.com",
            password="pass",
        )
        cls.lecturer2 = User.objects.create_user(
            username="cw_lecturer2",
            email="cw.lecturer2@example.com",
            password="pass",
        )
        cls.instructor = User.objects.create_user(
            username="cw_instructor",
            email="cw.instructor@example.com",
            password="pass",
        )
        cls.coordinator = User.objects.create_user(
            username="cw_coord",
            email="cw.coord@example.com",
            password="pass",
        )
        cls.sohar_staff = User.objects.create_user(
            username="cw_sohar_staff",
            email="cw.sohar.staff@example.com",
            password="pass",
        )
        cls.outsider = User.objects.create_user(
            username="cw_outsider",
            email="cw.outsider@example.com",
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
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.hou,
            name="HoU EECE",
            email=cls.hou.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
        )
        StaffProfile.objects.create(
            user=cls.sohar_pc,
            name="Sohar PC",
            email=cls.sohar_pc.email,
            role=cls.role_pc,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.other_unit_hou,
            name="Other Unit HoU",
            email=cls.other_unit_hou.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=OTHER_UNIT,
            department=DEPT,
        )
        StaffProfile.objects.create(
            user=cls.lecturer,
            name="Lecturer One",
            email=cls.lecturer.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.lecturer2,
            name="Lecturer Two",
            email=cls.lecturer2.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.instructor,
            name="Instructor One",
            email=cls.instructor.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.coordinator,
            name="Course Coord",
            email=cls.coordinator.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.sohar_staff,
            name="Sohar Staff",
            email=cls.sohar_staff.email,
            role=cls.role_lecturer,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.outsider,
            name="Outsider",
            email=cls.outsider.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )


class CourseOfferingModelTests(CourseWorkspaceH1BFixtures):
    def test_create_offering_for_course_term_branch_unit_specialization(self):
        offering, created = create_or_get_course_offering(
            actor=self.pc,
            course=self.course,
            term=self.term,
        )
        self.assertTrue(created)
        self.assertEqual(offering.course_id, self.course.pk)
        self.assertEqual(offering.term_id, self.term.pk)
        self.assertEqual(offering.branch, UtasBranch.MUSCAT)
        self.assertEqual(offering.unit, UNIT)
        self.assertEqual(offering.specialization, SPEC)
        self.assertEqual(offering.status, CourseOffering.Status.ACTIVE)

    def test_duplicate_offering_same_scope_blocked(self):
        first, created1 = create_or_get_course_offering(
            actor=self.pc,
            course=self.course,
            term=self.term,
        )
        self.assertTrue(created1)
        second, created2 = create_or_get_course_offering(
            actor=self.pc,
            course=self.course,
            term=self.term,
        )
        self.assertFalse(created2)
        self.assertEqual(first.pk, second.pk)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CourseOffering.objects.create(
                    course=self.course,
                    term=self.term,
                    branch=UtasBranch.MUSCAT,
                    unit=UNIT,
                    department=DEPT,
                    specialization=SPEC,
                    created_by=self.superuser,
                )

    def test_same_course_term_different_branch_allowed(self):
        muscat, _ = create_or_get_course_offering(
            actor=self.superuser,
            course=self.course,
            term=self.term,
            branch=UtasBranch.MUSCAT,
        )
        sohar, created = create_or_get_course_offering(
            actor=self.superuser,
            course=self.course,
            term=self.term,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            specialization=SPEC,
        )
        self.assertTrue(created)
        self.assertNotEqual(muscat.pk, sohar.pk)
        self.assertEqual(sohar.branch, UtasBranch.SOHAR)

    def test_same_course_term_different_specialization_allowed(self):
        a, _ = create_or_get_course_offering(
            actor=self.superuser,
            course=self.course,
            term=self.term,
            specialization=SPEC,
        )
        b, created = create_or_get_course_offering(
            actor=self.superuser,
            course=self.course,
            term=self.term,
            specialization=OTHER_SPEC,
            unit=UNIT,
        )
        self.assertTrue(created)
        self.assertNotEqual(a.pk, b.pk)


class CourseWorkspacePermissionTests(CourseWorkspaceH1BFixtures):
    def setUp(self):
        self.offering, _ = create_or_get_course_offering(
            actor=self.pc,
            course=self.course,
            term=self.term,
        )
        self.sohar_offering, _ = create_or_get_course_offering(
            actor=self.superuser,
            course=self.sohar_course,
            term=self.term,
            branch=UtasBranch.SOHAR,
        )
        self.other_unit_offering, _ = create_or_get_course_offering(
            actor=self.superuser,
            course=self.other_spec_course,
            term=self.term,
        )

    def test_pc_can_manage_own_branch_unit(self):
        self.assertTrue(user_can_manage_course_offering(self.pc, self.offering))

    def test_pc_cannot_manage_other_branch(self):
        self.assertFalse(user_can_manage_course_offering(self.pc, self.sohar_offering))
        with self.assertRaises(PermissionDenied):
            create_or_get_course_offering(
                actor=self.pc,
                course=self.sohar_course,
                term=self.term,
                branch=UtasBranch.SOHAR,
            )

    def test_hou_can_manage_own_branch_unit(self):
        self.assertTrue(user_can_manage_course_offering(self.hou, self.offering))

    def test_hou_cannot_manage_other_unit_or_branch(self):
        self.assertFalse(user_can_manage_course_offering(self.hou, self.other_unit_offering))
        self.assertFalse(user_can_manage_course_offering(self.hou, self.sohar_offering))
        self.assertFalse(
            user_can_manage_course_offering(self.other_unit_hou, self.offering)
        )

    def test_superuser_can_manage_all(self):
        self.assertTrue(user_can_manage_course_offering(self.superuser, self.offering))
        self.assertTrue(user_can_manage_course_offering(self.superuser, self.sohar_offering))
        self.assertTrue(
            user_can_manage_course_offering(self.superuser, self.other_unit_offering)
        )

    def test_lecturer_can_view_assigned_only(self):
        self.assertFalse(user_can_view_course_offering(self.lecturer, self.offering))
        assign_course_staff(
            actor=self.pc,
            offering=self.offering,
            staff_profile=self.lecturer.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
        )
        self.assertTrue(user_can_view_course_offering(self.lecturer, self.offering))
        self.assertFalse(user_can_view_course_offering(self.lecturer, self.sohar_offering))
        self.assertFalse(user_can_manage_course_offering(self.lecturer, self.offering))


class CourseStaffAssignmentTests(CourseWorkspaceH1BFixtures):
    def setUp(self):
        self.offering, _ = create_or_get_course_offering(
            actor=self.pc,
            course=self.course,
            term=self.term,
        )

    def test_coordinator_assignment_created(self):
        assignment = change_course_coordinator(
            actor=self.pc,
            offering=self.offering,
            staff_profile=self.coordinator.staff_profile,
        )
        self.assertEqual(assignment.role, CourseStaffAssignment.Role.COORDINATOR)
        self.assertTrue(assignment.is_active)
        self.assertEqual(assignment.staff_profile_id, self.coordinator.staff_profile.pk)

    def test_only_one_active_coordinator(self):
        change_course_coordinator(
            actor=self.pc,
            offering=self.offering,
            staff_profile=self.coordinator.staff_profile,
        )
        change_course_coordinator(
            actor=self.pc,
            offering=self.offering,
            staff_profile=self.lecturer.staff_profile,
        )
        active = CourseStaffAssignment.objects.filter(
            offering=self.offering,
            role=CourseStaffAssignment.Role.COORDINATOR,
            is_active=True,
        )
        self.assertEqual(active.count(), 1)
        self.assertEqual(active.get().staff_profile_id, self.lecturer.staff_profile.pk)
        self.assertEqual(
            CourseStaffAssignment.objects.filter(
                offering=self.offering,
                role=CourseStaffAssignment.Role.COORDINATOR,
                is_active=False,
            ).count(),
            1,
        )

    def test_multiple_lecturers_and_instructors(self):
        assign_course_staff(
            actor=self.pc,
            offering=self.offering,
            staff_profile=self.lecturer.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
        )
        assign_course_staff(
            actor=self.pc,
            offering=self.offering,
            staff_profile=self.lecturer2.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
        )
        assign_course_staff(
            actor=self.pc,
            offering=self.offering,
            staff_profile=self.instructor.staff_profile,
            role=CourseStaffAssignment.Role.INSTRUCTOR,
        )
        self.assertEqual(
            CourseStaffAssignment.objects.filter(
                offering=self.offering,
                role=CourseStaffAssignment.Role.LECTURER,
                is_active=True,
            ).count(),
            2,
        )
        self.assertEqual(
            CourseStaffAssignment.objects.filter(
                offering=self.offering,
                role=CourseStaffAssignment.Role.INSTRUCTOR,
                is_active=True,
            ).count(),
            1,
        )

    def test_cross_branch_staff_assignment_rejected(self):
        with self.assertRaises(ValidationError):
            assign_course_staff(
                actor=self.pc,
                offering=self.offering,
                staff_profile=self.sohar_staff.staff_profile,
                role=CourseStaffAssignment.Role.LECTURER,
            )


class CourseWorkspaceAuditTests(CourseWorkspaceH1BFixtures):
    def test_offering_creation_writes_central_audit(self):
        offering, _ = create_or_get_course_offering(
            actor=self.pc,
            course=self.course,
            term=self.term,
        )
        row = AuditLog.objects.filter(
            action="COURSE_OFFERING_CREATED",
            entity_type="CourseOffering",
            entity_id=str(offering.pk),
        ).latest("id")
        self.assertEqual(row.actor_id, self.pc.pk)
        self.assertEqual(row.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(row.scope_course_code, self.course.code)
        self.assertEqual(row.scope_specialization, SPEC)

    def test_assignment_writes_central_audit(self):
        offering, _ = create_or_get_course_offering(
            actor=self.pc,
            course=self.course,
            term=self.term,
        )
        assignment = assign_course_staff(
            actor=self.pc,
            offering=offering,
            staff_profile=self.coordinator.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
        )
        row = AuditLog.objects.filter(
            action="COURSE_OFFERING_COORDINATOR_ASSIGNED",
            entity_type="CourseStaffAssignment",
            entity_id=str(assignment.pk),
        ).latest("id")
        self.assertEqual(row.actor_id, self.pc.pk)
        self.assertEqual(row.scope_course_code, self.course.code)


class CourseWorkspaceListTests(CourseWorkspaceH1BFixtures):
    def test_list_offerings_for_user_respects_branch_and_assignment(self):
        muscat, _ = create_or_get_course_offering(
            actor=self.pc,
            course=self.course,
            term=self.term,
        )
        sohar, _ = create_or_get_course_offering(
            actor=self.superuser,
            course=self.sohar_course,
            term=self.term,
            branch=UtasBranch.SOHAR,
        )
        assign_course_staff(
            actor=self.pc,
            offering=muscat,
            staff_profile=self.lecturer.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
        )

        pc_ids = set(list_offerings_for_user(self.pc).values_list("pk", flat=True))
        self.assertIn(muscat.pk, pc_ids)
        self.assertNotIn(sohar.pk, pc_ids)

        lecturer_ids = set(
            list_offerings_for_user(self.lecturer).values_list("pk", flat=True)
        )
        self.assertEqual(lecturer_ids, {muscat.pk})

        outsider_ids = set(
            list_offerings_for_user(self.outsider).values_list("pk", flat=True)
        )
        self.assertEqual(outsider_ids, set())


class CourseWorkspaceRegressionTests(CourseWorkspaceH1BFixtures):
    def test_dashboard_home_still_renders(self):
        client = Client()
        self.assertTrue(client.login(username="cw_pc", password="pass"))
        response = client.get(reverse("dashboard_home"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("CDP Builder", content)
        self.assertIn("Course Grade Analysis", content)
        self.assertIn("Exam Moderation", content)

    def test_cdp_create_page_lists_only_assigned_coordinator_courses(self):
        """H1E: CDP create is restricted to current-term Course Coordinator assignments."""
        from datetime import timedelta

        from django.utils import timezone

        from apps.course_workspace.models import CourseStaffAssignment
        from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering

        today = timezone.localdate()
        AcademicTermSequence.objects.exclude(pk=self.term.pk).update(
            start_date=None, end_date=None
        )
        self.term.start_date = today - timedelta(days=14)
        self.term.end_date = today + timedelta(days=60)
        self.term.is_active = True
        self.term.save(update_fields=["start_date", "end_date", "is_active"])

        offering, _ = create_or_get_course_offering(
            course=self.course,
            term=self.term,
            branch=UtasBranch.MUSCAT,
            unit=self.course.unit,
            department=self.course.department,
            specialization=self.course.specialization,
            actor=self.superuser,
        )
        assign_course_staff(
            offering=offering,
            staff_profile=self.pc.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            actor=self.superuser,
        )
        client = Client()
        self.assertTrue(client.login(username="cw_pc", password="pass"))
        response = client.get(reverse("cdp_new"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn(self.course.code, content)
        # Unassigned course must not appear on create page after H1E.
        self.assertNotIn(self.other_spec_course.code, content)
