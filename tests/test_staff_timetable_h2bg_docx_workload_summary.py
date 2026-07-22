"""COURSE-WORKSPACE-H2B-G: DOCX weekly workload summary from canonical helper."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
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
)
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_DOCX_GENERATED,
    DOCX_TOTAL_WEEKLY_LABEL,
    DOCX_WORKLOAD_OVERFLOW_WARNING,
    GRID_START_MINUTES,
    WORKLOAD_OVERFLOW_ROW_THRESHOLD,
)
from apps.course_workspace.timetable_docx import (
    collect_one_page_warnings,
    generate_and_store_staff_timetable_docx,
    render_staff_timetable_docx_bytes,
    workload_summary_font_pt,
)
from apps.course_workspace.timetable_helpers import build_weekly_workload_summary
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


class StaffTimetableH2BGDocxWorkloadSummaryTests(TestCase):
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
                "term_label": "2026 Spring H2BG",
                "semester_number": 9070,
                "sort_order": 9070,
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
            title="COMPUTER PROGRAMMING FOR ENGINEERING",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=3,
            active=True,
        )
        cls.course2 = Course.objects.create(
            code="EGCP2200",
            title="DIGITAL SYSTEMS",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=2,
            active=True,
        )
        cls.course3 = Course.objects.create(
            code="EGCP3300",
            title="EMBEDDED SYSTEMS",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            hours_theory=2,
            hours_practical=2,
            active=True,
        )

        cls.pc = User.objects.create_user(
            username="h2bg_pc", email="h2bg.pc@example.com", password="pass"
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="H2BG PC",
            email=cls.pc.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        cls.coord = cls._make_staff("h2bg_coord", "Coordinator Staff")
        cls.lect = cls._make_staff("h2bg_lect", "Lecturer Staff")
        cls.instr = cls._make_staff("h2bg_instr", "Instructor Staff")

        cls.offering = cls._make_offering(cls.course)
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
        cls.offering2 = cls._make_offering(cls.course2)
        CourseStaffAssignment.objects.create(
            offering=cls.offering2,
            staff_profile=cls.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            assigned_by=cls.pc,
            is_active=True,
        )
        cls.offering3 = cls._make_offering(cls.course3)
        CourseStaffAssignment.objects.create(
            offering=cls.offering3,
            staff_profile=cls.coord.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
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

    @classmethod
    def _make_offering(cls, course):
        return CourseOffering.objects.create(
            course=course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            status=CourseOffering.Status.ACTIVE,
            created_by=cls.pc,
        )

    def _client(self, user):
        c = Client()
        c.force_login(user)
        return c

    def _tt(self, user, sections="1,4", offering=None):
        result = create_or_get_staff_timetable(user, term=self.term)
        tt = result.timetable
        line = add_or_update_timetable_course_line(
            user, tt, offering or self.offering, sections
        )
        return tt, line

    def _add_yusuf_style_blocks(self, user, tt, line):
        # Two course sections + customs matching the product example
        add_timetable_grid_block(
            user,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="N429",
        )
        add_timetable_grid_block(
            user,
            tt,
            line,
            day="MON",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=4,
            location="N430",
        )
        add_timetable_custom_grid_block(
            user,
            tt,
            day="TUE",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            custom_label="Office Hours",
        )
        add_timetable_custom_grid_block(
            user,
            tt,
            day="WED",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            custom_label="Office Hours",
        )
        add_timetable_custom_grid_block(
            user,
            tt,
            day="THU",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            custom_label="HR Committee Meeting",
        )
        add_timetable_custom_grid_block(
            user,
            tt,
            day="SUN",
            start_minutes=GRID_START_MINUTES + 240,
            end_minutes=GRID_START_MINUTES + 360,
            custom_label="Advising Hours",
        )
        add_timetable_custom_grid_block(
            user,
            tt,
            day="MON",
            start_minutes=GRID_START_MINUTES + 240,
            end_minutes=GRID_START_MINUTES + 360,
            custom_label="Section Meeting",
        )

    # --- Canonical summary ---

    def test_01_02_course_sections_group_by_course_with_title(self):
        tt, line = self._tt(self.coord, sections="1,4")
        self._add_yusuf_style_blocks(self.coord, tt, line)
        summary = build_weekly_workload_summary(tt)
        course_rows = [r for r in summary.rows if r.row_type == "COURSE"]
        self.assertEqual(len(course_rows), 1)
        self.assertEqual(
            course_rows[0].label,
            "EGCP1130 COMPUTER PROGRAMMING FOR ENGINEERING",
        )
        self.assertEqual(course_rows[0].hours, Decimal("4"))

    def test_03_instructor_p_suffix_in_summary(self):
        tt, line = self._tt(self.instr, sections="1")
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
        summary = build_weekly_workload_summary(tt)
        self.assertEqual(
            summary.rows[0].label,
            "EGCP1130P COMPUTER PROGRAMMING FOR ENGINEERING",
        )

    def test_04_05_06_role_aware_hours(self):
        tt_c, _ = self._tt(self.coord, sections="1,4")
        self.assertEqual(
            build_weekly_workload_summary(tt_c).rows[0].hours, Decimal("4")
        )
        tt_l, _ = self._tt(self.lect, sections="1,4")
        self.assertEqual(
            build_weekly_workload_summary(tt_l).rows[0].hours, Decimal("4")
        )
        tt_i, _ = self._tt(self.instr, sections="1,4")
        self.assertEqual(
            build_weekly_workload_summary(tt_i).rows[0].hours, Decimal("6")
        )

    def test_07_08_custom_grouping_and_duration(self):
        tt, line = self._tt(self.coord, sections="1")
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
        add_timetable_custom_grid_block(
            self.coord,
            tt,
            day="TUE",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            custom_label="Office Hours",
            location="CE111",
        )
        add_timetable_custom_grid_block(
            self.coord,
            tt,
            day="WED",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            custom_label="Office Hours",
        )
        summary = build_weekly_workload_summary(tt)
        office = next(r for r in summary.rows if r.label == "Office Hours")
        self.assertEqual(office.hours, Decimal("4"))

    def test_09_10_11_totals_and_sort(self):
        tt, line = self._tt(self.coord, sections="1,4")
        self._add_yusuf_style_blocks(self.coord, tt, line)
        summary = build_weekly_workload_summary(tt)
        self.assertEqual(summary.course_contact_hours_total, Decimal("4"))
        # course 4 + Office 4 + HR 2 + Advising 2 + Section 2 = 14
        self.assertEqual(summary.weekly_workload_hours_total, Decimal("14"))
        types = [r.row_type for r in summary.rows]
        first_custom = next(i for i, t in enumerate(types) if t == "CUSTOM")
        self.assertTrue(all(t == "COURSE" for t in types[:first_custom]))

    # --- Web ---

    def test_12_15_16_web_grouped_summary(self):
        tt, line = self._tt(self.coord, sections="1,4")
        self._add_yusuf_style_blocks(self.coord, tt, line)
        detail = self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_detail", args=[tt.pk])
        )
        self.assertContains(detail, "EGCP1130 COMPUTER PROGRAMMING FOR ENGINEERING")
        summary_labels = [r["label"] for r in detail.context["weekly_workload_rows"]]
        self.assertTrue(
            any("EGCP1130 COMPUTER PROGRAMMING FOR ENGINEERING" == L for L in summary_labels)
        )
        self.assertFalse(any("//" in L for L in summary_labels if L.startswith("EGCP")))
        self.assertIn("Office Hours", summary_labels)
        self.assertContains(detail, "Total contact hours")
        self.assertContains(detail, "Total weekly workload hours")
        self.assertEqual(detail.context["total_contact_hours"], Decimal("4"))
        self.assertEqual(detail.context["weekly_workload_hours_total"], Decimal("14"))

        edit = self._client(self.coord).get(
            reverse("course_workspace:staff_timetable_edit", args=[tt.pk])
        )
        self.assertContains(edit, "EGCP1130 COMPUTER PROGRAMMING FOR ENGINEERING")
        self.assertContains(edit, "Total weekly workload hours")
        edit_labels = [r["label"] for r in edit.context["weekly_workload_rows"]]
        self.assertFalse(any("//" in L for L in edit_labels if L.startswith("EGCP")))

    # --- DOCX ---

    def test_17_28_docx_workload_rows(self):
        tt, line = self._tt(self.coord, sections="1,4")
        self._add_yusuf_style_blocks(self.coord, tt, line)
        ensure_grid_placement_complete(self.coord, tt)
        submit_staff_timetable(self.coord, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        data = render_staff_timetable_docx_bytes(tt)
        text = _docx_text(data)
        self.assertNotIn("PROJECT SUPERVISION", text.upper())
        doc = Document(BytesIO(data))
        right_labels = []
        for row in doc.tables[0].rows:
            cells = []
            seen = []
            for cell in row.cells:
                tc = cell._tc
                if any(tc is prior for prior in seen):
                    continue
                seen.append(tc)
                cells.append((cell.text or "").strip())
            if len(cells) >= 2:
                right_labels.append(cells[-2].upper())
        self.assertNotIn("PROJECT SUPERVISION", right_labels)
        self.assertNotIn("COMMITTEE", right_labels)
        self.assertIn("EGCP1130 COMPUTER PROGRAMMING FOR ENGINEERING", text)
        self.assertIn("Office Hours", text)
        self.assertIn("HR Committee Meeting", text)
        self.assertIn("Advising Hours", text)
        self.assertIn("Section Meeting", text)
        self.assertIn(DOCX_TOTAL_WEEKLY_LABEL, text)
        self.assertIn("14", text)
        self.assertIn("4", text)
        self.assertIn("2", text)
        # staff_name must appear once (cloned workload rows used to repeat it).
        staff_name = (tt.staff_profile.name or "").strip()
        summary = Document(BytesIO(data)).tables[0]
        name_hits = 0
        seen_tc = []
        for row in summary.rows:
            for cell in row.cells:
                tc = cell._tc
                if any(tc is prior for prior in seen_tc):
                    continue
                seen_tc.append(tc)
                if (cell.text or "").strip() == staff_name:
                    name_hits += 1
        self.assertEqual(
            name_hits,
            1,
            f"Expected one '{staff_name}' cell, found {name_hits}",
        )
        # Also assert document.xml has the name only once (catches cloned left cells).
        import zipfile

        with zipfile.ZipFile(BytesIO(data)) as zf:
            xml = zf.read("word/document.xml").decode("utf-8")
        self.assertEqual(xml.count(staff_name), 1)
        # Staff name typography: bold + prominent size (template identity weight).
        from apps.course_workspace.timetable_constants import (
            STAFF_TIMETABLE_DOCX_STAFF_NAME_FONT_PT,
        )

        seen_tc = []
        found_fmt = False
        for row in summary.rows:
            for cell in row.cells:
                tc = cell._tc
                if any(tc is prior for prior in seen_tc):
                    continue
                seen_tc.append(tc)
                if (cell.text or "").strip() != staff_name:
                    continue
                run = cell.paragraphs[0].runs[0]
                self.assertTrue(run.bold)
                self.assertIsNotNone(run.font.size)
                self.assertEqual(
                    float(run.font.size.pt),
                    float(STAFF_TIMETABLE_DOCX_STAFF_NAME_FONT_PT),
                )
                found_fmt = True
                break
            if found_fmt:
                break
        self.assertTrue(found_fmt)

    def test_25_26_27_more_than_two_courses_and_four_rows(self):
        result = create_or_get_staff_timetable(self.coord, term=self.term)
        tt = result.timetable
        for offering, sections in (
            (self.offering, "1"),
            (self.offering2, "1"),
            (self.offering3, "1"),
        ):
            line = add_or_update_timetable_course_line(
                self.coord, tt, offering, sections
            )
            add_timetable_grid_block(
                self.coord,
                tt,
                line,
                day="SUN" if offering == self.offering else (
                    "MON" if offering == self.offering2 else "TUE"
                ),
                start_minutes=GRID_START_MINUTES,
                end_minutes=GRID_START_MINUTES + 120,
                section_number=1,
                location="T1",
            )
        for i, label in enumerate(
            ("Office Hours", "Advising Hours", "Section Meeting")
        ):
            add_timetable_custom_grid_block(
                self.coord,
                tt,
                day="WED",
                start_minutes=GRID_START_MINUTES + i * 60,
                end_minutes=GRID_START_MINUTES + (i + 1) * 60,
                custom_label=label,
            )
        ensure_grid_placement_complete(self.coord, tt)
        submit_staff_timetable(self.coord, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        text = _docx_text(render_staff_timetable_docx_bytes(tt))
        for code in ("EGCP1130", "EGCP2200", "EGCP3300"):
            self.assertIn(code, text)
        for label in ("Office Hours", "Advising Hours", "Section Meeting"):
            self.assertIn(label, text)
        self.assertIn(DOCX_TOTAL_WEEKLY_LABEL, text)

    def test_28_compact_font_helper(self):
        self.assertIsNone(workload_summary_font_pt(5))
        self.assertEqual(workload_summary_font_pt(6), 8.0)
        self.assertEqual(workload_summary_font_pt(9), 7.0)
        self.assertEqual(workload_summary_font_pt(11), 6.5)

    def test_29_30_31_grid_labels_p_and_location(self):
        tt, line = self._tt(self.instr, sections="1")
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
        text = _docx_text(render_staff_timetable_docx_bytes(tt))
        self.assertIn("EGCP1130P // 1 // N429", text)

    def test_32_33_overflow_warning(self):
        result = create_or_get_staff_timetable(self.coord, term=self.term)
        tt = result.timetable
        line = add_or_update_timetable_course_line(
            self.coord, tt, self.offering, "1"
        )
        add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="T1",
        )
        # Pack non-overlapping 30-min customs across Mon–Thu mornings
        days = ["MON", "TUE", "WED", "THU"]
        idx = 0
        while idx <= WORKLOAD_OVERFLOW_ROW_THRESHOLD:
            day = days[idx % len(days)]
            start = GRID_START_MINUTES + (idx // len(days)) * 30
            add_timetable_custom_grid_block(
                self.coord,
                tt,
                day=day,
                start_minutes=start,
                end_minutes=start + 30,
                custom_label=f"Activity {idx}",
            )
            idx += 1
        warnings = collect_one_page_warnings(tt)
        self.assertIn(DOCX_WORKLOAD_OVERFLOW_WARNING, warnings)

        tt2, line2 = self._tt(self.lect, sections="1")
        add_timetable_grid_block(
            self.lect,
            tt2,
            line2,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="T1",
        )
        warnings2 = collect_one_page_warnings(tt2)
        self.assertNotIn(DOCX_WORKLOAD_OVERFLOW_WARNING, warnings2)

    def test_34_35_36_audit_rules(self):
        tt, line = self._tt(self.coord, sections="1")
        add_timetable_grid_block(
            self.coord,
            tt,
            line,
            day="SUN",
            start_minutes=GRID_START_MINUTES,
            end_minutes=GRID_START_MINUTES + 120,
            section_number=1,
            location="T1",
        )
        ensure_grid_placement_complete(self.coord, tt)
        submit_staff_timetable(self.coord, tt, signature_file=staff_tt_signature_file())
        approve_staff_timetable(self.pc, tt, signature_file=staff_tt_signature_file())
        before = AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).count()
        result = generate_and_store_staff_timetable_docx(self.coord, tt)
        self.assertTrue(result.ok)
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_STAFF_TIMETABLE_DOCX_GENERATED).count(),
            before + 1,
        )
        before_dl = AuditLog.objects.count()
        client = self._client(self.coord)
        dl = client.get(
            reverse("course_workspace:staff_timetable_download_docx", args=[tt.pk])
        )
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before_dl)
        before_view = AuditLog.objects.count()
        client.get(reverse("course_workspace:staff_timetable_detail", args=[tt.pk]))
        self.assertEqual(AuditLog.objects.count(), before_view)
