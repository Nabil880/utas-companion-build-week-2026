from django.db import migrations

from apps.catalog.term_sequence import generate_term_sequence


def seed_academic_term_sequence(apps, schema_editor):
    AcademicTermSequence = apps.get_model("catalog", "AcademicTermSequence")
    for row in generate_term_sequence():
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


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0004_academictermsequence"),
    ]

    operations = [
        migrations.RunPython(seed_academic_term_sequence, migrations.RunPython.noop),
    ]
