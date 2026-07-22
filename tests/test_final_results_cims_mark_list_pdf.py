"""CGA-CIMS-R7C1: CIMS Mark List PDF parser tests."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from django.test import TestCase

from apps.final_results.cims_mark_list_pdf import parse_cims_mark_list_pdf

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "final_results" / "cims_mark_list_build_week_demo.pdf"


class CimsMarkListPdfParserTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.fixture_bytes = FIXTURE_PATH.read_bytes()

    def test_parses_fictional_build_week_sample(self):
        parsed = parse_cims_mark_list_pdf(self.fixture_bytes)
        self.assertEqual(parsed["parse_method"], "table")
        self.assertIn("metadata", parsed)
        self.assertIn("rows", parsed)

    def test_extracts_section_one(self):
        parsed = parse_cims_mark_list_pdf(self.fixture_bytes)
        self.assertEqual(parsed["metadata"]["section"], "1")

    def test_extracts_course_code(self):
        parsed = parse_cims_mark_list_pdf(self.fixture_bytes)
        self.assertEqual(parsed["metadata"]["course_code"], "DEMO2202")

    def test_parses_twenty_rows(self):
        parsed = parse_cims_mark_list_pdf(self.fixture_bytes)
        self.assertEqual(len(parsed["rows"]), 20)

    def test_handles_wrapped_names(self):
        parsed = parse_cims_mark_list_pdf(self.fixture_bytes)
        first = parsed["rows"][0]
        self.assertIn("DEMO STUDENT 01", first["student_name"])
        self.assertNotIn("\n", first["student_name"])

    def test_handles_blank_marks_row(self):
        parsed = parse_cims_mark_list_pdf(self.fixture_bytes)
        blank_row = parsed["rows"][8]
        self.assertEqual(blank_row["sno"], "9")
        self.assertIsNone(blank_row["marks"])
        self.assertIsNone(blank_row["result"])
        self.assertIsNone(blank_row["grade"])

    def test_normalizes_polluted_student_number(self):
        parsed = parse_cims_mark_list_pdf(self.fixture_bytes)
        polluted = parsed["rows"][18]
        self.assertEqual(polluted["student_number"], "DEMO-STU-019")

    def test_each_row_includes_required_fields(self):
        parsed = parse_cims_mark_list_pdf(self.fixture_bytes)
        row = parsed["rows"][0]
        for key in (
            "section",
            "sno",
            "student_number",
            "student_name",
            "department_name",
            "marks",
            "result",
            "grade",
            "remarks",
        ):
            self.assertIn(key, row)
        self.assertEqual(row["section"], "1")
        self.assertIsInstance(row["marks"], Decimal)

    def test_invalid_pdf_raises_value_error(self):
        with self.assertRaises(ValueError):
            parse_cims_mark_list_pdf(b"not-a-pdf")

    def test_empty_pdf_raises_value_error(self):
        with self.assertRaises(ValueError):
            parse_cims_mark_list_pdf(b"")
