"""COURSE-WORKSPACE-H2B-E: Official Staff Timetable DOCX generation."""

from __future__ import annotations

import io
import re
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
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
)
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_DOCX_GENERATED,
    DOCX_NOT_APPROVED_MESSAGE,
    DOCX_ONE_PAGE_WARNING,
    STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME,
    STATUS_APPROVED,
    STATUS_DRAFT,
    STATUS_RETURNED,
    STATUS_SUBMITTED,
)
from apps.course_workspace.timetable_docx import (
    assess_docx_generation_eligibility,
    build_staff_timetable_docx_context,
    collect_one_page_warnings,
    generate_and_store_staff_timetable_docx,
    get_staff_timetable_templates_dir,
    render_staff_timetable_docx_bytes,
    resolve_staff_timetable_template_path,
)
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    approve_staff_timetable,
    create_or_get_staff_timetable,
    return_staff_timetable,
    submit_staff_timetable,
    update_staff_timetable_meta,
)
from apps.workflows.models import AuditLog
from tests.staff_timetable_test_helpers import ensure_grid_placement_complete
from tests.staff_timetable_sig_utils import staff_tt_signature_file

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


def _docx_all_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    parts: list[str] = []
    for p in doc.paragraphs:
        parts.append(p.text)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def _seed_template(media_root: Path, *, source: Path | None = None) -> Path:
    tpl_dir = media_root / "course_workspace_templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    dest = tpl_dir / STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME
    if source is None:
        from django.conf import settings

        source = Path(settings.BASE_DIR) / STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME
    shutil.copy2(source, dest)
    return dest


class StaffTimetableH2BEDocxTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_dir = tempfile.mkdtemp(prefix="h2be_media_")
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
            code="EGCE3180",
            title="Data Structures",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=3,
            active=True,
        )
        cls.course2 = Course.objects.create(
            code="EGCE3200",
            title="Networks",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=1,
            active=True,
        )
        cls.course3 = Course.objects.create(
            code="EGCE3300",
            title="Very Long Course Title That Should Trigger One Page Warning Flag",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=0,
            active=True,
        )
        cls.course4 = Course.objects.create(
            code="EGCE3400",
            title="Embedded Systems",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=2,
            active=True,
        )

        cls.owner = User.objects.create_user(
            username="h2be_owner", email="h2be.owner@example.com", password="pass"
        )
        cls.pc = User.objects.create_user(
            username="h2be_pc", email="h2be.pc@example.com", password="pass"
        )
        cls.stranger = User.objects.create_user(
            username="h2be_stranger", email="h2be.stranger@example.com", password="pass"
        )

        StaffProfile.objects.create(
            user=cls.owner,
            name="H2BE Owner Staff",
            email="h2be.owner@example.com",
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            designation="Lecturer",
            office="A-101",
            role=cls.role_lecturer,
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="H2BE PC",
            email="h2be.pc@example.com",
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            role=cls.role_pc,
        )
        StaffProfile.objects.create(
            user=cls.stranger,
            name="H2BE Stranger",
            email="h2be.stranger@example.com",
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization="Mechanical Engineering",
            role=cls.role_lecturer,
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
        cls.offering2 = CourseOffering.objects.create(
            course=cls.course2,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            created_by=cls.pc,
        )
        cls.offering3 = CourseOffering.objects.create(
            course=cls.course3,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            created_by=cls.pc,
        )
        cls.offering4 = CourseOffering.objects.create(
            course=cls.course4,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            created_by=cls.pc,
        )
        for offering in (cls.offering, cls.offering2, cls.offering3, cls.offering4):
            CourseStaffAssignment.objects.create(
                offering=offering,
                staff_profile=cls.owner.staff_profile,
                role=CourseStaffAssignment.Role.COORDINATOR,
                assigned_by=cls.pc,
            )

    def setUp(self):
        self.settings_override = override_settings(MEDIA_ROOT=self._media_dir)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

    def _client(self, user) -> Client:
        client = Client()
        self.assertTrue(client.login(username=user.username, password="pass"))
        return client

    def _create_approved_tt(self, *, sections_by_offering=None):
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        tt = result.timetable
        mapping = sections_by_offering or {self.offering: "1"}
        for offering, sections in mapping.items():
            add_or_update_timetable_course_line(self.owner, tt, offering, sections)
        update_staff_timetable_meta(
            self.owner,
            tt,
            project_hours=Decimal("2"),
            committee_hours=Decimal("1"),
            sunday_time_in_out="08:00-16:00",
            monday_time_in_out="08:00-16:00",
            tuesday_time_in_out="08:00-16:00",
            wednesday_time_in_out="08:00-16:00",
            thursday_time_in_out="08:00-16:00",
        )
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        tt.refresh_from_db()
        return tt

    # --- Template / path ---

    def test_01_template_path_is_media_based(self):
        path = resolve_staff_timetable_template_path()
        self.assertTrue(str(path).startswith(str(Path(self._media_dir))))
        self.assertIn("course_workspace_templates", str(path))
        self.assertNotRegex(str(path).replace("\\", "/"), r"^/Users/")
        # Must not be a hardcoded Windows user path literal in the resolver module.
        from apps.course_workspace import timetable_docx as mod

        source = Path(mod.__file__).read_text(encoding="utf-8")
        self.assertNotIn(r"C:\Users\example", source)
        self.assertIn("MEDIA_ROOT", source)

    def test_02_missing_template_clear_error(self):
        empty = tempfile.mkdtemp(prefix="h2be_empty_")
        self.addCleanup(lambda: shutil.rmtree(empty, ignore_errors=True))
        with override_settings(MEDIA_ROOT=empty):
            with self.assertRaises(FileNotFoundError):
                resolve_staff_timetable_template_path()
            tt = self._create_approved_tt()
            result = generate_and_store_staff_timetable_docx(self.owner, tt)
            self.assertFalse(result.ok)
            self.assertIn("template", result.error.lower())

    # --- Eligibility ---

    def test_03_draft_cannot_generate(self):
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        tt = result.timetable
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        self.assertEqual(tt.status, STATUS_DRAFT)
        elig = assess_docx_generation_eligibility(self.owner, tt)
        self.assertFalse(elig.ok)
        self.assertEqual(elig.error, DOCX_NOT_APPROVED_MESSAGE)
        client = self._client(self.owner)
        resp = client.post(
            reverse("course_workspace:staff_timetable_generate_docx", args=[tt.pk])
        )
        self.assertEqual(resp.status_code, 302)
        tt.refresh_from_db()
        self.assertFalse(bool(tt.generated_docx))

    def test_04_submitted_cannot_generate(self):
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        tt = result.timetable
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        self.assertEqual(tt.status, STATUS_SUBMITTED)
        elig = assess_docx_generation_eligibility(self.owner, tt)
        self.assertFalse(elig.ok)
        self.assertEqual(elig.error, DOCX_NOT_APPROVED_MESSAGE)

    def test_05_returned_cannot_generate(self):
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        tt = result.timetable
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1")
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        return_staff_timetable(self.pc, tt, remarks="Fix sections")
        tt.refresh_from_db()
        self.assertEqual(tt.status, STATUS_RETURNED)
        elig = assess_docx_generation_eligibility(self.owner, tt)
        self.assertFalse(elig.ok)
        self.assertEqual(elig.error, DOCX_NOT_APPROVED_MESSAGE)

    def test_06_approved_can_generate(self):
        tt = self._create_approved_tt()
        self.assertEqual(tt.status, STATUS_APPROVED)
        elig = assess_docx_generation_eligibility(self.owner, tt)
        self.assertTrue(elig.ok)
        result = generate_and_store_staff_timetable_docx(self.owner, tt)
        self.assertTrue(result.ok)
        tt.refresh_from_db()
        self.assertTrue(bool(tt.generated_docx))

    def test_07_no_view_permission_cannot_generate_or_download(self):
        tt = self._create_approved_tt()
        generate_and_store_staff_timetable_docx(self.owner, tt)
        client = self._client(self.stranger)
        gen = client.post(
            reverse("course_workspace:staff_timetable_generate_docx", args=[tt.pk])
        )
        self.assertEqual(gen.status_code, 403)
        dl = client.get(
            reverse("course_workspace:staff_timetable_download_docx", args=[tt.pk])
        )
        self.assertEqual(dl.status_code, 403)

    def test_08_all_sections_must_be_placed(self):
        result = create_or_get_staff_timetable(self.owner, term=self.term)
        tt = result.timetable
        add_or_update_timetable_course_line(self.owner, tt, self.offering, "1,3")
        # Place only one section via helper then remove completeness by not placing all:
        # create approved path normally requires complete grid; force APPROVED without full grid.
        ensure_grid_placement_complete(self.owner, tt)
        submit_staff_timetable(self.owner, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        # Delete one block to break completeness after approval
        block = tt.grid_blocks.first()
        block.delete()
        tt.refresh_from_db()
        elig = assess_docx_generation_eligibility(self.owner, tt)
        self.assertFalse(elig.ok)
        self.assertIn("place", elig.error.lower())

    # --- Output ---

    def test_09_generated_file_in_media_output_path(self):
        tt = self._create_approved_tt()
        result = generate_and_store_staff_timetable_docx(self.owner, tt)
        self.assertTrue(result.ok)
        tt.refresh_from_db()
        self.assertTrue(tt.generated_docx.name.startswith("course_workspace_timetables/"))
        full = Path(tt.generated_docx.path)
        self.assertTrue(str(full).startswith(str(Path(self._media_dir))))
        self.assertTrue(full.is_file())

    def test_10_download_generated_file(self):
        tt = self._create_approved_tt()
        generate_and_store_staff_timetable_docx(self.owner, tt)
        client = self._client(self.owner)
        resp = client.get(
            reverse("course_workspace:staff_timetable_download_docx", args=[tt.pk])
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(
            "wordprocessingml.document",
            resp.get("Content-Type", ""),
        )

    def test_11_staff_name_replaced(self):
        tt = self._create_approved_tt()
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        self.assertIn("H2BE Owner Staff", text)
        self.assertNotIn("{{ staff_name }}", text)

    def test_12_email_placeholder_both_forms(self):
        tt = self._create_approved_tt()
        ctx = build_staff_timetable_docx_context(tt)
        self.assertEqual(ctx["email"], "h2be.owner@example.com")
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        self.assertIn("h2be.owner@example.com", text)
        self.assertNotIn("{{email}}", text)
        self.assertNotIn("{{ email }}", text)

    def test_13_project_committee_total_hours(self):
        tt = self._create_approved_tt()
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        # Legacy project/committee rows are not emitted unless custom blocks exist.
        self.assertNotIn("PROJECT SUPERVISION", text.upper())
        self.assertNotIn("COMMITTEE", text.upper())
        self.assertIn("TOTAL WEEKLY WORKLOAD HOURS", text.upper())
        # Course contact for one section (theory 2) appears as course row hours.
        self.assertIn("2", text)
        self.assertNotIn("{{ project_hours }}", text)
        self.assertNotIn("{{ committee_hours }}", text)
        self.assertNotIn("{{ total_contact_hours }}", text)

    def test_14_day_time_in_out_replaced(self):
        tt = self._create_approved_tt()
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        self.assertIn("08:00-16:00", text)
        self.assertNotIn("{{ sunday_time_in_out }}", text)
        self.assertNotIn("{{ monday_time_in_out }}", text)

    def test_15_first_two_course_rows(self):
        tt = self._create_approved_tt(
            sections_by_offering={self.offering: "1", self.offering2: "1"}
        )
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        self.assertIn("EGCE3180 Data Structures", text)
        self.assertIn("EGCE3200 Networks", text)
        self.assertNotIn("COURSE CODE COURSE NAME 1", text)
        self.assertNotIn("COURSE CODE COURSE NAME 2", text)

    def test_16_more_than_two_courses_cloned(self):
        tt = self._create_approved_tt(
            sections_by_offering={
                self.offering: "1",
                self.offering2: "1",
                self.offering3: "1",
            }
        )
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        self.assertIn("EGCE3180", text)
        self.assertIn("EGCE3200", text)
        self.assertIn("EGCE3300", text)
        # Legacy fixed rows removed; weekly total remains
        self.assertNotIn("PROJECT SUPERVISION", text.upper())
        self.assertNotIn("COMMITTEE", text.upper())
        self.assertIn("TOTAL WEEKLY WORKLOAD HOURS", text.upper())

    def test_17_extra_courses_not_dropped(self):
        tt = self._create_approved_tt(
            sections_by_offering={
                self.offering: "1",
                self.offering2: "1",
                self.offering3: "1",
                self.offering4: "1",
            }
        )
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        for code in ("EGCE3180", "EGCE3200", "EGCE3300", "EGCE3400"):
            self.assertIn(code, text)

    def test_18_empty_grid_placeholders_blanked(self):
        tt = self._create_approved_tt()
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        self.assertNotRegex(text, r"\{\{\s*sunday_\d{4}_\d{4}\s*\}\}")
        self.assertNotIn("{{ thursday_1730_1800 }}", text)

    def test_19_grid_block_labels_present(self):
        tt = self._create_approved_tt()
        block = tt.grid_blocks.first()
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_all_text(data)
        self.assertIn(block.label, text)

    def test_20_practical_hours_excluded(self):
        # theory=2, practical=3, one section → course_hours=2 (not 5)
        tt = self._create_approved_tt(sections_by_offering={self.offering: "1"})
        line = tt.course_lines.get()
        self.assertEqual(line.course_hours, Decimal("2"))
        self.assertEqual(self.course.hours_practical, 3)
        ctx = build_staff_timetable_docx_context(tt)
        self.assertEqual(ctx.get("course_1_hours", ""), "")
        # Weekly total = course contact only (no legacy project/committee)
        self.assertEqual(ctx["weekly_workload_hours"], "2")
        self.assertEqual(ctx["course_contact_hours"], "2")
        self.assertEqual(ctx["total_contact_hours"], "2")

    # --- Warnings ---

    def test_21_more_than_two_courses_warning(self):
        tt = self._create_approved_tt(
            sections_by_offering={
                self.offering: "1",
                self.offering2: "1",
                self.offering3: "1",
            }
        )
        warnings = collect_one_page_warnings(tt)
        self.assertTrue(warnings)
        self.assertEqual(warnings[0], DOCX_ONE_PAGE_WARNING)
        result = generate_and_store_staff_timetable_docx(self.owner, tt)
        self.assertTrue(result.ok)
        self.assertTrue(result.warnings)

    def test_22_long_course_title_warning(self):
        tt = self._create_approved_tt(sections_by_offering={self.offering3: "1"})
        warnings = collect_one_page_warnings(tt)
        self.assertTrue(warnings)
        self.assertEqual(warnings[0], DOCX_ONE_PAGE_WARNING)

    # --- Audit ---

    def test_23_generate_creates_audit(self):
        tt = self._create_approved_tt()
        AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).delete()
        generate_and_store_staff_timetable_docx(self.owner, tt)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED,
                entity_type="StaffSemesterTimetable",
                entity_id=str(tt.pk),
            ).exists()
        )

    def test_24_download_does_not_audit(self):
        tt = self._create_approved_tt()
        generate_and_store_staff_timetable_docx(self.owner, tt)
        before = AuditLog.objects.count()
        client = self._client(self.owner)
        client.get(
            reverse("course_workspace:staff_timetable_download_docx", args=[tt.pk])
        )
        client.get(reverse("course_workspace:staff_timetable_detail", args=[tt.pk]))
        self.assertEqual(AuditLog.objects.count(), before)

    def test_templates_dir_helper(self):
        d = get_staff_timetable_templates_dir()
        self.assertEqual(d, Path(self._media_dir) / "course_workspace_templates")
