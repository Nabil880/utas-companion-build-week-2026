"""StaffProfile-preferred display names for staff-facing UI."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.display import get_staff_display_name
from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.models import (
    CourseOffering,
    CourseStaffAssignment,
    StaffSemesterTimetable,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    create_or_get_staff_timetable,
    submit_staff_timetable,
)
from tests.staff_timetable_test_helpers import ensure_grid_placement_complete
from tests.staff_timetable_sig_utils import (
    DRAWN_SIGNATURE_DATA_URL,
    staff_tt_signature_file,
)

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class StaffProfileDisplayNameHelperTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

    def test_prefers_staff_profile_name(self):
        user = User.objects.create_user(
            username="ahlam.alshukaili",
            email="ahlam.dn@example.com",
            password="pass",
            first_name="",
            last_name="",
        )
        StaffProfile.objects.create(
            user=user,
            name="Dr. Ahlam Ibrahim Said Al Shukaili",
            email=user.email,
            role=self.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(
            get_staff_display_name(user),
            "Dr. Ahlam Ibrahim Said Al Shukaili",
        )

    def test_falls_back_to_full_name_when_profile_name_blank(self):
        user = User.objects.create_user(
            username="fallback.full",
            email="fallback.full@example.com",
            password="pass",
            first_name="Ahlam",
            last_name="Al Shukaili",
        )
        StaffProfile.objects.create(
            user=user,
            name="",
            email=user.email,
            role=self.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(get_staff_display_name(user), "Ahlam Al Shukaili")

    def test_falls_back_to_username_when_no_profile_or_full_name(self):
        user = User.objects.create_user(
            username="lonely.user",
            email="lonely@example.com",
            password="pass",
            first_name="",
            last_name="",
        )
        self.assertEqual(get_staff_display_name(user), "lonely.user")

    def test_none_returns_empty(self):
        self.assertEqual(get_staff_display_name(None), "")


class StaffProfileDisplayNameUITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_deputy, _ = Role.objects.get_or_create(
            key="DEPUTY_PC", defaults={"name": "Deputy Program Coordinator"}
        )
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
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

        cls.course = Course.objects.create(
            code="H2BCD200",
            title="Display Name Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=0,
            active=True,
        )

        cls.owner = User.objects.create_user(
            username="dn_owner",
            email="dn.owner@example.com",
            password="pass",
            first_name="",
            last_name="",
        )
        cls.reviewer = User.objects.create_user(
            username="ahlam.alshukaili.dn",
            email="ahlam.dn.ui@example.com",
            password="pass",
            first_name="",
            last_name="",
        )

        cls.owner_sp = StaffProfile.objects.create(
            user=cls.owner,
            name="Yusuf Display Owner",
            email=cls.owner.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        cls.reviewer_sp = StaffProfile.objects.create(
            user=cls.reviewer,
            name="Dr. Ahlam Ibrahim Said Al Shukaili",
            email=cls.reviewer.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        # Deputy required for PC submit path; lecturer routes to PC.
        StaffProfile.objects.create(
            user=User.objects.create_user(
                username="dn_dep", email="dn.dep@example.com", password="pass"
            ),
            name="Deputy Display",
            email="dn.dep@example.com",
            role=cls.role_deputy,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )

        offering = CourseOffering.objects.create(
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            status=CourseOffering.Status.ACTIVE,
            created_by=cls.owner,
        )
        CourseStaffAssignment.objects.create(
            offering=offering,
            staff_profile=cls.owner_sp,
            role=CourseStaffAssignment.Role.COORDINATOR,
            is_active=True,
            assigned_by=cls.owner,
        )
        cls.offering = offering

    def setUp(self):
        StaffSemesterTimetable.objects.filter(staff_profile=self.owner_sp).delete()

    def test_topbar_shows_staff_profile_name(self):
        client = Client()
        client.force_login(self.reviewer)
        resp = client.get(reverse("dashboard_home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Dr. Ahlam Ibrahim Said Al Shukaili")
        self.assertNotContains(resp, "ahlam.alshukaili.dn")

    def test_submit_success_message_uses_reviewer_staff_profile_name(self):
        result = create_or_get_staff_timetable(self.owner, self.term)
        self.assertTrue(result.ok)
        tt = result.timetable
        add_or_update_timetable_course_line(
            self.owner, tt, self.offering, sections_raw="1"
        )
        ensure_grid_placement_complete(self.owner, tt)
        client = Client()
        client.force_login(self.owner)
        resp = client.post(
            reverse("course_workspace:staff_timetable_submit", kwargs={"pk": tt.pk}),
            {"signature_data": DRAWN_SIGNATURE_DATA_URL},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Staff timetable submitted for approval.")
        self.assertContains(resp, "Dr. Ahlam Ibrahim Said Al Shukaili")
        self.assertNotContains(resp, "ahlam.alshukaili.dn")

    def test_my_tasks_by_uses_submitter_staff_profile_name(self):
        result = create_or_get_staff_timetable(self.owner, self.term)
        self.assertTrue(result.ok)
        tt = result.timetable
        add_or_update_timetable_course_line(
            self.owner, tt, self.offering, sections_raw="1"
        )
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.SUBMITTED)
        self.assertEqual(tt.submitted_to_id, self.reviewer.pk)

        client = Client()
        client.force_login(self.reviewer)
        resp = client.get(reverse("dashboard_home"))
        html = resp.content.decode().split("My Tasks", 1)[1].split(
            "Tasks I Issued", 1
        )[0]
        self.assertIn("By: Yusuf Display Owner", html)
        self.assertIn("Review staff timetable", html)
