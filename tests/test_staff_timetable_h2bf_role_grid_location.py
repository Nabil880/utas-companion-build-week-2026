"""COURSE-WORKSPACE-H2B-F: role-aware Staff Timetable grid, location, workload."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from docx import Document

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
    COURSE_HOURS_HELP_PRACTICAL,
    COURSE_HOURS_HELP_THEORY,
    GRID_LOCATION_REQUIRED_MESSAGE,
    GRID_START_MINUTES,
    HOURS_COLUMN_PRACTICAL,
    HOURS_COLUMN_THEORY,
)
from apps.course_workspace.timetable_docx import render_staff_timetable_docx_bytes
from apps.course_workspace.timetable_grid_display import build_timetable_grid_display
from apps.course_workspace.timetable_helpers import (
    build_weekly_workload_rows,
    calculate_course_lines_contact_total,
    make_custom_grid_block_label,
    make_grid_block_label,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    add_timetable_custom_grid_block,
    add_timetable_grid_block,
    approve_staff_timetable,
    create_or_get_staff_timetable,
    submit_staff_timetable,
)
from apps.workflows.models import AuditLog
from tests.staff_timetable_test_helpers import ensure_grid_placement_complete
from tests.staff_timetable_sig_utils import staff_tt_signature_file

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


def _docx_text(data: bytes) -> str:
    doc = Document(BytesIO(data))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


class StaffTimetableH2BFRoleGridLocationTests(TestCase):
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
            year=2026,
            term_code=AcademicTermSequence.TERM_SPRING,
            defaults={
                "term_label": "2026 Spring H2BF",
                "semester_number": 9069,
                "sort_order": 9069,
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
            code="EGCP1130",
            title="Programming Foundations",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=3,
            active=True,
        )

        cls.pc = User.objects.create_user(
            username="h2bf_pc", email="h2bf.pc@example.com", password="pass"
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="H2BF PC",
            email=cls.pc.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )

        cls.coord = cls._make_staff("h2bf_coord", "Coordinator Staff")
        cls.lect = cls._make_staff("h2bf_lect", "Lecturer Staff")
        cls.instr = cls._make_staff("h2bf_instr", "Instructor Staff")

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
            staff_profile=cls.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            assigned_by=cls.pc,
            is_active=True,
        )
        CourseStaffAssignment.objects.create(
            offering=cls.offering,
            staff_profile=cls.lect.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
            assigned_by=cls.pc,
            is_active=True,
        )
        CourseStaffAssignment.objects.create(
            offering=cls.offering,
            staff_profile=cls.instr.staff_profile,
            role=CourseStaffAssignment.Role.INSTRUCTOR,
            assigned_by=cls.pc,
            is_active=True,
        )

    @classmethod
    def _make_staff(cls, username, name):
        user = User.objects.create_user(
            username=username, email=f"{username}@example.com", password="pass"
        )
        StaffProfile.objects.create(
            user=user,
            name=name,
            email=user.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        return user

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def _tt(self, user, sections="1"):
        result = create_or_get_staff_timetable(user, term=self.term)
        tt = result.timetable
        line = add_or_update_timetable_course_line(user, tt, self.offering, sections)
        return tt, line

    # --- Display codes ---

    def test_01_instructor_assigned_course_shows_p_suffix(self):
        tt, _ = self._tt(self.instr)
        resp = self._client(self.instr).get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertContains(resp, "EGCP1130P")
        self.assertNotContains(resp, ">EGCP1130</strong>")

    def test_02_coordinator_assigned_course_no_p(self):
        tt, _ = self._tt(self.coord)
        resp = self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertContains(resp, "EGCP1130")
        self.assertNotContains(resp, "EGCP1130P")

    def test_03_lecturer_assigned_course_no_p(self):
        tt, _ = self._tt(self.lect)
        resp = self._client(self.lect).get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertContains(resp, "EGCP1130")
        self.assertNotContains(resp, "EGCP1130P")

    def test_04_instructor_grid_block_label_p_suffix(self):
        tt, line = self._tt(self.instr)
        block = add_timetable_grid_block(
            self.instr,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 180,
            section_number=1,
            location="N429",
        )
        self.assertEqual(block.label, "EGCP1130P // 1 // N429")

    def test_05_coordinator_lecturer_grid_block_label_no_p(self):
        tt, line = self._tt(self.coord)
        block = add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="N429",
        )
        self.assertEqual(block.label, "EGCP1130 // 1 // N429")
        tt2, line2 = self._tt(self.lect)
        block2 = add_timetable_grid_block(
            self.lect,
            tt2,
            line2,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="N429",
        )
        self.assertEqual(block2.label, "EGCP1130 // 1 // N429")

    # --- Role-aware hours ---

    def test_06_07_coordinator_lecturer_use_theory(self):
        _, line = self._tt(self.coord)
        self.assertEqual(line.catalog_contact_hours, Decimal("2"))
        self.assertEqual(line.course_hours, Decimal("2"))
        _, line2 = self._tt(self.lect, sections="1,2")
        self.assertEqual(line2.catalog_contact_hours, Decimal("2"))
        self.assertEqual(line2.course_hours, Decimal("4"))

    def test_08_instructor_uses_practical(self):
        _, line = self._tt(self.instr, sections="1,2")
        self.assertEqual(line.catalog_contact_hours, Decimal("3"))
        self.assertEqual(line.course_hours, Decimal("6"))

    def test_09_10_hours_column_labels(self):
        tt_i, _ = self._tt(self.instr)
        edit_i = self._client(self.instr).get(
            reverse("course_workspace:staff_timetable_edit", args=[tt_i.pk])
        )
        self.assertEqual(edit_i.context["hours_column_label"], HOURS_COLUMN_PRACTICAL)
        self.assertContains(edit_i, "Practical hours")

        tt_c, _ = self._tt(self.coord)
        edit_c = self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_edit", args=[tt_c.pk])
        )
        self.assertEqual(edit_c.context["hours_column_label"], HOURS_COLUMN_THEORY)
        self.assertContains(edit_c, "Theory hours")

    def test_11_12_help_text(self):
        tt_i, _ = self._tt(self.instr)
        edit_i = self._client(self.instr).get(
            reverse("course_workspace:staff_timetable_edit", args=[tt_i.pk])
        )
        self.assertEqual(edit_i.context["course_hours_help"], COURSE_HOURS_HELP_PRACTICAL)
        self.assertContains(edit_i, "practical hours × number of distinct sections")

        tt_c, _ = self._tt(self.coord)
        edit_c = self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_edit", args=[tt_c.pk])
        )
        self.assertEqual(edit_c.context["course_hours_help"], COURSE_HOURS_HELP_THEORY)
        self.assertContains(edit_c, "theory hours × number of distinct sections")

    # --- Weekly workload summary ---

    def test_13_14_15_edit_weekly_summary_hides_legacy_fields(self):
        tt, _ = self._tt(self.coord)
        resp = self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertContains(resp, "Weekly workload summary")
        self.assertNotContains(resp, "Project supervision hours")
        self.assertNotContains(resp, "Committee hours")

    def test_16_draft_shows_course_contact_in_summary(self):
        tt, _ = self._tt(self.coord)
        resp = self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        # Course line exists → one grouped course row (not section labels).
        self.assertContains(resp, "EGCP1130")
        self.assertContains(resp, "Programming Foundations")
        self.assertNotContains(resp, "EGCP1130 // 1")
        self.assertEqual(resp.context["total_contact_hours"], Decimal("2"))
        self.assertEqual(resp.context["weekly_workload_hours_total"], Decimal("2"))

    def test_17_18_19_20_summary_groups_blocks_total_is_course(self):
        tt, line = self._tt(self.coord, sections="1,4")
        add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="N429",
        )
        add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="MON",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=4,
            location="N430",
        )
        add_timetable_custom_grid_block(
            self.coord,
            tt,
            day="TUE",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            custom_label="Office Hours",
        )
        add_timetable_custom_grid_block(
            self.coord,
            tt,
            day="WED",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            custom_label="Office Hours",
        )
        rows = build_weekly_workload_rows(tt)
        texts = [r["text"] for r in rows]
        self.assertTrue(any("EGCP1130" in t and "Programming" in t for t in texts))
        self.assertFalse(any("EGCP1130 // 1" in t for t in texts))
        self.assertFalse(any("EGCP1130 // 4" in t for t in texts))
        self.assertTrue(any(t.startswith("Office Hours") for t in texts))
        office = next(r for r in rows if r["label"] == "Office Hours")
        self.assertEqual(office["hours"], "4")
        self.assertEqual(calculate_course_lines_contact_total(tt), Decimal("4"))

    # --- Room/Location ---

    def test_21_grid_form_shows_room_location(self):
        tt, _ = self._tt(self.coord)
        resp = self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_grid", args=[tt.pk])
        )
        self.assertContains(resp, "Room/Location")
        self.assertContains(resp, "Required for course sections")

    def test_22_course_section_requires_location(self):
        tt, line = self._tt(self.coord)
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.coord,
                tt,
                line,
                day="SUN",
                start_minutes=GRID_START_MINUTES,
                end_minutes=GRID_START_MINUTES + 120,
                section_number=1,
                location="",
            )
        resp = self._client(self.coord).post(
            reverse("course_workspace:staff_timetable_grid", args=[tt.pk]),
            {
                "block_type": BLOCK_TYPE_COURSE_SECTION,
                "section_choice": f"{line.pk}:1",
                "day": "SUN",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 120),
                "custom_label": "",
                "location": "",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Room/Location is required")

    def test_23_custom_allows_blank_location(self):
        tt, _ = self._tt(self.coord)
        block = add_timetable_custom_grid_block(
            self.coord,
            tt,
            day="MON",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 60,
            custom_label="Advising Hours",
            location="",
        )
        self.assertEqual(block.label, "Advising Hours")
        self.assertEqual(block.location, "")

    def test_24_25_labels_include_location_rules(self):
        tt, line = self._tt(self.coord)
        self.assertEqual(
            make_grid_block_label(line, 1, location="N429"),
            "EGCP1130 // 1 // N429",
        )
        self.assertEqual(
            make_custom_grid_block_label("Office Hours", "CE111"),
            "Office Hours // CE111",
        )
        self.assertEqual(make_custom_grid_block_label("Office Hours", ""), "Office Hours")

    def test_26_submit_blocked_missing_location(self):
        tt, line = self._tt(self.coord)
        StaffTimetableGridBlock.objects.create(
            timetable=tt,
            block_type=BLOCK_TYPE_COURSE_SECTION,
            course_line=line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            label="EGCP1130 // 1",
            location="",
        )
        with self.assertRaises(ValidationError) as ctx:
            submit_staff_timetable(self.coord, tt, signature_file=staff_tt_signature_file())
        self.assertIn(GRID_LOCATION_REQUIRED_MESSAGE, str(ctx.exception))

    def test_27_legacy_blocks_without_location_render(self):
        tt, line = self._tt(self.coord)
        StaffTimetableGridBlock.objects.create(
            timetable=tt,
            block_type=BLOCK_TYPE_COURSE_SECTION,
            course_line=line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            label="EGCP1130 // 1",
            location="",
        )
        display = build_timetable_grid_display(tt)
        self.assertTrue(
            any(c.label == "EGCP1130 // 1" for r in display.rows for c in r.cells)
        )
        detail = self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "EGCP1130 // 1")

    # --- Grid merge ---

    def test_28_30_31_merged_rowspan_and_empty_cells(self):
        tt, line = self._tt(self.coord, sections="1,2")
        add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="N429",
        )
        add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES + 120,
            end_minutes=GRID_START_MINUTES + 240,
            section_number=2,
            location="N430",
        )
        display = build_timetable_grid_display(tt)
        sun_cells = [c for row in display.rows for c in row.cells if c.day == "SUN"]
        labeled = [c for c in sun_cells if c.label]
        self.assertEqual(len(labeled), 2)
        self.assertEqual(labeled[0].rowspan, 4)
        self.assertEqual(labeled[1].rowspan, 4)
        self.assertTrue(any(c.skip for c in sun_cells))
        self.assertTrue(any(c.block is None and not c.skip for c in sun_cells))
        self.assertNotEqual(labeled[0].block.pk, labeled[1].block.pk)

    def test_29_no_merge_across_days(self):
        tt, line = self._tt(self.coord, sections="1,2")
        add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="N429",
        )
        add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="MON",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=2,
            location="N430",
        )
        display = build_timetable_grid_display(tt)
        first_row = display.rows[0]
        self.assertTrue(first_row.cells[0].label)
        self.assertTrue(first_row.cells[1].label)
        self.assertEqual(first_row.cells[0].rowspan, 4)
        self.assertEqual(first_row.cells[1].rowspan, 4)

    def test_32_33_readonly_and_review_use_merged_display(self):
        tt, line = self._tt(self.coord)
        add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="N429",
        )
        detail = self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(detail, 'rowspan="4"')
        self.assertEqual(detail.content.decode().count("EGCP1130 // 1 // N429"), 1)

        ensure_grid_placement_complete(self.coord, tt)
        submit_staff_timetable(self.coord, tt, signature_file=staff_tt_signature_file())
        review = self._client(self.pc).get(
            reverse("course_workspace:staff_timetable_review_detail", args=[tt.pk])
        )
        self.assertEqual(review.status_code, 200)
        self.assertContains(review, 'rowspan="4"')

    # --- Placed blocks ---

    def test_34_35_36_placed_blocks_list(self):
        tt, line = self._tt(self.instr)
        add_timetable_grid_block(
            self.instr,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 180,
            section_number=1,
            location="N429",
        )
        resp = self._client(self.instr).get(
            reverse("course_workspace:staff_timetable_grid", args=[tt.pk])
        )
        self.assertContains(resp, "EGCP1130P // 1 // N429")
        self.assertContains(resp, "8:00 AM")
        self.assertContains(resp, "N429")
        placed = resp.context["grid_display"].placed_blocks
        self.assertEqual(len(placed), 1)
        self.assertIn("8:00 AM", placed[0].meta_line)
        self.assertIn("N429", placed[0].meta_line)
        self.assertNotIn("480", placed[0].meta_line)
        self.assertNotIn("start_minutes", placed[0].meta_line)

    # --- DOCX ---

    def test_37_38_docx_contains_instructor_label_with_location(self):
        tt, line = self._tt(self.instr)
        add_timetable_grid_block(
            self.instr,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 180,
            section_number=1,
            location="N429",
        )
        ensure_grid_placement_complete(self.instr, tt)
        submit_staff_timetable(self.instr, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_text(data)
        self.assertIn("EGCP1130P // 1 // N429", text)
        self.assertIn("N429", text)

    # --- Audit ---

    def test_40_41_42_audit_rules(self):
        tt, line = self._tt(self.coord)
        before = AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).count()
        with self.assertRaises(ValidationError):
            add_timetable_grid_block(
                self.coord,
                tt,
                line,
                day="SUN",
                start_minutes=GRID_START_MINUTES,
                end_minutes=GRID_START_MINUTES + 120,
                section_number=1,
                location="",
            )
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).count(),
            before,
        )
        add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="N429",
        )
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).count(),
            before + 1,
        )
        before_view = AuditLog.objects.count()
        self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_grid", args=[tt.pk])
        )
        self.assertEqual(AuditLog.objects.count(), before_view)
