"""Idempotently rebuild AcademicTermSequence from institutional term_sequence rules."""

from django.core.management.base import BaseCommand

from apps.catalog.models import AcademicTermSequence
from apps.catalog.term_sequence import generate_term_sequence


class Command(BaseCommand):
    help = (
        "Rebuild AcademicTermSequence rows from apps.catalog.term_sequence "
        "(Spring → Summer → Fall per calendar year; anchor Spring 2026 = 69)."
    )

    def handle(self, *args, **options):
        generated = generate_term_sequence()
        AcademicTermSequence.objects.all().delete()
        for row in generated:
            AcademicTermSequence.objects.create(
                term_label=row.term_label,
                year=row.year,
                term_code=row.term_code,
                semester_number=row.semester_number,
                sort_order=row.sort_order,
                is_active=True,
            )
        self.stdout.write(
            self.style.SUCCESS(
                f"Resynced {len(generated)} AcademicTermSequence rows "
                f"(semester {generated[0].semester_number}–{generated[-1].semester_number})."
            )
        )
