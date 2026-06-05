# Data repair: align course_type_name on active 2026 plans with Python canonical tables.

from django.db import migrations


def forwards(apps, schema_editor):
    from apps.advising.curriculum_course_type_integrity import (
        TARGET_2026_SPECIALIZATIONS,
        repair_curriculum_plan_course_types_from_canonical,
    )
    from apps.advising.models import CurriculumPlan

    for spec in TARGET_2026_SPECIALIZATIONS:
        plan = (
            CurriculumPlan.objects.filter(specialization=spec, curriculum_version="2026", active=True)
            .order_by("-updated_at")
            .first()
        )
        if plan:
            repair_curriculum_plan_course_types_from_canonical(plan, dry_run=False)


def backwards(apps, schema_editor):
    # Forward-only data alignment.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0043_electrical_engineering_canonical_apply"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
