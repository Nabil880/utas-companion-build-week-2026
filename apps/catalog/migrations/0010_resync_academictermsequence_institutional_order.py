"""Resync AcademicTermSequence to Spring → Summer → Fall institutional numbering."""

from django.db import migrations

from apps.catalog.term_sequence import generate_term_sequence


def resync_academic_term_sequence(apps, schema_editor):
    AcademicTermSequence = apps.get_model("catalog", "AcademicTermSequence")
    AcademicTermSequence.objects.all().delete()
    for row in generate_term_sequence():
        AcademicTermSequence.objects.create(
            term_label=row.term_label,
            year=row.year,
            term_code=row.term_code,
            semester_number=row.semester_number,
            sort_order=row.sort_order,
            is_active=True,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0009_academictermsequence_term_dates"),
    ]

    operations = [
        migrations.RunPython(resync_academic_term_sequence, migrations.RunPython.noop),
    ]
