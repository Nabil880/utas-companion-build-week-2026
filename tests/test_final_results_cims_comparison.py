"""CGA-CIMS-R7C1: handler-package aggregate CIMS comparison tests."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.final_results.cims_comparison import (
    PACKAGE_DIFFERENCES_FOUND,
    PACKAGE_MATCHED,
    PACKAGE_NOT_UPLOADED,
    PACKAGE_PARTIALLY_UPLOADED,
    STATUS_BLANK_CIMS_MARK,
    STATUS_DUPLICATE_CIMS_ROW,
    STATUS_GRADE_MISMATCH,
    STATUS_MARK_MISMATCH,
    STATUS_MATCH,
    STATUS_MISSING_IN_CGA,
    STATUS_MISSING_IN_CIMS,
    STATUS_RESULT_MISMATCH,
    STATUS_WRONG_SECTION_FOR_HANDLER,
    compare_cims_package_to_cga,
)
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry, FinalResultsTheoryMark
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import WorkflowInstance

User = get_user_model()


def _parsed_pdf(*, section: str, rows: list[dict]) -> dict:
    return {
        "metadata": {"section": section},
        "rows": rows,
        "warnings": [],
        "parse_method": "table",
    }


def _cims_row(
    *,
    student_number: str,
    marks,
    grade: str,
    section: str = "1",
    result: str = "P",
    student_name: str = "",
) -> dict:
    return {
        "section": section,
        "sno": "1",
        "student_number": student_number,
        "student_name": student_name or f"Student {student_number}",
        "department_name": "Engineering",
        "marks": Decimal(str(marks)) if marks is not None else None,
        "result": result if marks is not None else None,
        "grade": grade if marks is not None else None,
        "remarks": "",
    }


class CimsComparisonFixtureMixin:
    _offering_seq = 0

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="cims_cmp_user", password="pass")
        cls.course = Course.objects.create(
            code="CIMSCMP100",
            title="CIMS Comparison Course",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
            pass_grade="C",
        )

    @classmethod
    def _offering_with_students(cls, students: list[dict]) -> FinalResultsOffering:
        cls._offering_seq += 1
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=cls.user,
        )
        offering = FinalResultsOffering.objects.create(
            course=cls.course,
            semester=f"S{cls._offering_seq}",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            workflow=wf,
            created_by=cls.user,
        )
        ensure_assessment_scheme(offering)
        for student in students:
            FinalResultsRosterEntry.objects.create(
                offering=offering,
                student_number=student["student_number"],
                student_name=student.get("student_name", student["student_number"]),
                section_number=student.get("section", "1"),
            )
        ensure_blank_mark_records_for_offering(offering)
        for student in students:
            if "marks" not in student:
                continue
            tm = FinalResultsTheoryMark.objects.get(
                roster_entry__offering=offering,
                roster_entry__student_number=student["student_number"],
            )
            for field, value in student["marks"].items():
                setattr(tm, field, Decimal(str(value)))
            tm.save()
        return offering


class CimsPackageComparisonTests(CimsComparisonFixtureMixin, TestCase):
    def test_no_parsed_pdfs_returns_not_uploaded(self):
        offering = self._offering_with_students(
            [{"student_number": "S1", "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}}]
        )
        result = compare_cims_package_to_cga(offering, [], assigned_sections=["1"])
        summary = result["comparison_summary_json"]
        self.assertEqual(summary["package_status"], PACKAGE_NOT_UPLOADED)
        self.assertFalse(summary["can_submit_to_ac_head"])

    def test_empty_assigned_sections_returns_error(self):
        offering = self._offering_with_students([{"student_number": "S1"}])
        result = compare_cims_package_to_cga(
            offering,
            [_parsed_pdf(section="1", rows=[_cims_row(student_number="S1", marks=80, grade="B")])],
            assigned_sections=[],
        )
        summary = result["comparison_summary_json"]
        self.assertEqual(summary["package_status"], PACKAGE_NOT_UPLOADED)
        self.assertIn("comparison_error", summary)

    def test_single_pdf_assigned_one_aligned_rows_matched(self):
        offering = self._offering_with_students(
            [
                {
                    "student_number": "99S92001",
                    "marks": {
                        "test1_mark": 12,
                        "mid_mark": 16,
                        "test2_mark": 12,
                        "final_exam_mark": 40,
                    },
                }
            ]
        )
        parsed = _parsed_pdf(
            section="1",
            rows=[_cims_row(student_number="99S92001", marks=80, grade="B")],
        )
        result = compare_cims_package_to_cga(offering, [parsed], assigned_sections=["1"])
        summary = result["comparison_summary_json"]
        self.assertEqual(summary["package_status"], PACKAGE_MATCHED)
        self.assertTrue(summary["can_submit_to_ac_head"])
        self.assertEqual(summary["matched_count"], 1)
        self.assertEqual(result["comparison_rows_json"][0]["status"], STATUS_MATCH)

    def test_partial_upload_two_assigned_sections(self):
        offering = self._offering_with_students(
            [
                {
                    "student_number": "S1",
                    "section": "1",
                    "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40},
                },
                {
                    "student_number": "S2",
                    "section": "2",
                    "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40},
                },
            ]
        )
        parsed = _parsed_pdf(section="1", rows=[_cims_row(student_number="S1", marks=70, grade="C+", section="1")])
        result = compare_cims_package_to_cga(offering, [parsed], assigned_sections=["1", "2"])
        summary = result["comparison_summary_json"]
        self.assertEqual(summary["package_status"], PACKAGE_PARTIALLY_UPLOADED)
        self.assertEqual(summary["missing_sections"], ["2"])
        self.assertFalse(summary["can_submit_to_ac_head"])
        statuses = {row["student_number"]: row["status"] for row in result["comparison_rows_json"]}
        self.assertEqual(statuses["S2"], STATUS_MISSING_IN_CIMS)

    def test_two_pdfs_both_sections_aligned_matched(self):
        offering = self._offering_with_students(
            [
                {
                    "student_number": "S1",
                    "section": "1",
                    "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40},
                },
                {
                    "student_number": "S2",
                    "section": "2",
                    "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40},
                },
            ]
        )
        parsed_pdfs = [
            _parsed_pdf(section="1", rows=[_cims_row(student_number="S1", marks=70, grade="C+", section="1")]),
            _parsed_pdf(section="2", rows=[_cims_row(student_number="S2", marks=70, grade="C+", section="2")]),
        ]
        result = compare_cims_package_to_cga(offering, parsed_pdfs, assigned_sections=["1", "2"])
        summary = result["comparison_summary_json"]
        self.assertEqual(summary["package_status"], PACKAGE_MATCHED)
        self.assertTrue(summary["can_submit_to_ac_head"])
        self.assertEqual(summary["matched_count"], 2)

    def test_wrong_section_for_handler(self):
        offering = self._offering_with_students(
            [{"student_number": "S1", "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}}]
        )
        parsed = _parsed_pdf(section="3", rows=[_cims_row(student_number="SX", marks=70, grade="C+", section="3")])
        result = compare_cims_package_to_cga(offering, [parsed], assigned_sections=["1", "2"])
        summary = result["comparison_summary_json"]
        self.assertEqual(summary["wrong_section_count"], 1)
        self.assertFalse(summary["can_submit_to_ac_head"])
        self.assertEqual(result["comparison_rows_json"][0]["status"], STATUS_WRONG_SECTION_FOR_HANDLER)

    def test_duplicate_row_across_pdfs(self):
        offering = self._offering_with_students(
            [{"student_number": "S1", "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}}]
        )
        row = _cims_row(student_number="S1", marks=70, grade="C+", section="1")
        parsed_pdfs = [
            _parsed_pdf(section="1", rows=[row]),
            _parsed_pdf(section="1", rows=[row]),
        ]
        result = compare_cims_package_to_cga(offering, parsed_pdfs, assigned_sections=["1"])
        summary = result["comparison_summary_json"]
        self.assertEqual(summary["duplicate_row_count"], 1)
        self.assertEqual(result["comparison_rows_json"][0]["status"], STATUS_DUPLICATE_CIMS_ROW)
        self.assertFalse(summary["can_submit_to_ac_head"])

    def test_mark_mismatch(self):
        offering = self._offering_with_students(
            [{"student_number": "S1", "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}}]
        )
        parsed = _parsed_pdf(section="1", rows=[_cims_row(student_number="S1", marks=69, grade="C", section="1")])
        result = compare_cims_package_to_cga(offering, [parsed], assigned_sections=["1"])
        self.assertEqual(result["comparison_rows_json"][0]["status"], STATUS_MARK_MISMATCH)
        self.assertEqual(result["comparison_summary_json"]["package_status"], PACKAGE_DIFFERENCES_FOUND)

    def test_grade_mismatch(self):
        offering = self._offering_with_students(
            [{"student_number": "S1", "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}}]
        )
        parsed = _parsed_pdf(section="1", rows=[_cims_row(student_number="S1", marks=70, grade="B", section="1")])
        result = compare_cims_package_to_cga(offering, [parsed], assigned_sections=["1"])
        self.assertEqual(result["comparison_rows_json"][0]["status"], STATUS_GRADE_MISMATCH)

    def test_blank_cims_mark(self):
        offering = self._offering_with_students(
            [{"student_number": "S1", "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}}]
        )
        parsed = _parsed_pdf(
            section="1",
            rows=[_cims_row(student_number="S1", marks=None, grade=None, section="1")],
        )
        result = compare_cims_package_to_cga(offering, [parsed], assigned_sections=["1"])
        self.assertEqual(result["comparison_rows_json"][0]["status"], STATUS_BLANK_CIMS_MARK)
        self.assertEqual(result["comparison_summary_json"]["blank_cims_mark_count"], 1)

    def test_missing_in_cga(self):
        offering = self._offering_with_students(
            [{"student_number": "S1", "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}}]
        )
        parsed = _parsed_pdf(section="1", rows=[_cims_row(student_number="UNKNOWN", marks=70, grade="C+", section="1")])
        result = compare_cims_package_to_cga(offering, [parsed], assigned_sections=["1"])
        statuses = {row["student_number"]: row["status"] for row in result["comparison_rows_json"]}
        self.assertEqual(statuses["UNKNOWN"], STATUS_MISSING_IN_CGA)
        self.assertEqual(statuses["S1"], STATUS_MISSING_IN_CIMS)

    def test_missing_in_cims(self):
        offering = self._offering_with_students(
            [{"student_number": "S1", "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}}]
        )
        parsed = _parsed_pdf(section="1", rows=[])
        result = compare_cims_package_to_cga(offering, [parsed], assigned_sections=["1"])
        self.assertEqual(result["comparison_rows_json"][0]["status"], STATUS_MISSING_IN_CIMS)
        self.assertEqual(result["comparison_summary_json"]["missing_in_cims_count"], 1)

    def test_result_mismatch_secondary(self):
        offering = self._offering_with_students(
            [{"student_number": "S1", "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}}]
        )
        parsed = _parsed_pdf(
            section="1",
            rows=[_cims_row(student_number="S1", marks=70, grade="C+", section="1", result="F")],
        )
        result = compare_cims_package_to_cga(offering, [parsed], assigned_sections=["1"])
        self.assertEqual(result["comparison_rows_json"][0]["status"], STATUS_RESULT_MISMATCH)

    def test_rounding_boundary_match_and_mismatch(self):
        offering_match = self._offering_with_students(
            [
                {
                    "student_number": "HALFUP",
                    "marks": {"test1_mark": 30.25, "mid_mark": 30.25, "test2_mark": 0, "final_exam_mark": 30},
                }
            ]
        )
        parsed_match = _parsed_pdf(
            section="1",
            rows=[_cims_row(student_number="HALFUP", marks=91, grade="A-", section="1")],
        )
        result_match = compare_cims_package_to_cga(offering_match, [parsed_match], assigned_sections=["1"])
        self.assertEqual(result_match["comparison_rows_json"][0]["status"], STATUS_MATCH)

        offering_mismatch = self._offering_with_students(
            [
                {
                    "student_number": "HALFDN",
                    "marks": {"test1_mark": 30.24, "mid_mark": 30.24, "test2_mark": 0, "final_exam_mark": 30.01},
                }
            ]
        )
        parsed_mismatch = _parsed_pdf(
            section="1",
            rows=[_cims_row(student_number="HALFDN", marks=91, grade="A-", section="1")],
        )
        result_mismatch = compare_cims_package_to_cga(offering_mismatch, [parsed_mismatch], assigned_sections=["1"])
        self.assertEqual(result_mismatch["comparison_rows_json"][0]["status"], STATUS_MARK_MISMATCH)

    def test_can_submit_only_when_matched(self):
        offering = self._offering_with_students(
            [{"student_number": "S1", "marks": {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}}]
        )
        bad = compare_cims_package_to_cga(
            offering,
            [_parsed_pdf(section="1", rows=[_cims_row(student_number="S1", marks=69, grade="C")])],
            assigned_sections=["1"],
        )
        self.assertFalse(bad["comparison_summary_json"]["can_submit_to_ac_head"])

        good = compare_cims_package_to_cga(
            offering,
            [_parsed_pdf(section="1", rows=[_cims_row(student_number="S1", marks=70, grade="C+")])],
            assigned_sections=["1"],
        )
        self.assertTrue(good["comparison_summary_json"]["can_submit_to_ac_head"])
