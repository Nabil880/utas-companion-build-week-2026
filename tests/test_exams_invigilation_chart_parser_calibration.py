from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.exams_invigilation.models import (
    ExamDuty,
    InvigilationCycle,
    PdfExtractionRun,
    StaffDutyChartCell,
    StaffDutyChartRow,
)
from apps.exams_invigilation.parser.duty_code_classifier import (
    CHART_DUTY_COUNT_MARKER_EXAM,
    CHART_DUTY_COUNT_MARKER_STD,
    CLASS_COMMITTEE_OR_ADMIN,
    CLASS_NON_DUTY_MARKER,
    CLASS_REGULAR_EXAM_INDEX,
    CLASS_STANDBY_DUTY,
    chart_duty_count_codes_from_cells,
    chart_duty_count_token_from_raw,
    classify_duty_code,
    counts_toward_chart_duty_count,
    is_linkable_chart_duty_classification,
    legacy_chart_duty_count_before_calibration,
    normalize_duty_code,
    official_chart_duty_codes_from_cells,
)
from apps.exams_invigilation.parser.reconciliation import reconcile_schedule_with_chart
from apps.exams_invigilation.parser.row_processor import process_schedule_rows
from apps.exams_invigilation.parser.staff_duty_chart_parser import ChartDutyCell, ChartStaffRow, StaffDutyChartParseResult
from apps.exams_invigilation.services.staff_duty_reconciliation import (
    build_chart_calibration_preview,
    build_staff_duty_reconciliation_report,
)
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user

User = get_user_model()


def _cell(raw: str, *, classification: str | None = None) -> ChartDutyCell:
    normalized = normalize_duty_code(raw)
    return ChartDutyCell(
        column_index=0,
        date_label="31-May",
        session_label="9.00-11.00",
        duty_code_raw=raw,
        duty_code_normalized=normalized,
        code_classification=classification or classify_duty_code(raw),
    )


def _row(serial: str, name: str, *, duty_count: int, cells: list[ChartDutyCell]) -> ChartStaffRow:
    return ChartStaffRow(
        serial_number=serial,
        staff_name_raw=name,
        mobile_number="90000000",
        remarks="",
        duty_count=duty_count,
        source_page=32,
        cells=cells,
    )


class DutyCodeCalibrationUnitTests(TestCase):
    def test_re_typo_normalizes_to_e_series(self):
        self.assertEqual(normalize_duty_code("Re1"), "E1")
        self.assertEqual(normalize_duty_code("Re2"), "E2")
        self.assertEqual(normalize_duty_code("re3"), "E3")
        self.assertEqual(classify_duty_code("Re1"), CLASS_REGULAR_EXAM_INDEX)

    def test_exam_counts_for_chart_but_not_linkable(self):
        self.assertTrue(counts_toward_chart_duty_count(CHART_DUTY_COUNT_MARKER_EXAM, CLASS_NON_DUTY_MARKER))
        self.assertFalse(is_linkable_chart_duty_classification(CLASS_NON_DUTY_MARKER))

    def test_fesc_counts_for_chart_but_not_linkable(self):
        self.assertEqual(chart_duty_count_token_from_raw("FESC1"), "FESC1")
        self.assertEqual(classify_duty_code("FESC1"), CLASS_COMMITTEE_OR_ADMIN)
        self.assertFalse(is_linkable_chart_duty_classification(CLASS_COMMITTEE_OR_ADMIN))

    def test_std_counts_for_chart_only(self):
        self.assertTrue(counts_toward_chart_duty_count(CHART_DUTY_COUNT_MARKER_STD, CLASS_NON_DUTY_MARKER))

    def test_no_of_duties_numeric_not_counted_as_duty_code(self):
        self.assertIsNone(chart_duty_count_token_from_raw("5"))
        self.assertIsNone(chart_duty_count_token_from_raw("11"))

    def test_s52_standby_counts_without_linkable_classification(self):
        self.assertEqual(chart_duty_count_token_from_raw("S52"), "S52")
        self.assertEqual(classify_duty_code("S52"), CLASS_STANDBY_DUTY)
        self.assertFalse(is_linkable_chart_duty_classification(CLASS_STANDBY_DUTY))

    def test_duty_code_raw_preserved_on_cell_objects(self):
        cell = _cell("didi M26")
        self.assertEqual(cell.duty_code_raw, "didi M26")


class ChartDutyCountRowTests(TestCase):
    def test_demo_alpha_row_five_codes_ok(self):
        cells = [_cell("M26"), _cell("S52"), _cell("E59"), _cell("M112"), _cell("C57")]
        row = _row("60", "Mr. Demo Staff Alpha", duty_count=5, cells=cells)
        codes = chart_duty_count_codes_from_cells(row.cells)
        self.assertEqual(codes, ["M26", "S52", "E59", "M112", "C57"])
        reconciliation = reconcile_schedule_with_chart(
            process_schedule_rows([]),
            StaffDutyChartParseResult(chart_found=True, rows=[row], column_meta=[], source_pages=[32]),
        )
        mismatch = [i for i in reconciliation.issues if i.issue_code == "CHART_DUTY_COUNT_MISMATCH"]
        self.assertEqual(mismatch, [])

    def test_mohammed_khalifa_exam_plus_four_codes_is_five(self):
        cells = [_cell("EXAM"), _cell("S78"), _cell("M88"), _cell("M92"), _cell("M130")]
        row = _row("10", "Dr. Demo Staff Eta", duty_count=5, cells=cells)
        before = legacy_chart_duty_count_before_calibration(row.cells)
        after = chart_duty_count_codes_from_cells(row.cells)
        self.assertEqual(len(before), 4)
        self.assertEqual(len(after), 5)
        self.assertIn(CHART_DUTY_COUNT_MARKER_EXAM, after)

    def test_manavver_fesc_and_exam_count_eleven(self):
        cells = [
            _cell("FESC1"),
            _cell("FESC3"),
            _cell("FESC5"),
            _cell("FESC7"),
            _cell("EXAM"),
            _cell("EXAM"),
            _cell("FESC10"),
            _cell("EXAM"),
            _cell("FESC15"),
            _cell("FESC16"),
            _cell("FESC18"),
        ]
        row = _row("44", "Mr. Demo Duty Staff Theta", duty_count=11, cells=cells)
        self.assertEqual(len(chart_duty_count_codes_from_cells(row.cells)), 11)

    def test_nassir_fesc_ten(self):
        cells = [_cell(f"FESC{i}") for i in (2, 4, 6, 8, 9, 11, 12, 13, 14, 17)]
        row = _row("67", "Mr. Demo Duty Staff Iota", duty_count=10, cells=cells)
        self.assertEqual(len(chart_duty_count_codes_from_cells(row.cells)), 10)

    def test_re_typo_rows_recover_e_series(self):
        for serial, raw, expected in (
            ("12", "Re1", "E1"),
            ("22", "Re2", "E2"),
            ("33", "re3", "E3"),
        ):
            with self.subTest(serial=serial):
                cells = [_cell(raw), _cell("EXAM"), _cell("M78"), _cell("M118"), _cell("C18")]
                row = _row(serial, "Staff", duty_count=5, cells=cells)
                codes = chart_duty_count_codes_from_cells(row.cells)
                self.assertIn(expected, codes)
                self.assertEqual(len(codes), 5)


class ChartCalibrationCycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("chart_calib_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.demo_alpha_user = User.objects.create_user(
            username="demo_alpha.chart.calib",
            email="demo_alpha.chart.calib@example.com",
            password="testpass123",
        )
        cls.demo_alpha_profile = StaffProfile.objects.create(
            user=cls.demo_alpha_user,
            name="Demo Staff Alpha",
            email="demo_alpha.chart.calib@example.com",
            role=role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Chart Calibration Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_PUBLISHED,
        )
        cls.extraction_run = PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
        )

    def _persist_row(self, *, serial: str, name: str, duty_count: int, raw_cells: list[str]):
        chart_row = StaffDutyChartRow.objects.create(
            extraction_run=self.extraction_run,
            serial_number=serial,
            staff_name_raw=name,
            mobile_number="90000000",
            duty_count=duty_count,
            source_page=32,
            raw_row_json={"cells": []},
        )
        for idx, raw in enumerate(raw_cells):
            StaffDutyChartCell.objects.create(
                chart_row=chart_row,
                column_index=idx + 3,
                duty_code_raw=raw,
                duty_code_normalized=normalize_duty_code(raw),
                code_classification=classify_duty_code(raw),
            )
        return chart_row

    def test_demo_alpha_db_row_remains_ok(self):
        row = StaffDutyChartRow.objects.create(
            extraction_run=self.extraction_run,
            serial_number="60",
            staff_name_raw="Mr. Demo Staff Alpha",
            mobile_number="90000105",
            duty_count=5,
            staff_profile=self.demo_alpha_profile,
            source_page=32,
        )
        for code, classification in (
            ("M26", CLASS_REGULAR_EXAM_INDEX),
            ("S52", CLASS_STANDBY_DUTY),
            ("E59", CLASS_REGULAR_EXAM_INDEX),
            ("M112", CLASS_REGULAR_EXAM_INDEX),
            ("C57", CLASS_REGULAR_EXAM_INDEX),
        ):
            StaffDutyChartCell.objects.create(
                chart_row=row,
                column_index=0,
                duty_code_raw=code,
                duty_code_normalized=code,
                code_classification=classification,
            )
        report = build_staff_duty_reconciliation_report(self.cycle)
        demo_alpha = next(r for r in report.rows if "Staff Alpha" in r.chart_staff_name_raw)
        self.assertEqual(demo_alpha.chart_duty_codes, ["M26", "S52", "E59", "M112", "C57"])
        self.assertEqual(demo_alpha.chart_code_count, 5)
        self.assertNotEqual(demo_alpha.mismatch_status, "CHART_COUNT_MISMATCH")

    def test_exam_fesc_do_not_create_exam_duty(self):
        self._persist_row(serial="99", name="FESC Staff", duty_count=2, raw_cells=["FESC1", "EXAM"])
        self.assertFalse(ExamDuty.objects.filter(cycle=self.cycle, exam_index="FESC1").exists())
        self.assertFalse(ExamDuty.objects.filter(cycle=self.cycle, exam_index="EXAM").exists())

    def test_calibration_preview_fixes_demo_exam_marker_pattern(self):
        self._persist_row(
            serial="10",
            name="Dr. Demo Staff Eta",
            duty_count=5,
            raw_cells=["EXAM", "S78", "M88", "M92", "M130"],
        )
        preview = build_chart_calibration_preview(self.cycle)
        demo_row = next(r for r in preview.rows if "Staff Eta" in r.staff_name_raw)
        self.assertEqual(demo_row.status, "FIXED")
        self.assertEqual(demo_row.after_count, 5)
        self.assertIn(CHART_DUTY_COUNT_MARKER_EXAM, demo_row.recovered_tokens)

    def test_official_codes_exclude_exam_for_link_surface(self):
        cells = [_cell("EXAM"), _cell("M26")]
        self.assertEqual(official_chart_duty_codes_from_cells(cells), ["M26"])
