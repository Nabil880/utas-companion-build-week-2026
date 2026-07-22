"""COURSE-WORKSPACE-H2B-D-B: Timetable UX corrections and custom grid blocks."""

from __future__ import annotations

import io
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from docx import Document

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
    BLOCK_TYPE_COURSE_SECTION,
    BLOCK_TYPE_CUSTOM,
    GRID_START_MINUTES,
    STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME,
    TIME_IN_OUT_OPTIONS,
)
from apps.course_workspace.timetable_docx import (
    generate_and_store_staff_timetable_docx,
    render_staff_timetable_docx_bytes,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    add_timetable_custom_grid_block,
    add_timetable_grid_block,
    approve_staff_timetable,
    create_or_get_staff_timetable,
    is_grid_placement_complete,
    remove_timetable_grid_block,
    submit_staff_timetable,
)
from apps.workflows.models import AuditLog
from tests.staff_timetable_test_helpers import ensure_grid_placement_complete
from tests.staff_timetable_sig_utils import (
    DRAWN_SIGNATURE_DATA_URL,
    staff_tt_signature_file,
)

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


def _docx_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def _seed_template(media_root: Path) -> None:
    from django.conf import settings

    tpl_dir = media_root / "course_workspace_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    src = Path(settings.BASE_DIR) / STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME
    shutil.copy2(src, tpl_dir / STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME)


class StaffTimetableH2BDBCustomBlocksTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="h2bdb_media_")
        _seed_template(Path(cls._media_dir))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._media_dir, ignore_errors=True)
        super().tearDownClass()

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
            code="H2BDB100",
            title="UX Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=3,
            active=True,
        )
        cls.owner = User.objects.create_user(
            username="h2bdb_owner", email="h2bdb.owner@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="h2bdb_pc", email="h2bdb.pc@example.com", password="pass"
        )
        cls.stranger = User.objects.create_user(
            username="h2bdb_stranger",
            email="h2bdb.stranger@example.com",
            password="pass",
        )
        cls.owner_sp = StaffProfile.objects.create(
            user=cls.owner,
            name="H2BDB Owner",
            email=cls.owner.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="H2BDB PC",
            email=cls.pc.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.stranger,
            name="H2BDB Stranger",
            email=cls.stranger.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization="Mechanical Engineering",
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

    def setUp(self):
        override = override_settings(MEDIA_ROOT=self._media_dir)
        override.enable()
        self.addCleanup(override.disable)

    def _client(self, user):
        client = Client()
        client.force_login(user)
        return client

    def _create_tt(self):
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        return result.timetable

    def _meta_post(self, **overrides):
        data = {
            "action": "save",
            "project_hours": "0",
            "committee_hours": "0",
            "sunday_time_in_out": "",
            "monday_time_in_out": "",
            "tuesday_time_in_out": "",
            "wednesday_time_in_out": "",
            "thursday_time_in_out": "",
        }
        data.update(overrides)
        return data

    # --- Time in/out ---

    def test_01_edit_uses_time_dropdowns(self):
        tt = self._create_tt()
        client = self._client(self.owner)
        resp = client.get(reverse("course_workspace:staff_timetable_edit", args=[tt.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'name="sunday_time_in_out"')
        self.assertContains(resp, "<select", html=False)
        for option in TIME_IN_OUT_OPTIONS:
            self.assertContains(resp, option)
        self.assertNotContains(resp, 'placeholder="e.g. 8:00 AM')

    def test_02_03_04_time_dropdown_persists_detail_and_docx(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1,3")
        window = TIME_IN_OUT_OPTIONS[1]  # 9:00 AM – 4:00 PM
        client = self._client(self.owner)
        resp = client.post(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk]),
            self._meta_post(
                project_hours="2",
                committee_hours="2",
                sunday_time_in_out=window,
                monday_time_in_out=window,
                tuesday_time_in_out=window,
                wednesday_time_in_out=window,
                thursday_time_in_out=window,
                **{f"sections_{self.offering.pk}": "1,3"},
            ),
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        tt.refresh_from_db()
        self.assertEqual(tt.sunday_time_in_out, window)
        self.assertEqual(tt.monday_time_in_out, window)

        detail = client.get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(detail, window)

        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_text(data)
        self.assertIn(window, text)

    # --- Workload total ---

    def test_05_06_07_08_weekly_workload_summary_and_course_total(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1,3")
        # theory 2 × 2 sections = 4 (project/committee no longer staff-editable)
        client = self._client(self.owner)
        client.post(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk]),
            self._meta_post(**{f"sections_{self.offering.pk}": "1,3"}),
        )
        tt.refresh_from_db()
        line = tt.course_lines.get()
        self.assertEqual(line.course_hours, Decimal("4"))

        detail = client.get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(detail, "Weekly workload summary")
        self.assertContains(detail, "Total contact hours")
        self.assertEqual(detail.context["total_contact_hours"], Decimal("4"))

        edit = client.get(reverse("course_workspace:staff_timetable_edit", args=[tt.pk]))
        self.assertEqual(edit.context["total_contact_hours"], Decimal("4"))
        self.assertContains(edit, "Weekly workload summary")
        self.assertNotContains(edit, "Project supervision hours")
        self.assertNotContains(edit, "Committee hours")
        self.assertNotIn("project_hours", edit.context["form"].fields)
        self.assertNotIn("committee_hours", edit.context["form"].fields)

    # --- Navigation ---

    def test_09_detail_shows_edit_for_draft(self):
        tt = self._create_tt()
        client = self._client(self.owner)
        resp = client.get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(resp, "Edit timetable")
        self.assertContains(resp, "Open timetable grid")

    def test_10_detail_hides_edit_for_approved(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        client = self._client(self.owner)
        resp = client.get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertNotContains(resp, ">Edit timetable<")
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.APPROVED)

    # --- Grid UI ---

    def test_11_duration_helper_not_shown(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        client = self._client(self.owner)
        resp = client.get(reverse("course_workspace:staff_timetable_grid", args=[tt.pk]))
        self.assertNotContains(resp, "Duration must match theory hours only")
        self.assertNotContains(resp, "Practical/lab hours are not included.")

    def test_12_block_type_field_appears(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        client = self._client(self.owner)
        resp = client.get(reverse("course_workspace:staff_timetable_grid", args=[tt.pk]))
        self.assertContains(resp, "Block type")
        self.assertContains(resp, "Course section")
        self.assertContains(resp, "Custom activity")
        self.assertContains(resp, "Activity title")

    def test_13_14_course_section_still_works_and_rejects_bad_duration(self):
        tt = self._create_tt()
        line = add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        client = self._client(self.owner)
        # Valid: 120 minutes for theory=2
        ok = client.post(
            reverse("course_workspace:staff_timetable_grid", args=[tt.pk]),
            {
                "block_type": BLOCK_TYPE_COURSE_SECTION,
                "section_choice": f"{line.pk}:1",
                "day": "SUN",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 120),
                "custom_label": "",
                "location": "N429",
            },
            follow=True,
        )
        self.assertContains(ok, "Grid block added")
        self.assertTrue(tt.grid_blocks.filter(label="H2BDB100 // 1 // N429").exists())

        # Invalid duration
        remove_timetable_grid_block(self.owner, tt.grid_blocks.get())
        bad = client.post(
            reverse("course_workspace:staff_timetable_grid", args=[tt.pk]),
            {
                "block_type": BLOCK_TYPE_COURSE_SECTION,
                "section_choice": f"{line.pk}:1",
                "day": "SUN",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 30),
                "custom_label": "",
                "location": "N429",
            },
            follow=True,
        )
        self.assertContains(bad, "duration must be 120 minutes", status_code=200)

    def test_15_16_17_18_19_custom_activity_rules(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        client = self._client(self.owner)
        grid_url = reverse("course_workspace:staff_timetable_grid", args=[tt.pk])

        # Missing title
        missing = client.post(
            grid_url,
            {
                "block_type": BLOCK_TYPE_CUSTOM,
                "section_choice": "",
                "custom_label": "",
                "day": "MON",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 60),
                "location": "T1",
            },
            follow=True,
        )
        self.assertContains(missing, "Enter an activity title")

        # Arbitrary valid duration (90 min)
        ok = client.post(
            grid_url,
            {
                "block_type": BLOCK_TYPE_CUSTOM,
                "section_choice": "",
                "custom_label": "Committee Meeting",
                "day": "MON",
                "start_minutes": str(GRID_START_MINUTES),
                "end_minutes": str(GRID_START_MINUTES + 90),
                "location": "T1",
            },
            follow=True,
        )
        self.assertContains(ok, "Grid block added")
        self.assertContains(ok, "Committee Meeting")
        block = tt.grid_blocks.get(block_type=BLOCK_TYPE_CUSTOM)
        self.assertEqual(block.label, "Committee Meeting // T1")
        self.assertIsNone(block.course_line_id)
        self.assertIsNone(block.section_number)

        # Overlap
        overlap = client.post(
            grid_url,
            {
                "block_type": BLOCK_TYPE_CUSTOM,
                "section_choice": "",
                "custom_label": "Office Hour",
                "day": "MON",
                "start_minutes": str(GRID_START_MINUTES + 30),
                "end_minutes": str(GRID_START_MINUTES + 120),
                "location": "T1",
            },
            follow=True,
        )
        self.assertContains(overlap, "overlaps")

    def test_20_custom_in_readonly_detail(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        add_timetable_custom_grid_block(
            self.owner,
            tt,
            day="TUE",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 60,
            custom_label="Advising Hour",
        )
        client = self._client(self.owner)
        detail = client.get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(detail, "Advising Hour")

    def test_21_custom_in_docx(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        add_timetable_custom_grid_block(
            self.owner,
            tt,
            day="WED",
            start_minutes=GRID_START_MINUTES + 240,
            end_minutes=GRID_START_MINUTES + 300,
            custom_label="Section Meeting",
        )
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        data = render_staff_timetable_docx_bytes(tt)
        self.assertIn("Section Meeting", _docx_text(data))

    # --- Submit gating ---

    def test_22_23_24_custom_does_not_satisfy_section_coverage(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        add_timetable_custom_grid_block(
            self.owner,
            tt,
            day="THU",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 60,
            custom_label="Office Hour",
        )
        self.assertFalse(is_grid_placement_complete(tt))
        client = self._client(self.owner)
        blocked = client.post(
            reverse("course_workspace:staff_timetable_submit", args=[tt.pk]),
            {"signature_data": DRAWN_SIGNATURE_DATA_URL},
            follow=True,
        )
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.DRAFT)
        self.assertContains(blocked, "place all handled sections")

        ensure_grid_placement_complete(self.owner, tt)
        self.assertTrue(is_grid_placement_complete(tt))
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        self.assertEqual(tt.status, StaffSemesterTimetable.Status.SUBMITTED)
        self.assertTrue(
            tt.grid_blocks.filter(block_type=BLOCK_TYPE_CUSTOM).exists()
        )

    # --- Audit ---

    def test_25_26_27_custom_block_audit_no_page_view(self):
        tt = self._create_tt()
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).delete()
        block = add_timetable_custom_grid_block(
            self.owner,
            tt,
            day="SUN",
            start_minutes=GRID_START_MINUTES + 300,
            end_minutes=GRID_START_MINUTES + 360,
            custom_label="Committee Meeting",
        )
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).exists()
        )
        AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).delete()
        remove_timetable_grid_block(self.owner, block)
        self.assertTrue(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_UPDATED).exists()
        )
        before = AuditLog.objects.count()
        client = self._client(self.owner)
        client.get(reverse("course_workspace:staff_timetable_detail", args=[tt.pk]))
        client.get(reverse("course_workspace:staff_timetable_grid", args=[tt.pk]))
        self.assertEqual(AuditLog.objects.count(), before)
