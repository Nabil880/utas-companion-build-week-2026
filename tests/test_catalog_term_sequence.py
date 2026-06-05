from django.db import IntegrityError
from django.test import TestCase

from apps.catalog.models import AcademicTermSequence
from apps.catalog.term_sequence import (
    ANCHOR_SEMESTER_NUMBER,
    ANCHOR_TERM_CODE,
    ANCHOR_YEAR,
    generate_term_sequence,
    normalize_term_label,
    resolve_term_row,
)


class AcademicTermSequenceTests(TestCase):
    def test_generator_contains_required_anchor_mappings(self):
        rows = generate_term_sequence()
        by_number = {row.semester_number: row for row in rows}

        self.assertEqual(by_number[56].term_label, "2021 Fall")
        self.assertEqual(by_number[57].term_label, "2021 Spring")
        self.assertEqual(by_number[58].term_label, "2021 Summer")
        self.assertEqual(by_number[59].term_label, "2022 Fall")
        self.assertEqual(by_number[69].term_label, "2025 Spring")
        self.assertEqual(by_number[70].term_label, "2025 Summer")
        self.assertEqual(by_number[71].term_label, "2026 Fall")

    def test_generator_moves_forward_in_utas_sequence(self):
        rows = generate_term_sequence(anchor_year=2021, anchor_term_code="SUMMER", anchor_semester_number=58, years_back=0, years_forward=2)
        labels = [row.term_label for row in rows if row.semester_number >= 58][:5]
        self.assertEqual(
            labels,
            ["2021 Summer", "2022 Fall", "2022 Spring", "2022 Summer", "2023 Fall"],
        )

    def test_generator_moves_backward_in_utas_sequence(self):
        rows = generate_term_sequence(anchor_year=2021, anchor_term_code="SUMMER", anchor_semester_number=58, years_back=2, years_forward=0)
        by_number = {row.semester_number: row.term_label for row in rows}
        self.assertEqual(by_number[52], "2019 Summer")
        self.assertEqual(by_number[53], "2020 Fall")
        self.assertEqual(by_number[54], "2020 Spring")
        self.assertEqual(by_number[55], "2020 Summer")
        self.assertEqual(by_number[56], "2021 Fall")
        self.assertEqual(by_number[57], "2021 Spring")

    def test_seeded_rows_exist_in_database(self):
        self.assertTrue(AcademicTermSequence.objects.filter(semester_number=56, term_label="2021 Fall").exists())
        self.assertTrue(AcademicTermSequence.objects.filter(semester_number=58, term_label="2021 Summer").exists())
        self.assertTrue(AcademicTermSequence.objects.filter(semester_number=69, term_label="2025 Spring").exists())
        self.assertTrue(AcademicTermSequence.objects.filter(semester_number=71, term_label="2026 Fall").exists())

    def test_seed_population_is_idempotent_by_semester_number(self):
        original_count = AcademicTermSequence.objects.count()
        for row in generate_term_sequence(
            anchor_year=ANCHOR_YEAR,
            anchor_term_code=ANCHOR_TERM_CODE,
            anchor_semester_number=ANCHOR_SEMESTER_NUMBER,
        ):
            AcademicTermSequence.objects.update_or_create(
                semester_number=row.semester_number,
                defaults={
                    "term_label": row.term_label,
                    "year": row.year,
                    "term_code": row.term_code,
                    "sort_order": row.sort_order,
                    "is_active": True,
                },
            )
        self.assertEqual(AcademicTermSequence.objects.count(), original_count)

    def test_semester_number_is_unique(self):
        existing = AcademicTermSequence.objects.get(semester_number=58)
        with self.assertRaises(IntegrityError):
            AcademicTermSequence.objects.create(
                term_label="2099 Summer",
                year=2099,
                term_code=AcademicTermSequence.TERM_SUMMER,
                semester_number=existing.semester_number,
                sort_order=999,
            )

    def test_term_label_is_unique(self):
        existing = AcademicTermSequence.objects.get(term_label="2025 Spring")
        with self.assertRaises(IntegrityError):
            AcademicTermSequence.objects.create(
                term_label=existing.term_label,
                year=2025,
                term_code=AcademicTermSequence.TERM_SPRING,
                semester_number=999,
                sort_order=999,
            )

    def test_year_and_term_code_pair_is_unique(self):
        with self.assertRaises(IntegrityError):
            AcademicTermSequence.objects.create(
                term_label="2025 Spring Duplicate",
                year=2025,
                term_code=AcademicTermSequence.TERM_SPRING,
                semester_number=1001,
                sort_order=1001,
            )

    def test_normalize_legacy_academic_year_line_maps_semester_one_to_fall(self):
        """Transcript PDFs use «2025 - 2026( Semester 1 )»; that is 2025 Fall in the catalog."""
        for raw in (
            "2025 - 2026( Semester 1 )",
            "2025 - 2026 ( Semester 1 )",
            "2025\u20132026( Semester 1 )",
        ):
            self.assertEqual(normalize_term_label(raw), "2025 Fall", msg=raw)
            self.assertIsNotNone(resolve_term_row(raw), msg=raw)

    def test_normalize_legacy_semester_two_to_spring(self):
        self.assertEqual(normalize_term_label("2025 - 2026( Semester 2 )"), "2025 Spring")
