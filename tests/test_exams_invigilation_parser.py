from __future__ import annotations

import json
from pathlib import Path

from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from django.contrib.auth import get_user_model

from apps.exams_invigilation.parser import NormalizedScheduleRow
from apps.exams_invigilation.parser.annexure_guard import (
    page_should_stop_parsing,
    row_looks_like_annexure,
    text_looks_like_annexure,
)
from apps.exams_invigilation.parser.duty_code_classifier import (
    CLASS_COMMITTEE_OR_ADMIN,
    CLASS_NON_DUTY_MARKER,
    CLASS_REGULAR_EXAM_INDEX,
    CLASS_RHS_DUTY,
    CLASS_STANDBY_DUTY,
    classify_duty_code,
    normalize_duty_code,
    text_looks_like_staff_duty_chart_title,
)
from apps.exams_invigilation.parser.reconciliation import reconcile_schedule_with_chart
from apps.exams_invigilation.parser.row_processor import process_schedule_rows
from apps.exams_invigilation.parser.staff_duty_chart_parser import (
    StaffDutyChartParseResult,
    _build_column_meta,
    _parse_chart_table,
)
from apps.exams_invigilation.parser.pdf_invigilation_parser import parse_normalized_rows
from apps.exams_invigilation.parser.table_normalizer import (
    carry_forward_rows,
    normalize_schedule_rows,
    parse_date_string,
    parse_time_string,
)
from apps.exams_invigilation.models import PdfExtractionIssue

User = get_user_model()

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "exams_invigilation" / "sample_schedule_rows.json"
LAYOUT_FIXTURE_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "exams_invigilation" / "official_layout_table_rows.json"
)
CHART_FIXTURE_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "exams_invigilation" / "official_staff_duty_chart_rows.json"
)


class InvigilationParserTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        user = User.objects.create_user(username="invig_parser_staff", password="testpass123")
        StaffProfile.objects.create(
            user=user,
            name="Mr. Invigilator One",
            email="invig_parser_staff@example.com",
            role=role,
            unit="Computer Engineering",
            branch="Muscat",
        )

    def _rows_from_fixture(self) -> list[NormalizedScheduleRow]:
        payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        return [NormalizedScheduleRow(**row, raw=row) for row in payload]

    def test_carry_forward_repeated_date_time(self):
        rows = [
            {"exam_day": "Monday", "exam_date": "15/06/2026", "time": "09:00", "course_code": "A"},
            {"exam_day": "", "exam_date": "", "time": "", "course_code": "B"},
        ]
        carried = carry_forward_rows(rows)
        self.assertEqual(carried[1]["exam_date"], "15/06/2026")
        self.assertEqual(carried[1]["time"], "09:00")

    def test_multiline_course_title_normalized_in_table_rows(self):
        raw_rows = [
            [
                "Exam Day",
                "Exam Date",
                "Time",
                "Course Code",
                "Course Title",
                "Section",
                "Students",
                "Teacher",
                "Room",
                "Index",
                "Invigilator 1",
                "Invigilator 2",
            ],
            [
                "Monday",
                "15/06/2026",
                "09:00",
                "EGCO3130",
                "Embedded Systems\nDesign",
                "02",
                "24",
                "Mr. Teacher",
                "B205",
                "2",
                "Mr. Invigilator One",
                "",
            ],
        ]
        normalized = normalize_schedule_rows(raw_rows)
        self.assertEqual(len(normalized), 1)
        self.assertEqual(normalized[0].course_title, "Embedded Systems Design")

    def test_carry_forward_does_not_copy_duty_specific_fields(self):
        rows = [
            {
                "exam_day": "Monday",
                "exam_date": "31-May-26",
                "time": "9:00 - 11:00",
                "course_code": "EGCO3120",
                "course_title": "Networks",
                "exam_index": "M1",
                "invigilator_1": "Staff A",
            },
            {
                "exam_day": "",
                "exam_date": "",
                "time": "",
                "course_code": "",
                "course_title": "",
                "section": "2",
                "exam_index": "",
                "invigilator_1": "",
            },
        ]
        carried = carry_forward_rows(rows)
        self.assertEqual(carried[1]["course_code"], "EGCO3120")
        self.assertEqual(carried[1]["exam_index"], "")
        self.assertEqual(carried[1]["invigilator_1"], "")

    def test_parse_date_and_time_official_formats(self):
        from datetime import date, time

        self.assertEqual(parse_date_string("31-May-26"), date(2026, 5, 31))
        self.assertEqual(parse_time_string("9:00 - 11:00"), time(9, 0))
        self.assertEqual(parse_time_string("12-02"), time(12, 0))

    def test_instruction_page_with_swap_mention_does_not_stop_parsing(self):
        instructions = (
            "Invigilation changes require written approval and use of the swap/replacement forms. "
            "Standby invigilation duties are listed separately."
        )
        self.assertFalse(page_should_stop_parsing(instructions))
        self.assertTrue(page_should_stop_parsing("Annexure I\nInvigilation Duty SWAP Form"))

    def test_official_layout_fixture_parses_mce_and_eece_rows(self):
        raw_rows = json.loads(LAYOUT_FIXTURE_PATH.read_text(encoding="utf-8"))
        normalized = normalize_schedule_rows(raw_rows)
        codes = {row.course_code for row in normalized}
        self.assertIn("EGOG2130", codes)
        self.assertIn("EGEL2130", codes)
        self.assertGreaterEqual(len(normalized), 10)

    def test_official_layout_skips_standby_rhs_and_annexure(self):
        raw_rows = json.loads(LAYOUT_FIXTURE_PATH.read_text(encoding="utf-8"))
        normalized = normalize_schedule_rows(raw_rows)
        for row in normalized:
            self.assertNotEqual(row.exam_index, "S1")
            self.assertNotIn("Staff Alpha", row.invigilator_1)
            self.assertNotIn("Staff Alpha", row.invigilator_2)
        invigilator_text = " ".join(row.invigilator_1 + row.invigilator_2 for row in normalized)
        self.assertNotIn("REQUESTER INVIGILATION", invigilator_text.upper())

    def test_official_layout_supplemental_parser_extracts_standby(self):
        from apps.exams_invigilation.parser.supplemental_duty_parser import (
            parse_supplemental_duties_from_page_rows,
        )

        raw_rows = json.loads(LAYOUT_FIXTURE_PATH.read_text(encoding="utf-8"))
        page_rows = [(1, row) for row in raw_rows]
        result = parse_supplemental_duties_from_page_rows(page_rows)
        codes = {entry.duty_code for entry in result.entries}
        staff_names = {entry.raw_staff_name for entry in result.entries}
        self.assertIn("S1", codes)
        self.assertIn("Staff Alpha", staff_names)
        self.assertGreater(result.standby_sections_found, 0)

    def test_multiline_teacher_name_from_official_layout(self):
        raw_rows = json.loads(LAYOUT_FIXTURE_PATH.read_text(encoding="utf-8"))
        normalized = normalize_schedule_rows(raw_rows)
        egreme = next(row for row in normalized if row.course_code == "EGREME5240")
        self.assertIn("DEMO", egreme.teacher_name.upper())
        self.assertIn("LECTURER", egreme.teacher_name.upper())

    def test_multiline_invigilator_names_split_across_lines(self):
        raw_rows = [
            [
                "Exam Day",
                "Exam Date",
                "Time",
                "Course Code",
                "Course Title",
                "Section",
                "Students",
                "Teacher",
                "Room",
                "Index",
                "Invigilator 1",
                "Invigilator 2",
            ],
            [
                "Monday",
                "08-Jun-26",
                "9:00 - 11:00",
                "EGCO4230",
                "ADVANCED OPERATING SYSTEMS",
                "1",
                "15",
                "DR. DEMO FACULTY TWELVE",
                "CE121",
                "E50",
                "Dr. Demo\nInvigilator Alpha",
                "Mr. Demo\nInvigilator Beta",
            ],
        ]
        normalized = normalize_schedule_rows(raw_rows)
        self.assertEqual(len(normalized), 1)
        self.assertIn("Demo", normalized[0].invigilator_1)
        self.assertIn("Alpha", normalized[0].invigilator_1)
        self.assertIn("Demo", normalized[0].invigilator_2)
        self.assertIn("Beta", normalized[0].invigilator_2)

    def test_official_layout_fixture_blocking_when_incomplete_rows_present(self):
        raw_rows = json.loads(LAYOUT_FIXTURE_PATH.read_text(encoding="utf-8"))
        normalized = normalize_schedule_rows(raw_rows)
        result = parse_normalized_rows(normalized)
        blocking = [i for i in result.processor_result.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING]
        self.assertTrue(len(blocking) > 0)

    def test_annexure_guard_detects_swap_form(self):
        self.assertTrue(text_looks_like_annexure("Annexure I: Invigilation Duty SWAP Form"))
        self.assertTrue(row_looks_like_annexure(["Annexure II", "Replacement Form", "", ""]))

    def test_fixture_parser_creates_sessions_duties_assignments(self):
        rows = self._rows_from_fixture()
        result = parse_normalized_rows(rows)
        processor = result.processor_result
        self.assertEqual(len(processor.sessions), 1)
        self.assertEqual(len(processor.duties), 2)
        self.assertEqual(len(processor.assignments), 3)
        self.assertEqual(processor.blocking_issue_count, 0)

    def test_missing_critical_fields_create_blocking_issues(self):
        rows = [
            NormalizedScheduleRow(
                row_index=0,
                course_code="",
                exam_index="",
                invigilator_1="",
                invigilator_2="",
                raw={},
            )
        ]
        result = parse_normalized_rows(rows)
        blocking = [i for i in result.processor_result.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING]
        codes = {i.issue_code for i in blocking}
        self.assertIn("MISSING_EXAM_DATE", codes)
        self.assertIn("MISSING_TIME", codes)
        self.assertIn("MISSING_COURSE_CODE", codes)
        self.assertIn("MISSING_EXAM_INDEX", codes)
        self.assertIn("MISSING_INVIGILATOR", codes)

    def test_unmatched_staff_is_warning(self):
        rows = [
            NormalizedScheduleRow(
                row_index=0,
                exam_day="Monday",
                exam_date="15/06/2026",
                time="09:00",
                course_code="EGCO3000",
                course_title="Sample",
                exam_index="1",
                room_number="A101",
                invigilator_1="Totally Unknown Person",
                raw={},
            )
        ]
        result = parse_normalized_rows(rows)
        warnings = [i for i in result.processor_result.issues if i.severity == PdfExtractionIssue.SEVERITY_WARNING]
        self.assertTrue(any(i.issue_code == "UNMATCHED_STAFF" for i in warnings))

    def test_matched_staff_from_fixture(self):
        rows = self._rows_from_fixture()
        result = parse_normalized_rows(rows)
        matched = [a for a in result.processor_result.assignments if a["match_status"] == "MATCHED"]
        self.assertEqual(len(matched), 2)

    def test_staff_duty_chart_title_detection(self):
        self.assertTrue(
            text_looks_like_staff_duty_chart_title(
                "EECE UNIT-Exam & invigilation Duties- Sem:2-2024-25 Final EXAM"
            )
        )
        self.assertFalse(text_looks_like_staff_duty_chart_title("MCE Final Examination Time Table"))

    def test_duty_code_normalization_and_classification(self):
        self.assertEqual(normalize_duty_code("m5"), "M5")
        self.assertEqual(normalize_duty_code("Exam"), "EXAM")
        self.assertEqual(classify_duty_code("M96"), CLASS_REGULAR_EXAM_INDEX)
        self.assertEqual(classify_duty_code("E57"), CLASS_REGULAR_EXAM_INDEX)
        self.assertEqual(classify_duty_code("C44"), CLASS_REGULAR_EXAM_INDEX)
        self.assertEqual(classify_duty_code("S42"), CLASS_STANDBY_DUTY)
        self.assertEqual(classify_duty_code("R53"), CLASS_RHS_DUTY)
        self.assertEqual(classify_duty_code("FESC1"), CLASS_COMMITTEE_OR_ADMIN)
        self.assertEqual(classify_duty_code("EXAM"), CLASS_NON_DUTY_MARKER)
        self.assertEqual(classify_duty_code("Abroad work assignment"), CLASS_NON_DUTY_MARKER)
        self.assertEqual(classify_duty_code("PC"), CLASS_COMMITTEE_OR_ADMIN)

    def test_official_chart_fixture_parses_staff_rows_and_cells(self):
        table = json.loads(CHART_FIXTURE_PATH.read_text(encoding="utf-8"))
        column_meta = _build_column_meta(table)
        rows = _parse_chart_table(table, source_page=32, column_meta=column_meta)
        self.assertGreaterEqual(len(rows), 5)
        self.assertGreaterEqual(sum(len(r.cells) for r in rows), 10)
        demo_staff = next(r for r in rows if r.serial_number == "2")
        codes = {c.duty_code_normalized for c in demo_staff.cells}
        self.assertIn("M5", codes)
        self.assertIn("S42", codes)

    def test_reconciliation_links_chart_codes_to_schedule_duties(self):
        schedule_rows = [
            NormalizedScheduleRow(
                row_index=0,
                exam_day="Sunday",
                exam_date="31-May-26",
                time="9:00 - 11:00",
                course_code="EGOG2130",
                course_title="Sample",
                exam_index="M1",
                room_number="SP01",
                invigilator_1="Mr. Invigilator One",
                raw={},
            )
        ]
        processor = process_schedule_rows(schedule_rows)
        chart = StaffDutyChartParseResult(
            chart_found=True,
            rows=[],
            column_meta=[],
            source_pages=[32],
        )
        from apps.exams_invigilation.parser.staff_duty_chart_parser import ChartDutyCell, ChartStaffRow

        chart.rows = [
            ChartStaffRow(
                serial_number="99",
                staff_name_raw="Mr. Invigilator One",
                mobile_number="90000000",
                remarks="",
                duty_count=1,
                source_page=32,
                match_status="MATCHED",
                cells=[
                    ChartDutyCell(
                        column_index=4,
                        date_label="31-May",
                        session_label="9.00-11.00",
                        duty_code_raw="M1",
                        duty_code_normalized="M1",
                        code_classification=CLASS_REGULAR_EXAM_INDEX,
                    )
                ],
            )
        ]
        reconciliation = reconcile_schedule_with_chart(processor, chart)
        self.assertEqual(reconciliation.linked_cell_count, 1)
        blocking_codes = {i.issue_code for i in reconciliation.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING}
        self.assertNotIn("CHART_CODE_UNLINKED", blocking_codes)

    def test_reconciliation_flags_unlinked_regular_chart_code(self):
        processor = process_schedule_rows([])
        from apps.exams_invigilation.parser.staff_duty_chart_parser import ChartDutyCell, ChartStaffRow

        chart = StaffDutyChartParseResult(chart_found=True, rows=[], column_meta=[], source_pages=[32])
        chart.rows = [
            ChartStaffRow(
                serial_number="1",
                staff_name_raw="Unknown Staff",
                mobile_number="",
                remarks="",
                duty_count=1,
                source_page=32,
                cells=[
                    ChartDutyCell(
                        column_index=4,
                        date_label="31-May",
                        session_label="9.00-11.00",
                        duty_code_raw="M999",
                        duty_code_normalized="M999",
                        code_classification=CLASS_REGULAR_EXAM_INDEX,
                    )
                ],
            )
        ]
        reconciliation = reconcile_schedule_with_chart(processor, chart)
        self.assertTrue(any(i.issue_code == "CHART_CODE_UNLINKED" for i in reconciliation.issues))

    def test_section_continuation_missing_index_is_warning_not_blocking(self):
        rows = [
            NormalizedScheduleRow(
                row_index=0,
                exam_day="Sunday",
                exam_date="31-May-26",
                time="9:00 - 11:00",
                course_code="EGEL2130",
                exam_index="E5",
                invigilator_1="Staff A",
                raw={},
            ),
            NormalizedScheduleRow(
                row_index=1,
                exam_day="",
                exam_date="",
                time="",
                course_code="EGEL2130",
                section="2",
                room_number="N324",
                exam_index="E6",
                invigilator_1="Staff B",
                is_section_continuation=True,
                raw={},
            ),
        ]
        result = process_schedule_rows(rows)
        blocking = [i for i in result.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING]
        self.assertEqual(blocking, [])
        self.assertEqual(len(result.duties), 2)

    def test_course_component_row_skipped_without_blocking(self):
        rows = [
            NormalizedScheduleRow(
                row_index=0,
                exam_day="Sunday",
                exam_date="31-May-26",
                time="9:00 - 11:00",
                course_code="EGEL2130",
                exam_index="E5",
                invigilator_1="Staff A",
                raw={},
            ),
            NormalizedScheduleRow(
                row_index=1,
                course_code="EGEL2130",
                section="2",
                student_count="10",
                is_section_continuation=True,
                is_course_component=True,
                raw={},
            ),
        ]
        result = process_schedule_rows(rows)
        blocking = [i for i in result.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING]
        self.assertEqual(blocking, [])
        self.assertEqual(len(result.duties), 1)
        self.assertTrue(any(i.issue_code == "COURSE_COMPONENT_SKIPPED" for i in result.issues))

    def test_scope_aware_schedule_only_index_classification(self):
        from apps.exams_invigilation.parser.scope_classifier import (
            SCOPE_EXPECTED_OUT_OF_CHART,
            SCOPE_TRUE_RECONCILIATION_GAP,
            classify_schedule_only_index,
        )

        duty_section = {"is_section_continuation": True}
        self.assertEqual(
            classify_schedule_only_index(
                "E99",
                duty=duty_section,
                chart_regular_indexes={"E5", "E6"},
                index_duty_counts={"E99": 1},
            ),
            SCOPE_EXPECTED_OUT_OF_CHART,
        )
        self.assertEqual(
            classify_schedule_only_index(
                "E99",
                duty={"is_section_continuation": False},
                chart_regular_indexes={"E5", "E6"},
                index_duty_counts={"E99": 1},
            ),
            SCOPE_TRUE_RECONCILIATION_GAP,
        )

    def test_chart_informed_invigilator_suggestion_downgrades_blocking(self):
        from apps.exams_invigilation.parser.staff_duty_chart_parser import ChartDutyCell, ChartStaffRow
        from apps.exams_invigilation.parser.staff_duty_chart_parser import StaffDutyChartParseResult

        schedule_rows = [
            NormalizedScheduleRow(
                row_index=5,
                exam_day="Sunday",
                exam_date="31-May-26",
                time="9:00 - 11:00",
                course_code="EGEL4110",
                exam_index="E53",
                room_number="SP13",
                raw={},
            )
        ]
        processor = process_schedule_rows(schedule_rows)
        self.assertTrue(any(i.issue_code == "MISSING_INVIGILATOR" and i.severity == PdfExtractionIssue.SEVERITY_BLOCKING for i in processor.issues))

        chart = StaffDutyChartParseResult(chart_found=True, rows=[], column_meta=[], source_pages=[32])
        chart.rows = [
            ChartStaffRow(
                serial_number="5",
                staff_name_raw="Dr. Example Invigilator",
                mobile_number="90000001",
                remarks="",
                duty_count=1,
                source_page=32,
                cells=[
                    ChartDutyCell(
                        column_index=4,
                        date_label="31-May",
                        session_label="9.00-11.00",
                        duty_code_raw="E53",
                        duty_code_normalized="E53",
                        code_classification=CLASS_REGULAR_EXAM_INDEX,
                    )
                ],
            )
        ]
        reconciliation = reconcile_schedule_with_chart(processor, chart)
        blocking_invigilator = [
            i
            for i in processor.issues
            if i.issue_code in {"MISSING_INVIGILATOR", "MISSING_INVIGILATOR_CHART_SUGGESTION"}
            and i.row_index == 5
        ]
        self.assertTrue(any(i.issue_code == "MISSING_INVIGILATOR_CHART_SUGGESTION" for i in blocking_invigilator))
        self.assertFalse(any(i.severity == PdfExtractionIssue.SEVERITY_BLOCKING and i.issue_code == "MISSING_INVIGILATOR" for i in processor.issues))
        self.assertEqual(reconciliation.summary.get("chart_suggestions_count"), 1)
        self.assertEqual(reconciliation.summary.get("chart_suggestions_auto_applied"), 0)

    def test_parser_profile_detected_when_chart_present(self):
        from apps.exams_invigilation.parser.parser_profile import PARSER_PROFILE_OFFICIAL_FINAL_EXAM_WITH_STAFF_CHART
        from apps.exams_invigilation.parser.staff_duty_chart_parser import StaffDutyChartParseResult

        chart = StaffDutyChartParseResult(chart_found=True, rows=[], column_meta=[], source_pages=[32])
        reconciliation = reconcile_schedule_with_chart(process_schedule_rows([]), chart)
        self.assertEqual(reconciliation.parser_profile, PARSER_PROFILE_OFFICIAL_FINAL_EXAM_WITH_STAFF_CHART)

    def test_extract_index_token_from_corrupted_cell(self):
        from apps.exams_invigilation.parser.exam_index_tokens import extract_index_token

        self.assertEqual(extract_index_token("M9 Mr."), "M9")
        self.assertEqual(extract_index_token("C44"), "C44")
        self.assertEqual(extract_index_token("exam E57 slot"), "E57")

    def test_page_text_index_scan_finds_m9_and_c44(self):
        from apps.exams_invigilation.parser.exam_index_scanner import scan_page_text_for_indexes

        m9_line = (
            "EGREME5130 MAINTAIDEMO_ALPHAITY ENGINEERING Dr. Demo Teacher ME211 M9 "
            "Mr. Demo Invigilator Alpha Mr. Demo Invigilator Beta"
        )
        c44_line = (
            "EGCV4220 WATER RESOURCES ENGINEERING Mr. Demo Teacher N337 C44 "
            "Mr. Demo Invigilator Gamma Dr. Demo Invigilator Delta"
        )
        m9_candidates = scan_page_text_for_indexes(m9_line, page_number=6)
        c44_candidates = scan_page_text_for_indexes(c44_line, page_number=18)
        self.assertTrue(any(c.exam_index == "M9" for c in m9_candidates))
        self.assertTrue(any(c.exam_index == "C44" for c in c44_candidates))

    def test_index_recovery_links_chart_code_from_text_map(self):
        from apps.exams_invigilation.parser.exam_index_scanner import ExamIndexMap, IndexCandidate
        from apps.exams_invigilation.parser.exam_index_tokens import SOURCE_TEXT_INDEX_SCAN
        from apps.exams_invigilation.parser.index_recovery import apply_index_first_recovery
        from apps.exams_invigilation.parser.staff_duty_chart_parser import ChartDutyCell, ChartStaffRow, StaffDutyChartParseResult

        processor = process_schedule_rows([])
        index_map = ExamIndexMap()
        index_map.add(
            IndexCandidate(
                exam_index="M9",
                source_page=6,
                course_code="EGREME5130",
                room_number="ME211",
                invigilator_1="Mr. Demo Invigilator Alpha",
                confidence=0.8,
                source_method=SOURCE_TEXT_INDEX_SCAN,
            )
        )
        chart = StaffDutyChartParseResult(chart_found=True, rows=[], column_meta=[], source_pages=[32])
        chart.rows = [
            ChartStaffRow(
                serial_number="16",
                staff_name_raw="Mr. Demo Invigilator Beta",
                mobile_number="90000042",
                remarks="",
                duty_count=1,
                source_page=32,
                cells=[
                    ChartDutyCell(
                        column_index=4,
                        date_label="31-May",
                        session_label="12:00- 2.00",
                        duty_code_raw="M9",
                        duty_code_normalized="M9",
                        code_classification=CLASS_REGULAR_EXAM_INDEX,
                    )
                ],
            )
        ]
        stats = apply_index_first_recovery(processor, index_map, chart)
        self.assertEqual(stats["recovered_duties_added"], 1)
        self.assertEqual(stats["chart_codes_linked_after"], 1)
        self.assertTrue(any(d.get("exam_index") == "M9" for d in processor.duties))

    def test_cae_page_title_no_longer_triggers_standby_skip(self):
        from apps.exams_invigilation.parser.annexure_guard import (
            row_looks_like_page_title,
            row_looks_like_standby_or_rhs_data,
        )

        row = ["CAE Final Examination Time Table S2 2025 - 2026", "", "", "", "", "", "", "", "", "", "", ""]
        self.assertTrue(row_looks_like_page_title(row))
        self.assertFalse(row_looks_like_standby_or_rhs_data(row, in_unsupported_section=False))

    def test_table_row_m9_index_cell_normalized(self):
        raw_rows = [
            [
                "Exam Day",
                "Exam Date",
                "Time",
                "Course Code",
                "Course Title",
                "Section",
                "Students",
                "Teacher",
                "Room",
                "Index",
                "Invigilator 1",
                "Invigilator 2",
            ],
            [
                "",
                "",
                "",
                "EGREME5130",
                "MAINTAIDEMO_ALPHAITY ENGINEERING",
                "1",
                "5",
                "Dr. Demo Teacher",
                "ME211",
                "M9 Mr.",
                "Demo Staff Zeta",
                "didi Mr. Demo Staff Epsilon",
            ],
        ]
        normalized = normalize_schedule_rows(raw_rows)
        self.assertEqual(len(normalized), 1)
        self.assertEqual(normalized[0].exam_index, "M9")

    def test_special_session_17_and_may_column_detected(self):
        from apps.exams_invigilation.parser.special_session import SPECIAL_SESSION_17_MAY, detect_special_session

        table = [
            ["", "", "", "", "", ""],
            ["", "", "", "", "", ""],
            ["", "", "Mobile", "17 and May", "31-May", ""],
            ["S No", "Staff Name", "number", "10-11am", "9.00-11.00", "Remarks"],
            ["1", "Mr. Test Staff", "12345", "E1", "", ""],
        ]
        meta = _build_column_meta(table)
        special = [m for m in meta if m.is_special_session]
        self.assertEqual(len(special), 1)
        self.assertEqual(special[0].special_session_key, SPECIAL_SESSION_17_MAY)
        self.assertIn("17 and May", special[0].normalized_session_label)
        detected = detect_special_session("17 and May", "10-11am")
        self.assertTrue(detected["is_special_session"])

    def test_eseries_special_session_classified_chart_only(self):
        from apps.exams_invigilation.parser.special_session import (
            LINK_STATUS_SPECIAL_CHART_ONLY,
            classify_special_session_link,
        )

        status, reason = classify_special_session_link(
            duty_code="E1",
            has_detailed_duty=False,
            is_special_column=True,
        )
        self.assertEqual(status, LINK_STATUS_SPECIAL_CHART_ONLY)
        self.assertIn("E-series", reason)

    def test_merge_fragments_same_index_session(self):
        from apps.exams_invigilation.parser.duty_merge import merge_fragmented_duties

        rows = [
            NormalizedScheduleRow(
                row_index=1,
                exam_day="Sunday",
                exam_date="31-May-26",
                time="12:00 - 2:00",
                course_code="EGREME5130",
                course_title="Course A",
                section="1",
                room_number="",
                exam_index="",
                invigilator_1="",
                invigilator_2="",
                is_section_continuation=False,
                is_course_component=False,
                raw={},
            ),
            NormalizedScheduleRow(
                row_index=2,
                exam_day="Sunday",
                exam_date="31-May-26",
                time="12:00 - 2:00",
                course_code="EGREME5130",
                course_title="Course A",
                section="1",
                room_number="ME211",
                exam_index="M9",
                invigilator_1="Mr. Invigilator One",
                invigilator_2="",
                is_section_continuation=False,
                is_course_component=False,
                raw={},
            ),
            NormalizedScheduleRow(
                row_index=3,
                exam_day="Sunday",
                exam_date="31-May-26",
                time="12:00 - 2:00",
                course_code="EGMP5102",
                course_title="Course B",
                section="1",
                room_number="",
                exam_index="",
                invigilator_1="",
                invigilator_2="",
                is_section_continuation=False,
                is_course_component=False,
                raw={},
            ),
        ]
        processor = process_schedule_rows(rows)
        stats = merge_fragmented_duties(processor)
        m9 = [d for d in processor.duties if d.get("exam_index") == "M9"]
        self.assertEqual(len(m9), 1)
        self.assertGreaterEqual(stats["fragments_merged"], 2)
        self.assertGreaterEqual(len((m9[0].get("raw_row_json") or {}).get("merged_components", [])), 2)

    def test_special_session_chart_only_does_not_block_reconciliation(self):
        from apps.exams_invigilation.parser.duty_merge import merge_fragmented_duties
        from apps.exams_invigilation.parser.issue_refinement import refine_blocking_issues_after_merge
        from apps.exams_invigilation.parser.special_session_recovery import recover_special_chart_sessions
        from apps.exams_invigilation.parser.staff_duty_chart_parser import ChartDutyCell, ChartStaffRow

        processor = process_schedule_rows([])
        chart = StaffDutyChartParseResult(chart_found=True, rows=[], column_meta=[], source_pages=[32])
        chart.rows = [
            ChartStaffRow(
                serial_number="1",
                staff_name_raw="Mr. Special Staff",
                mobile_number="99999",
                remarks="",
                duty_count=1,
                source_page=32,
                cells=[
                    ChartDutyCell(
                        column_index=3,
                        date_label="17 and May",
                        session_label="10-11am",
                        duty_code_raw="E1",
                        duty_code_normalized="E1",
                        code_classification=CLASS_REGULAR_EXAM_INDEX,
                        is_special_session=True,
                        special_session_key="SPECIAL_SESSION_17_MAY",
                        special_session_label="17 and May",
                        normalized_session_label="17 and May · 10-11am",
                        special_session_confidence=0.9,
                        can_link_to_detailed_duty=False,
                    )
                ],
            )
        ]
        recover_special_chart_sessions(processor, chart, None)
        reconciliation = reconcile_schedule_with_chart(processor, chart)
        processor.issues = refine_blocking_issues_after_merge(processor)
        blocking_codes = {
            i.issue_code for i in processor.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING
        }
        self.assertNotIn("CHART_CODE_UNLINKED", blocking_codes)

    def test_course_component_missing_index_downgraded_after_refinement(self):
        from apps.exams_invigilation.parser.issue_refinement import refine_blocking_issues_after_merge

        rows = [
            NormalizedScheduleRow(
                row_index=1,
                exam_day="Monday",
                exam_date="15/06/2026",
                time="09:00",
                course_code="EGCO3120",
                course_title="Networks",
                section="02",
                room_number="B205",
                exam_index="",
                invigilator_1="",
                invigilator_2="",
                is_section_continuation=False,
                is_course_component=True,
                raw={},
            ),
        ]
        processor = process_schedule_rows(rows)
        processor.issues = refine_blocking_issues_after_merge(processor)
        blocking = [i for i in processor.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING]
        self.assertEqual(blocking, [])

    def test_true_primary_missing_index_still_blocks(self):
        from apps.exams_invigilation.parser.issue_refinement import refine_blocking_issues_after_merge

        rows = [
            NormalizedScheduleRow(
                row_index=1,
                exam_day="Monday",
                exam_date="15/06/2026",
                time="09:00",
                course_code="EGCO3120",
                course_title="Networks",
                section="01",
                room_number="B205",
                exam_index="",
                invigilator_1="Mr. Invigilator One",
                invigilator_2="",
                is_section_continuation=False,
                is_course_component=False,
                raw={},
            ),
        ]
        processor = process_schedule_rows(rows)
        processor.issues = refine_blocking_issues_after_merge(processor)
        blocking = [i.issue_code for i in processor.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING]
        self.assertIn("MISSING_EXAM_INDEX", blocking)
