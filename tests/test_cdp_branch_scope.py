from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.cdp_branch_scope import (
    CDP_BRANCH_ASSIGNMENT_ERROR,
    CDP_DUPLICATE_DELIVERY_ERROR,
    find_conflicting_cdp,
)
from apps.cdp_builder.course_workspace_create import (
    academic_year_from_offering_term,
    semester_term_from_offering,
)
from apps.cdp_builder.models import CDPDocument
from apps.course_workspace.models import CourseOffering, CourseStaffAssignment

User = get_user_model()


class CdpBranchScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(
            code="EGCO4100",
            title="Branch Scope Course",
            active=True,
        )
        cls.muscat_user = User.objects.create_user(
            username="cdp_muscat_owner",
            email="muscat.owner@example.com",
            password="pass-muscat",
        )
        cls.shinas_user = User.objects.create_user(
            username="cdp_shinas_owner",
            email="shinas.owner@example.com",
            password="pass-shinas",
        )
        cls.no_profile_user = User.objects.create_user(
            username="cdp_no_profile",
            email="noprofile@example.com",
            password="pass-noprofile",
        )
        StaffProfile.objects.create(
            user=cls.muscat_user,
            name="Muscat Owner",
            email=cls.muscat_user.email,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.shinas_user,
            name="Shinas Owner",
            email=cls.shinas_user.email,
            branch=UtasBranch.SHINAS,
        )

        today = timezone.localdate()
        AcademicTermSequence.objects.update(start_date=None, end_date=None)
        cls.term = AcademicTermSequence.objects.create(
            term_label="2098 Spring Branch Scope",
            year=2098,
            term_code=AcademicTermSequence.TERM_SPRING,
            semester_number=9801,
            sort_order=9801,
            start_date=today - timedelta(days=14),
            end_date=today + timedelta(days=60),
            is_active=True,
        )
        cls.muscat_offering = CourseOffering.objects.create(
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit="Engineering",
            status=CourseOffering.Status.ACTIVE,
            created_by=cls.muscat_user,
        )
        cls.shinas_offering = CourseOffering.objects.create(
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.SHINAS,
            unit="Engineering",
            status=CourseOffering.Status.ACTIVE,
            created_by=cls.shinas_user,
        )
        CourseStaffAssignment.objects.create(
            offering=cls.muscat_offering,
            staff_profile=cls.muscat_user.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            assigned_by=cls.muscat_user,
        )
        CourseStaffAssignment.objects.create(
            offering=cls.shinas_offering,
            staff_profile=cls.shinas_user.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            assigned_by=cls.shinas_user,
        )

    def _create_via_post(self, user, password):
        self.client.login(username=user.username, password=password)
        offering = {
            self.muscat_user.pk: self.muscat_offering,
            self.shinas_user.pk: self.shinas_offering,
        }.get(user.pk)
        return self.client.post(
            reverse("cdp_new"),
            {"offering_id": str(offering.pk) if offering else ""},
        )

    def test_create_sets_branch_from_staff_profile(self):
        response = self._create_via_post(self.muscat_user, "pass-muscat")
        self.assertEqual(response.status_code, 302)
        doc = CDPDocument.objects.get(owner=self.muscat_user, course_code=self.course.code)
        self.assertEqual(doc.branch, UtasBranch.MUSCAT)

    def test_create_blocked_when_user_has_no_staff_profile(self):
        response = self._create_via_post(self.no_profile_user, "pass-noprofile")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, CDP_BRANCH_ASSIGNMENT_ERROR)
        self.assertFalse(CDPDocument.objects.filter(owner=self.no_profile_user).exists())

    def test_new_page_has_no_branch_dropdown(self):
        self.client.login(username="cdp_muscat_owner", password="pass-muscat")
        response = self.client.get(reverse("cdp_new"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="branch"')
        self.assertContains(response, "Delivery branch")

    def test_edit_page_shows_read_only_branch_not_editable_field(self):
        doc = CDPDocument.objects.create(
            owner=self.muscat_user,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="DRAFT",
            data={"semester_term": "Spring"},
        )
        self.client.login(username="cdp_muscat_owner", password="pass-muscat")
        response = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Delivery branch")
        self.assertContains(response, "Muscat")
        self.assertNotContains(response, 'name="branch"')

    def test_duplicate_blocked_same_branch_course_term_year(self):
        year = academic_year_from_offering_term(self.muscat_offering)
        semester_term = semester_term_from_offering(self.muscat_offering)
        CDPDocument.objects.create(
            owner=self.muscat_user,
            course_code=self.course.code,
            course_title=self.course.title,
            semester=semester_term,
            academic_year=year,
            branch=UtasBranch.MUSCAT,
            status="DRAFT",
            data={"semester_term": semester_term},
        )
        response = self._create_via_post(self.muscat_user, "pass-muscat")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, CDP_DUPLICATE_DELIVERY_ERROR)
        self.assertEqual(
            CDPDocument.objects.filter(owner=self.muscat_user, course_code=self.course.code).count(),
            1,
        )

    def test_same_course_allowed_across_different_branches(self):
        year = academic_year_from_offering_term(self.muscat_offering)
        semester_term = semester_term_from_offering(self.muscat_offering)
        CDPDocument.objects.create(
            owner=self.muscat_user,
            course_code=self.course.code,
            course_title=self.course.title,
            semester=semester_term,
            academic_year=year,
            branch=UtasBranch.MUSCAT,
            status="DRAFT",
            data={"semester_term": semester_term},
        )
        response = self._create_via_post(self.shinas_user, "pass-shinas")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            CDPDocument.objects.filter(owner=self.shinas_user, branch=UtasBranch.SHINAS).exists()
        )

    def test_clone_sets_branch_from_cloner_not_source(self):
        source = CDPDocument.objects.create(
            owner=self.muscat_user,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Spring",
            academic_year="2024-25",
            branch=UtasBranch.SHINAS,
            status="APPROVED",
            data={"semester_term": "Fall"},
        )
        self.client.login(username="cdp_muscat_owner", password="pass-muscat")
        response = self.client.get(reverse("cdp_clone", args=[source.id]))
        self.assertEqual(response.status_code, 302)
        clone = CDPDocument.objects.filter(owner=self.muscat_user).exclude(pk=source.pk).latest("id")
        self.assertEqual(clone.branch, UtasBranch.MUSCAT)
        self.assertNotEqual(clone.branch, source.branch)

    def test_find_conflicting_cdp_ignores_rejected(self):
        CDPDocument.objects.create(
            owner=self.muscat_user,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="REJECTED",
            data={"semester_term": "Spring"},
        )
        conflict = find_conflicting_cdp(
            course_code=self.course.code,
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            semester_term="Spring",
        )
        self.assertIsNone(conflict)

    def test_backfill_command_reports_missing_branch(self):
        legacy = CDPDocument.objects.create(
            owner=self.muscat_user,
            course_code="LEG9999",
            course_title="Legacy",
            semester="Spring",
            academic_year="2025-26",
            branch="",
            status="DRAFT",
        )
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("report_cdp_branch_backfill", stdout=out)
        output = out.getvalue()
        self.assertIn("CDPs with missing branch: 1", output)
        legacy.refresh_from_db()
        self.assertEqual(legacy.branch, "")

        out_apply = StringIO()
        call_command("report_cdp_branch_backfill", "--apply", stdout=out_apply)
        legacy.refresh_from_db()
        self.assertEqual(legacy.branch, UtasBranch.MUSCAT)
