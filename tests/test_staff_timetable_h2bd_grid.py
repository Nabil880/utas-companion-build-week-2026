"""COURSE-WORKSPACE-H2B-D: Staff Timetable grid placement UI."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.models import (
    CourseOffering,
    CourseStaffAssignment,
    StaffSemesterTimetable,
    StaffTimetableGridBlock,
)
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_UPDATED,
    GRID_END_MINUTES,
    GRID_INCOMPLETE_MESSAGE,
    GRID_START_MINUTES,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    add_timetable_grid_block,
    create_or_get_staff_timetable,
    is_grid_placement_complete,
    remove_timetable_grid_block,
    submit_staff_timetable,
)
from apps.workflows.models import AuditLog
from tests.staff_timetable_test_helpers import ensure_grid_placement_complete
from tests.staff_timetable_sig_utils import staff_tt_signature_file

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class StaffTimetableH2BDGridTests(TestCase):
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
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None, end_date=None
        )
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

        cls.course = Course.objects.create(
            code="H2BD100",
            title="Grid Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=3,
            active=True,
        )
        cls.owner = User.objects.create_user(
            username="h2bd_owner", email="h2bd.owner@example.com", password="pass"
        )
        cls.unrelated = User.objects.create_user(
            username="h2bd_other", email="h2bd.other@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="h2bd_pc", email="h2bd.pc@example.com", password="pass"
        )
        cls.owner_sp = StaffProfile.objects.create(
            user=cls.owner,
            name="Owner Staff",
            email=cls.owner.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.unrelated,
            name="Unrelated",
            email=cls.unrelated.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="PC Muscat",
            email=cls.pc.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        cls.offering = CourseOffering.objects.create(
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            status=CourseOffering.Status.ACTIVE,
            created_by=cls.pc,
        )
        CourseStaffAssignment.objects.create(
            offering=cls.offering,
            staff_profile=cls.owner_sp,
            role=CourseStaffAssignment.Role.COORDINATOR,
            assigned_by=cls.pc,
            is_active=True,
        )

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def _tt_with_line(self, sections="1, 3"):
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        tt = result.timetable
        line = add_or_update_timetable_course_line(
            self.owner, tt, self.offering, sections
        )
        return tt, line

    def _grid_url(self, tt):
        return reverse("course_workspace:staff_timetable_grid", args=[tt.pk])

    # Access
    def test_01_grid_requires_login(self):
        tt, _ = self._tt_with_line()
        resp = Client().get(self._grid_url(tt))
        self.assertEqual(resp.status_code, 302)

    def test_02_owner_draft_can_access(self):
        tt, _ = self._tt_with_line()
        resp = self._client(self.owner).get(self._grid_url(tt))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Add grid block")

    def test_03_owner_returned_can_access(self):
        tt, _ = self._tt_with_line("1")
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        from apps.course_workspace.timetable_services import return_staff_timetable

        return_staff_timetable(self.pc, tt, "fix")
        resp = self._client(self.owner).get(self._grid_url(tt))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Add grid block")

    def test_04_submitted_no_edit(self):
        tt, _ = self._tt_with_line("1")
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        resp = self._client(self.owner).get(self._grid_url(tt))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Add grid block")

    def test_05_approved_no_edit(self):
        tt, _ = self._tt_with_line("1")
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        from apps.course_workspace.timetable_services import approve_staff_timetable

        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        resp = self._client(self.owner).get(self._grid_url(tt))
        self.assertNotContains(resp, "Add grid block")

    def test_06_unrelated_denied(self):
        tt, _ = self._tt_with_line()
        resp = self._client(self.unrelated).get(self._grid_url(tt))
        self.assertEqual(resp.status_code, 403)

    def test_07_reviewer_sees_grid_cannot_edit(self):
        tt, _ = self._tt_with_line("1")
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        review = self._client(self.pc).get(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk])
        )
        self.assertEqual(review.status_code, 200)
        self.assertContains(review, "Timetable Grid")
        self.assertContains(review, "Sunday")
        grid = self._client(self.pc).get(self._grid_url(tt))
        # PC can view (same branch/unit) but should not get add form as non-owner
        self.assertEqual(grid.status_code, 200)
        self.assertNotContains(grid, "Add grid block")

    # Display / add
    def test_08_09_grid_shows_days_and_slots(self):
        tt, _ = self._tt_with_line()
        resp = self._client(self.owner).get(self._grid_url(tt))
        for day in ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday"):
            self.assertContains(resp, day)
        self.assertContains(resp, "08:00–08:30")
        self.assertContains(resp, "17:30–18:00")

    def test_10_form_lists_sections(self):
        tt, _ = self._tt_with_line("1, 3")
        resp = self._client(self.owner).get(self._grid_url(tt))
        self.assertContains(resp, "H2BD100 — section 1")
        self.assertContains(resp, "H2BD100 — section 3")

    def test_11_12_13_valid_block_creates_label_theory_duration(self):
        tt, line = self._tt_with_line("1")
        client = self._client(self.owner)
        resp = client.post(
            self._grid_url(tt),
            {
                "block_type": "COURSE_SECTION",
                "section_choice": f"{line.pk}:1",
                "day": "SUN",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 120),
                "custom_label": "",
                "location": "T1",
            },
        )
        self.assertEqual(resp.status_code, 302)
        block = StaffTimetableGridBlock.objects.get(timetable=tt)
        self.assertEqual(block.label, "H2BD100 // 1 // T1")
        self.assertEqual(block.end_minutes - block.start_minutes, 120)

    # Validation
    def test_14_reject_outside_range(self):
        tt, line = self._tt_with_line("1")
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.owner,
                tt,
                line,
                day="MON",
                start_minutes=7 * 60,
                end_minutes=9 * 60,
                section_number=1,
            location="T1",
        )

    def test_15_reject_non_30(self):
        tt, line = self._tt_with_line("1")
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.owner,
                tt,
                line,
                day="MON",
                start_minutes=8 * 60 + 15,
                end_minutes=10 * 60 + 15,
                section_number=1,
            location="T1",
        )

    def test_16_reject_end_before_start(self):
        tt, line = self._tt_with_line("1")
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.owner,
                tt,
                line,
                day="MON",
                start_minutes=10 * 60,
                end_minutes=8 * 60,
                section_number=1,
            location="T1",
        )

    def test_17_reject_overlap_same_day(self):
        tt, line = self._tt_with_line("1, 3")
        add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="WED",
            start_minutes=8 * 60,
            end_minutes=10 * 60,
            section_number=1,
            location="T1",
        )
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.owner,
                tt,
                line,
                day="WED",
                start_minutes=9 * 60,
                end_minutes=11 * 60,
                section_number=3,
            location="T1",
        )

    def test_18_allow_same_time_different_day(self):
        tt, line = self._tt_with_line("1, 3")
        add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="SUN",
            start_minutes=8 * 60,
            end_minutes=10 * 60,
            section_number=1,
            location="T1",
        )
        block2 = add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="MON",
            start_minutes=8 * 60,
            end_minutes=10 * 60,
            section_number=3,
            location="T1",
        )
        self.assertEqual(block2.day, "MON")

    def test_19_reject_wrong_duration(self):
        tt, line = self._tt_with_line("1")
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.owner,
                tt,
                line,
                day="SUN",
                start_minutes=8 * 60,
                end_minutes=9 * 60,
                section_number=1,
            location="T1",
        )

    def test_20_reject_invalid_section(self):
        tt, line = self._tt_with_line("1")
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.owner,
                tt,
                line,
                day="SUN",
                start_minutes=8 * 60,
                end_minutes=10 * 60,
                section_number=9,
            location="T1",
        )

    # Coverage
    def test_21_22_23_coverage_summary(self):
        tt, line = self._tt_with_line("1, 3")
        client = self._client(self.owner)
        resp = client.get(self._grid_url(tt))
        self.assertContains(resp, "Missing:")
        self.assertContains(resp, "1, 3")
        add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="SUN",
            start_minutes=8 * 60,
            end_minutes=10 * 60,
            section_number=1,
            location="T1",
        )
        resp = client.get(self._grid_url(tt))
        self.assertContains(resp, "Placed:")
        self.assertFalse(is_grid_placement_complete(tt))
        add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="MON",
            start_minutes=8 * 60,
            end_minutes=10 * 60,
            section_number=3,
            location="T1",
        )
        self.assertTrue(is_grid_placement_complete(tt))
        resp = client.get(self._grid_url(tt))
        self.assertContains(resp, "Grid placement complete")

    # Submit gating
    def test_24_submit_blocked_incomplete(self):
        tt, _ = self._tt_with_line("1, 3")
        with self.assertRaises(ValidationError) as ctx:
            submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        self.assertIn(GRID_INCOMPLETE_MESSAGE, str(ctx.exception))

    def test_25_26_submit_succeeds_when_complete_with_audit(self):
        tt, _ = self._tt_with_line("1")
        ensure_grid_placement_complete(self.owner, tt)
        AuditLog.objects.all().delete()
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.SUBMITTED)
        self.assertTrue(
            AuditLog.objects.filter(action="STAFF_TIMETABLE_SUBMITTED").exists()
        )

    # Read-only
    def test_27_28_29_detail_review_approved_show_grid(self):
        tt, _ = self._tt_with_line("1")
        ensure_grid_placement_complete(self.owner, tt)
        detail = self._client(self.owner).get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(detail, "Timetable Grid")
        self.assertContains(detail, "Sunday")
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        review = self._client(self.pc).get(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk])
        )
        self.assertContains(review, "Timetable Grid")
        from apps.course_workspace.timetable_services import approve_staff_timetable

        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        approved = self._client(self.owner).get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(approved, "Timetable Grid")
        self.assertNotContains(approved, "Add grid block")

    # Audit
    def test_30_31_32_grid_audit_and_no_page_view(self):
        tt, line = self._tt_with_line("1")
        AuditLog.objects.all().delete()
        self._client(self.owner).get(self._grid_url(tt))
        self.assertEqual(AuditLog.objects.count(), 0)
        block = add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="SUN",
            start_minutes=8 * 60,
            end_minutes=10 * 60,
            section_number=1,
            location="T1",
        )
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).exists()
        )
        AuditLog.objects.all().delete()
        remove_timetable_grid_block(self.owner, block)
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).exists()
        )

    def test_36_dashboard_home(self):
        resp = self._client(self.owner).get(reverse("dashboard_home"))
        self.assertEqual(resp.status_code, 200)
