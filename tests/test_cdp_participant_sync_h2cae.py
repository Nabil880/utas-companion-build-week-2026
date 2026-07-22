"""COURSE-WORKSPACE-H2C-A-E — CDP participant sync into CourseStaffAssignment."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.course_workspace_create import (
    academic_year_from_offering_term,
    semester_term_from_offering,
)
from apps.cdp_builder.models import CDPDocument
from apps.course_workspace.cdp_participant_sync import (
    AUDIT_STAFF_ASSIGNED_FROM_CDP,
    sync_course_staff_from_approved_cdp,
)
from apps.course_workspace.models import CourseStaffAssignment
from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class CdpParticipantSyncH2CAETests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        today = timezone.localdate()
        cls.term, _ = AcademicTermSequence.objects.get_or_create(
            year=2026,
            term_code=AcademicTermSequence.TERM_SPRING,
            defaults={
                "term_label": "2026 Spring",
                "semester_number": 69,
                "sort_order": 69,
                "is_active": True,
            },
        )
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None, end_date=None
        )
        cls.term.start_date = today - timedelta(days=7)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

        cls.course = Course.objects.create(
            code="EGCP1130",
            title="COMPUTER PROGRAMMING FOR ENGINEERING",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.superuser = User.objects.create_superuser(
            username="h2cae_super", email="h2cae.super@example.com", password="pass"
        )
        cls.yusuf = User.objects.create_user(
            username="yusuf", email="yusuf@example.com", password="pass"
        )
        cls.manavver = User.objects.create_user(
            username="manavver", email="manavver@example.com", password="pass"
        )
        cls.ahlam = User.objects.create_user(
            username="ahlam", email="ahlam@example.com", password="pass"
        )
        cls.haitham = User.objects.create_user(
            username="haitham", email="haitham@example.com", password="pass"
        )
        cls.mohammad = User.objects.create_user(
            username="mohammad", email="mohammad@example.com", password="pass"
        )
        cls.manual_extra = User.objects.create_user(
            username="manual_extra", email="manual.extra@example.com", password="pass"
        )
        for user, name in (
            (cls.yusuf, "Yusuf Haider"),
            (cls.manavver, "Manavver Ali"),
            (cls.ahlam, "Ahlam Al Ghafri"),
            (cls.haitham, "Haitham Amur"),
            (cls.mohammad, "Mohammad Fasiuddin"),
            (cls.manual_extra, "Manual Extra"),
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
            staff_profile=cls.yusuf.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
        )
        # Manual assignment that sync must not remove.
        assign_course_staff(
            actor=cls.superuser,
            offering=cls.offering,
            staff_profile=cls.manual_extra.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
        )

        cls.academic_year = academic_year_from_offering_term(cls.offering)
        cls.semester = semester_term_from_offering(cls.offering)

    def _make_approved_cdp(self, *, faculty=None, prepared_by=None, extra_faculty=None):
        faculty_rows = faculty or [
            {"name": "Yusuf Haider", "email": "yusuf@example.com"},
            {"name": "Manavver Ali", "email": "manavver@example.com"},
            {"name": "Ahlam Al Ghafri", "email": "ahlam@example.com"},
        ]
        if extra_faculty:
            faculty_rows = list(faculty_rows) + list(extra_faculty)
        prepared = prepared_by or [
            {
                "staff_name": "Haitham Amur",
                "email": "haitham@example.com",
                "staff_user_id": str(self.haitham.pk),
            },
            {
                "staff_name": "Mohammad Fasiuddin",
                "email": "mohammad@example.com",
                "staff_user_id": str(self.mohammad.pk),
            },
            # Also listed in Faculty Details → should stay Lecturer, not Instructor.
            {
                "staff_name": "Manavver Ali",
                "email": "manavver@example.com",
                "staff_user_id": str(self.manavver.pk),
            },
        ]
        return CDPDocument.objects.create(
            owner=self.yusuf,
            course_code=self.course.code,
            course_title=self.course.title,
            semester=self.semester or "Spring",
            academic_year=self.academic_year,
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "semester_term": self.semester or "Spring",
                "faculty": faculty_rows,
                "prepared_by": prepared,
            },
        )

    def _active_roles(self, profile):
        return set(
            CourseStaffAssignment.objects.filter(
                offering=self.offering,
                staff_profile=profile,
                is_active=True,
            ).values_list("role", flat=True)
        )

    def test_sync_preserves_coordinator(self):
        doc = self._make_approved_cdp()
        sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        self.assertEqual(
            self._active_roles(self.yusuf.staff_profile),
            {CourseStaffAssignment.Role.COORDINATOR},
        )

    def test_faculty_become_lecturers(self):
        doc = self._make_approved_cdp()
        sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        self.assertEqual(
            self._active_roles(self.manavver.staff_profile),
            {CourseStaffAssignment.Role.LECTURER},
        )
        self.assertEqual(
            self._active_roles(self.ahlam.staff_profile),
            {CourseStaffAssignment.Role.LECTURER},
        )

    def test_prepared_only_become_instructors(self):
        doc = self._make_approved_cdp()
        sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        self.assertEqual(
            self._active_roles(self.haitham.staff_profile),
            {CourseStaffAssignment.Role.INSTRUCTOR},
        )
        self.assertEqual(
            self._active_roles(self.mohammad.staff_profile),
            {CourseStaffAssignment.Role.INSTRUCTOR},
        )

    def test_faculty_and_prepared_becomes_lecturer_not_duplicate_instructor(self):
        doc = self._make_approved_cdp()
        sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        roles = self._active_roles(self.manavver.staff_profile)
        self.assertEqual(roles, {CourseStaffAssignment.Role.LECTURER})
        self.assertNotIn(CourseStaffAssignment.Role.INSTRUCTOR, roles)

    def test_sync_idempotent(self):
        doc = self._make_approved_cdp()
        sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        self.assertEqual(
            CourseStaffAssignment.objects.filter(
                offering=self.offering,
                staff_profile=self.manavver.staff_profile,
                role=CourseStaffAssignment.Role.LECTURER,
            ).count(),
            1,
        )
        self.assertEqual(
            CourseStaffAssignment.objects.filter(
                offering=self.offering,
                staff_profile=self.haitham.staff_profile,
                role=CourseStaffAssignment.Role.INSTRUCTOR,
            ).count(),
            1,
        )

    def test_unmatched_participant_does_not_crash(self):
        doc = self._make_approved_cdp(
            extra_faculty=[{"name": "Ghost Staff", "email": "ghost.nobody@example.com"}]
        )
        result = sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        self.assertTrue(any("Ghost" in u or "ghost" in u.lower() for u in result.unmatched))
        self.assertEqual(
            self._active_roles(self.manavver.staff_profile),
            {CourseStaffAssignment.Role.LECTURER},
        )

    def test_assignment_creation_writes_audit(self):
        doc = self._make_approved_cdp()
        before = AuditLog.objects.filter(action=AUDIT_STAFF_ASSIGNED_FROM_CDP).count()
        sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        after = AuditLog.objects.filter(action=AUDIT_STAFF_ASSIGNED_FROM_CDP).count()
        self.assertGreaterEqual(after - before, 4)  # 2 lecturers + 2 instructors

    def test_rerun_writes_no_duplicate_audit(self):
        doc = self._make_approved_cdp()
        sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        mid = AuditLog.objects.filter(action=AUDIT_STAFF_ASSIGNED_FROM_CDP).count()
        sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_STAFF_ASSIGNED_FROM_CDP).count(),
            mid,
        )

    def test_manual_assignments_not_removed(self):
        doc = self._make_approved_cdp()
        sync_course_staff_from_approved_cdp(doc, actor=self.superuser)
        self.assertIn(
            CourseStaffAssignment.Role.LECTURER,
            self._active_roles(self.manual_extra.staff_profile),
        )
