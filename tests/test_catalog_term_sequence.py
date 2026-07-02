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

        self.assertEqual(by_number[66].term_label, "2025 Spring")
        self.assertEqual(by_number[67].term_label, "2025 Summer")
        self.assertEqual(by_number[68].term_label, "2025 Fall")
        self.assertEqual(by_number[69].term_label, "2026 Spring")
        self.assertEqual(by_number[70].term_label, "2026 Summer")
        self.assertEqual(by_number[71].term_label, "2026 Fall")
        self.assertEqual(by_number[72].term_label, "2027 Spring")

    def test_generator_moves_forward_in_utas_sequence(self):
        rows = generate_term_sequence(
            anchor_year=ANCHOR_YEAR,
            anchor_term_code=ANCHOR_TERM_CODE,
            anchor_semester_number=ANCHOR_SEMESTER_NUMBER,
            years_back=0,
            years_forward=2,
        )
        labels = [row.term_label for row in rows if row.semester_number >= 69][:6]
        self.assertEqual(
            labels,
            [
                "2026 Spring",
                "2026 Summer",
                "2026 Fall",
                "2027 Spring",
                "2027 Summer",
                "2027 Fall",
            ],
        )

    def test_generator_moves_backward_in_utas_sequence(self):
        rows = generate_term_sequence(
            anchor_year=ANCHOR_YEAR,
            anchor_term_code=ANCHOR_TERM_CODE,
            anchor_semester_number=ANCHOR_SEMESTER_NUMBER,
            years_back=2,
            years_forward=0,
        )
        by_number = {row.semester_number: row.term_label for row in rows}
        self.assertEqual(by_number[63], "2024 Spring")
        self.assertEqual(by_number[64], "2024 Summer")
        self.assertEqual(by_number[65], "2024 Fall")
        self.assertEqual(by_number[66], "2025 Spring")
        self.assertEqual(by_number[67], "2025 Summer")
        self.assertEqual(by_number[68], "2025 Fall")
        self.assertEqual(by_number[69], "2026 Spring")

    def test_seeded_rows_exist_in_database(self):
        self.assertTrue(
            AcademicTermSequence.objects.filter(semester_number=69, term_label="2026 Spring").exists()
        )
        self.assertTrue(
            AcademicTermSequence.objects.filter(semester_number=71, term_label="2026 Fall").exists()
        )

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
        existing = AcademicTermSequence.objects.get(semester_number=69)
        with self.assertRaises(IntegrityError):
            AcademicTermSequence.objects.create(
                term_label="2099 Summer",
                year=2099,
                term_code=AcademicTermSequence.TERM_SUMMER,
                semester_number=existing.semester_number,
                sort_order=999,
            )

    def test_term_label_is_unique(self):
        existing = AcademicTermSequence.objects.get(term_label="2026 Spring")
        with self.assertRaises(IntegrityError):
            AcademicTermSequence.objects.create(
                term_label=existing.term_label,
                year=2026,
                term_code=AcademicTermSequence.TERM_SPRING,
                semester_number=999,
                sort_order=999,
            )

    def test_year_and_term_code_pair_is_unique(self):
        with self.assertRaises(IntegrityError):
            AcademicTermSequence.objects.create(
                term_label="2026 Spring Duplicate",
                year=2026,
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
