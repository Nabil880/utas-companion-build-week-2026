"""COURSE-WORKSPACE-H2B-D-C: Grid feedback and placed-block display polish."""

from __future__ import annotations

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
    StaffTimetableGridBlock,
)
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_UPDATED,
    BLOCK_TYPE_COURSE_SECTION,
    BLOCK_TYPE_CUSTOM,
    GRID_START_MINUTES,
)
from apps.course_workspace.timetable_grid_display import build_timetable_grid_display
from apps.course_workspace.timetable_helpers import format_staff_time_range
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    add_timetable_custom_grid_block,
    add_timetable_grid_block,
    create_or_get_staff_timetable,
)
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class StaffTimetableH2BDCGridFeedbackTests(TestCase):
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
            code="H2BDC100",
            title="Feedback Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=1,
            active=True,
        )
        cls.owner = User.objects.create_user(
            username="h2bdc_owner", email="h2bdc.owner@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="h2bdc_pc", email="h2bdc.pc@example.com", password="pass"
        )
        cls.owner_sp = StaffProfile.objects.create(
            user=cls.owner,
            name="H2BDC Owner",
            email=cls.owner.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="H2BDC PC",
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
            created_by=cls.pc,
        )
        CourseStaffAssignment.objects.create(
            offering=cls.offering,
            staff_profile=cls.owner_sp,
            role=CourseStaffAssignment.Role.COORDINATOR,
            assigned_by=cls.pc,
            is_active=True,
        )

    def _client(self, user=None):
        client = Client()
        client.force_login(user or self.owner)
        return client

    def _tt(self):
        return create_or_get_staff_timetable(self.owner, term=self.term).timetable

    def _grid_url(self, tt):
        return reverse("course_workspace:staff_timetable_grid", args=[tt.pk])

    def test_01_02_successful_add_redirects_with_success(self):
        tt = self._tt()
        line = add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        client = self._client()

        custom = client.post(
            self._grid_url(tt),
            {
                "block_type": BLOCK_TYPE_CUSTOM,
                "section_choice": "",
                "custom_label": "Office Hours",
                "day": "TUE",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 120),
                "location": "T1",
            },
        )
        self.assertEqual(custom.status_code, 302)
        follow = client.get(self._grid_url(tt))
        self.assertContains(follow, "Grid block added.")
        self.assertEqual(tt.grid_blocks.filter(label="Office Hours // T1").count(), 1)

        section = client.post(
            self._grid_url(tt),
            {
                "block_type": BLOCK_TYPE_COURSE_SECTION,
                "section_choice": f"{line.pk}:1",
                "custom_label": "",
                "day": "SUN",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 120),
                "location": "T1",
            },
        )
        self.assertEqual(section.status_code, 302)
        follow2 = client.get(self._grid_url(tt))
        self.assertContains(follow2, "Grid block added.")
        self.assertTrue(tt.grid_blocks.filter(label="H2BDC100 // 1 // T1").exists())

    def test_03_04_05_06_overlap_names_conflict_no_create(self):
        tt = self._tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        add_timetable_custom_grid_block(
            self.owner,
            tt,
            day="TUE",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            custom_label="Office Hours",
        )
        before = tt.grid_blocks.count()
        client = self._client()
        resp = client.post(
            self._grid_url(tt),
            {
                "block_type": BLOCK_TYPE_CUSTOM,
                "section_choice": "",
                "custom_label": "Committee Meeting",
                "day": "TUE",
                "start_minutes": str(GRID_START_MINUTES + 30),
                "end_minutes": str(GRID_START_MINUTES + 90),
                "location": "T1",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(tt.grid_blocks.count(), before)
        self.assertContains(resp, "Office Hours")
        self.assertContains(resp, "Tuesday")
        self.assertContains(resp, "8:00 AM")
        self.assertContains(resp, "10:00 AM")
        self.assertContains(resp, "Please choose another time.")
        self.assertNotContains(resp, "Grid block overlaps another block on the same day.")

        # Duplicate same block
        dup = client.post(
            self._grid_url(tt),
            {
                "block_type": BLOCK_TYPE_CUSTOM,
                "section_choice": "",
                "custom_label": "Office Hours",
                "day": "TUE",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 120),
                "location": "T1",
            },
        )
        self.assertEqual(dup.status_code, 200)
        self.assertEqual(tt.grid_blocks.count(), before)
        self.assertContains(dup, "overlaps with Office Hours on Tuesday")

    def test_07_08_09_10_11_placed_blocks_staff_facing_and_sorted(self):
        tt = self._tt()
        line = add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        # Add out of order: Wednesday custom, then Sunday section, then Monday custom
        add_timetable_custom_grid_block(
            self.owner,
            tt,
            day="WED",
            start_minutes=GRID_START_MINUTES + 60,
            end_minutes=GRID_START_MINUTES + 120,
            custom_label="Advising Hour",
        )
        add_timetable_grid_block(
            self.owner,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES + 120,
            end_minutes=GRID_START_MINUTES + 240,
            section_number=1,
            location="T1",
        )
        add_timetable_custom_grid_block(
            self.owner,
            tt,
            day="MON",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 60,
            custom_label="Committee Meeting",
        )

        display = build_timetable_grid_display(tt)
        labels = [row.title for row in display.placed_blocks]
        self.assertEqual(
            labels,
            ["H2BDC100 // 1 // T1", "Committee Meeting", "Advising Hour"],
        )
        for row in display.placed_blocks:
            self.assertNotIn("min from midnight", row.meta_line)
            self.assertIn("AM", row.time_range)
            self.assertIn("–", row.time_range)

        section_row = display.placed_blocks[0]
        self.assertEqual(section_row.title, "H2BDC100 // 1 // T1")
        self.assertIn("Course section", section_row.meta_line)
        self.assertIn("Sunday", section_row.meta_line)
        self.assertEqual(
            section_row.time_range,
            format_staff_time_range(GRID_START_MINUTES + 120, GRID_START_MINUTES + 240),
        )

        custom_row = next(r for r in display.placed_blocks if r.title == "Committee Meeting")
        self.assertIn("Custom activity", custom_row.meta_line)
        self.assertIn("Monday", custom_row.meta_line)

        client = self._client()
        resp = client.get(self._grid_url(tt))
        self.assertNotContains(resp, "min from midnight")
        self.assertContains(resp, "H2BDC100 // 1")
        self.assertContains(resp, "Course section · Sunday ·")
        self.assertContains(resp, "Committee Meeting")
        self.assertContains(resp, "Custom activity · Monday ·")

    def test_12_13_14_audit_behavior(self):
        tt = self._tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        AuditLog.objects.all().delete()
        client = self._client()
        client.get(self._grid_url(tt))
        self.assertFalse(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).exists()
        )

        client.post(
            self._grid_url(tt),
            {
                "block_type": BLOCK_TYPE_CUSTOM,
                "section_choice": "",
                "custom_label": "Office Hours",
                "day": "THU",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 60),
                "location": "T1",
            },
        )
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).exists()
        )
        AuditLog.objects.all().delete()

        # Failed overlap — no audit
        with self.assertRaises(ValidationError):
            add_timetable_custom_grid_block(
                self.owner,
                tt,
                day="THU",
                start_minutes=GRID_START_MINUTES,
                end_minutes=GRID_START_MINUTES + 30,
                custom_label="Other",
            )
        self.assertFalse(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).exists()
        )
        failed_post = client.post(
            self._grid_url(tt),
            {
                "block_type": BLOCK_TYPE_CUSTOM,
                "section_choice": "",
                "custom_label": "Other",
                "day": "THU",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 30),
                "location": "T1",
            },
        )
        self.assertEqual(failed_post.status_code, 200)
        self.assertFalse(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).exists()
        )
