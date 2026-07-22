"""COURSE-WORKSPACE-H1F-A: HoU-approved term archive for Course Workspace."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.course_workspace_create import CDP_NO_COORDINATOR_ASSIGNMENT
from apps.course_workspace.archive_services import (
    ARCHIVED_SCOPE_MESSAGE,
    PENDING_ARCHIVE_MESSAGE,
    approve_archive_request,
    create_archive_request,
    return_archive_request,
    user_can_request_archive,
    user_can_review_archive,
)
from apps.course_workspace.models import (
    CourseOffering,
    CourseStaffAssignment,
    CourseTermArchiveRequest,
)
from apps.course_workspace.services import (
    assign_course_staff,
    create_or_get_course_offering,
    user_can_manage_course_offering,
)
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
OTHER_UNIT = "Mechanical & Industrial Engineering"
SPEC = "Computer Engineering"
OTHER_SPEC = "Mechanical Engineering"
DEPT = "Engineering & Technology"


class CourseWorkspaceH1FArchiveTests(TestCase):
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
        cls.prev_term.save(update_fields=["start_date", "end_date"])

        cls.course = Course.objects.create(
            code="H1F100",
            title="Archive Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.course_other_unit = Course.objects.create(
            code="H1F200",
            title="Other Unit Course",
            department=DEPT,
            unit=OTHER_UNIT,
            specialization=OTHER_SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.course_other_branch = Course.objects.create(
            code="H1F300",
            title="Sohar Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.SOHAR,
            active=True,
        )
        cls.course_prev = Course.objects.create(
            code="H1F400",
            title="Prev Term Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="h1f_super", email="h1f.super@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="h1f_pc", email="h1f.pc@example.com", password="pass"
        )
        cls.pc_other_unit = User.objects.create_user(
            username="h1f_pc_ou", email="h1f.pc.ou@example.com", password="pass"
        )
        cls.pc_other_branch = User.objects.create_user(
            username="h1f_pc_ob", email="h1f.pc.ob@example.com", password="pass"
        )
        cls.hou = User.objects.create_user(
            username="h1f_hou", email="h1f.hou@example.com", password="pass"
        )
        cls.hou_other_unit = User.objects.create_user(
            username="h1f_hou_ou", email="h1f.hou.ou@example.com", password="pass"
        )
        cls.hou_other_branch = User.objects.create_user(
            username="h1f_hou_ob", email="h1f.hou.ob@example.com", password="pass"
        )
        cls.lecturer = User.objects.create_user(
            username="h1f_lect", email="h1f.lect@example.com", password="pass"
        )
        cls.coord = User.objects.create_user(
            username="h1f_coord", email="h1f.coord@example.com", password="pass"
        )

        def _profile(user, role, *, branch=UtasBranch.MUSCAT, unit=UNIT, spec=SPEC):
            return StaffProfile.objects.create(
                user=user,
                name=user.username,
                email=user.email,
                role=role,
                branch=branch,
                unit=unit,
                department=DEPT,
                specialization=spec,
            )

        _profile(cls.pc, cls.role_pc)
        _profile(cls.pc_other_unit, cls.role_pc, unit=OTHER_UNIT, spec=OTHER_SPEC)
        _profile(cls.pc_other_branch, cls.role_pc, branch=UtasBranch.SOHAR)
        _profile(cls.hou, cls.role_hou)
        _profile(cls.hou_other_unit, cls.role_hou, unit=OTHER_UNIT, spec=OTHER_SPEC)
        _profile(cls.hou_other_branch, cls.role_hou, branch=UtasBranch.SOHAR)
        _profile(cls.lecturer, cls.role_lecturer)
        _profile(cls.coord, cls.role_lecturer)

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

        cls.offering_other_unit, _ = create_or_get_course_offering(
            actor=cls.superuser,
            course=cls.course_other_unit,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=OTHER_UNIT,
            department=DEPT,
            specialization=OTHER_SPEC,
        )
        cls.offering_other_branch, _ = create_or_get_course_offering(
            actor=cls.superuser,
            course=cls.course_other_branch,
            term=cls.term,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        cls.offering_prev, _ = create_or_get_course_offering(
            actor=cls.superuser,
            course=cls.course_prev,
            term=cls.prev_term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        assign_course_staff(
            actor=cls.superuser,
            offering=cls.offering_prev,
            staff_profile=cls.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
        )

        cls.request_url = reverse("course_workspace:request_archive")
        cls.list_url = reverse("course_workspace:archive_requests")
        cls.my_courses_url = reverse("course_workspace:my_courses")
        cls.assign_url = reverse("course_workspace:assign_coordinators")
        cls.cdp_new_url = reverse("cdp_new")
        cls.home_url = reverse("dashboard_home")

    def _detail_url(self, pk):
        return reverse("course_workspace:archive_request_detail", args=[pk])

    def test_archive_request_page_requires_login(self):
        response = Client().get(self.request_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login", response.url)

    def test_normal_staff_cannot_request_archive(self):
        self.assertFalse(user_can_request_archive(self.lecturer))
        client = Client()
        self.assertTrue(client.login(username="h1f_lect", password="pass"))
        self.assertEqual(client.get(self.request_url).status_code, 403)

    def test_pc_can_request_archive_for_own_branch_unit(self):
        client = Client()
        self.assertTrue(client.login(username="h1f_pc", password="pass"))
        response = client.get(self.request_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.term.term_label)
        self.assertContains(response, "Electrical, Electronics")
        self.assertContains(response, "Computer Engineering")
        before = AuditLog.objects.filter(action="COURSE_TERM_ARCHIVE_REQUESTED").count()
        response = client.post(self.request_url, {"request_note": "Ready to archive"})
        self.assertEqual(response.status_code, 302)
        req = CourseTermArchiveRequest.objects.get(
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            term=self.term,
            status=CourseTermArchiveRequest.Status.REQUESTED,
        )
        self.assertEqual(req.request_note, "Ready to archive")
        self.assertEqual(
            AuditLog.objects.filter(action="COURSE_TERM_ARCHIVE_REQUESTED").count(),
            before + 1,
        )

    def test_pc_cannot_request_archive_for_another_branch(self):
        with self.assertRaises(PermissionDenied):
            create_archive_request(
                self.pc,
                term=self.term,
                branch=UtasBranch.SOHAR,
                unit=UNIT,
            )

    def test_pc_cannot_request_archive_for_another_unit(self):
        with self.assertRaises(PermissionDenied):
            create_archive_request(
                self.pc,
                term=self.term,
                branch=UtasBranch.MUSCAT,
                unit=OTHER_UNIT,
            )

    def test_duplicate_pending_request_blocked(self):
        create_archive_request(self.pc, term=self.term)
        with self.assertRaises(ValidationError) as ctx:
            create_archive_request(self.pc, term=self.term)
        self.assertIn("pending", str(ctx.exception).lower())

    def test_hou_sees_pending_for_own_branch_unit(self):
        req = create_archive_request(self.pc, term=self.term)
        client = Client()
        self.assertTrue(client.login(username="h1f_hou", password="pass"))
        response = client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.term.term_label)
        detail = client.get(self._detail_url(req.pk))
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(user_can_review_archive(self.hou, req))

    def test_hou_cannot_review_other_branch(self):
        req = create_archive_request(
            self.pc_other_branch, term=self.term, branch=UtasBranch.SOHAR, unit=UNIT
        )
        self.assertFalse(user_can_review_archive(self.hou, req))
        client = Client()
        self.assertTrue(client.login(username="h1f_hou", password="pass"))
        self.assertEqual(client.get(self._detail_url(req.pk)).status_code, 403)

    def test_hou_cannot_review_other_unit(self):
        req = create_archive_request(
            self.pc_other_unit, term=self.term, branch=UtasBranch.MUSCAT, unit=OTHER_UNIT
        )
        self.assertFalse(user_can_review_archive(self.hou, req))
        client = Client()
        self.assertTrue(client.login(username="h1f_hou", password="pass"))
        self.assertEqual(client.get(self._detail_url(req.pk)).status_code, 403)

    def test_superuser_can_review_all(self):
        req = create_archive_request(
            self.pc_other_branch, term=self.term, branch=UtasBranch.SOHAR, unit=UNIT
        )
        self.assertTrue(user_can_review_archive(self.superuser, req))
        client = Client()
        self.assertTrue(client.login(username="h1f_super", password="pass"))
        self.assertEqual(client.get(self._detail_url(req.pk)).status_code, 200)

    def test_hou_return_with_remarks_does_not_archive(self):
        req = create_archive_request(self.pc, term=self.term)
        before_audit = AuditLog.objects.filter(
            action="COURSE_TERM_ARCHIVE_RETURNED"
        ).count()
        return_archive_request(self.hou, req, remarks="Need more evidence")
        req.refresh_from_db()
        self.assertEqual(req.status, CourseTermArchiveRequest.Status.RETURNED)
        self.assertEqual(req.review_remarks, "Need more evidence")
        self.offering.refresh_from_db()
        self.assertEqual(self.offering.status, CourseOffering.Status.ACTIVE)
        self.assertEqual(
            AuditLog.objects.filter(action="COURSE_TERM_ARCHIVE_RETURNED").count(),
            before_audit + 1,
        )

    def test_pc_sees_returned_remarks_and_can_resubmit(self):
        req = create_archive_request(self.pc, term=self.term, request_note="First")
        return_archive_request(self.hou, req, remarks="Please confirm CLOs")
        client = Client()
        self.assertTrue(client.login(username="h1f_pc", password="pass"))
        response = client.get(self.my_courses_url)
        self.assertContains(response, "Please confirm CLOs")
        response = client.get(self.request_url)
        self.assertContains(response, "Please confirm CLOs")
        response = client.post(self.request_url, {"request_note": "Resubmitted"})
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CourseTermArchiveRequest.Status.REQUESTED)

    def test_hou_approve_archives_matching_offerings_only(self):
        req = create_archive_request(self.pc, term=self.term)
        before_approved = AuditLog.objects.filter(
            action="COURSE_TERM_ARCHIVE_APPROVED"
        ).count()
        before_offering = AuditLog.objects.filter(
            action="COURSE_OFFERING_ARCHIVED"
        ).count()
        approve_archive_request(self.hou, req, remarks="OK")
        req.refresh_from_db()
        self.assertEqual(req.status, CourseTermArchiveRequest.Status.APPROVED)

        self.offering.refresh_from_db()
        self.offering_other_unit.refresh_from_db()
        self.offering_other_branch.refresh_from_db()
        self.offering_prev.refresh_from_db()

        self.assertEqual(self.offering.status, CourseOffering.Status.ARCHIVED)
        self.assertEqual(self.offering.archived_by_id, self.hou.pk)
        self.assertIsNotNone(self.offering.archived_at)
        self.assertEqual(self.offering_other_unit.status, CourseOffering.Status.ACTIVE)
        self.assertEqual(self.offering_other_branch.status, CourseOffering.Status.ACTIVE)
        self.assertEqual(self.offering_prev.status, CourseOffering.Status.ACTIVE)

        self.assertEqual(
            AuditLog.objects.filter(action="COURSE_TERM_ARCHIVE_APPROVED").count(),
            before_approved + 1,
        )
        self.assertEqual(
            AuditLog.objects.filter(action="COURSE_OFFERING_ARCHIVED").count(),
            before_offering + 1,
        )

    def test_archived_offerings_visible_in_my_courses_archives(self):
        req = create_archive_request(self.pc, term=self.term)
        approve_archive_request(self.hou, req)
        client = Client()
        self.assertTrue(client.login(username="h1f_coord", password="pass"))
        response = client.get(self.my_courses_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Archives")
        self.assertContains(response, self.course.code)
        self.assertContains(response, "Archived")

    def test_archived_offerings_not_manageable_by_non_superuser(self):
        req = create_archive_request(self.pc, term=self.term)
        approve_archive_request(self.hou, req)
        self.offering.refresh_from_db()
        self.assertFalse(user_can_manage_course_offering(self.pc, self.offering))
        self.assertTrue(user_can_manage_course_offering(self.superuser, self.offering))

    def test_assignment_ui_blocked_for_archived_scope(self):
        req = create_archive_request(self.pc, term=self.term)
        approve_archive_request(self.hou, req)
        client = Client()
        self.assertTrue(client.login(username="h1f_pc", password="pass"))
        response = client.get(self.assign_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, ARCHIVED_SCOPE_MESSAGE)
        self.assertFalse(response.context["assignment_enabled"])
        before = CourseStaffAssignment.objects.filter(is_active=True).count()
        response = client.post(
            self.assign_url,
            {
                "action": "assign",
                "course_id": str(self.course.pk),
                "staff_profile_id": str(self.coord.staff_profile.pk),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            CourseStaffAssignment.objects.filter(is_active=True).count(), before
        )

    def test_cdp_create_cannot_use_archived_offering(self):
        req = create_archive_request(self.pc, term=self.term)
        approve_archive_request(self.hou, req)
        client = Client()
        self.assertTrue(client.login(username="h1f_coord", password="pass"))
        response = client.get(self.cdp_new_url)
        self.assertContains(response, CDP_NO_COORDINATOR_ASSIGNMENT)
        from apps.cdp_builder.models import CDPDocument

        before = CDPDocument.objects.count()
        client.post(self.cdp_new_url, {"offering_id": str(self.offering.pk)})
        self.assertEqual(CDPDocument.objects.count(), before)

    def test_opening_archive_pages_does_not_create_audit(self):
        req = create_archive_request(self.pc, term=self.term)
        client = Client()
        self.assertTrue(client.login(username="h1f_hou", password="pass"))
        before = AuditLog.objects.count()
        self.assertEqual(client.get(self.list_url).status_code, 200)
        self.assertEqual(client.get(self._detail_url(req.pk)).status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before)

        client2 = Client()
        self.assertTrue(client2.login(username="h1f_pc", password="pass"))
        before2 = AuditLog.objects.count()
        # Pending request redirects away from form; still no new audit on GET my courses.
        self.assertEqual(client2.get(self.my_courses_url).status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before2)

    def test_dashboard_home_still_renders(self):
        client = Client()
        self.assertTrue(client.login(username="h1f_pc", password="pass"))
        response = client.get(self.home_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My Courses")
        self.assertContains(response, "CDP Builder")
