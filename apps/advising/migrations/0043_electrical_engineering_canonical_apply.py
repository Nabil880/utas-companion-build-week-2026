from __future__ import annotations

from django.db import migrations


def forwards(apps, schema_editor):
    from apps.advising.electrical_engineering_canonical_apply import apply_electrical_engineering_canonical_patch

    apply_electrical_engineering_canonical_patch(active_only=True)


def backwards(apps, schema_editor):
    return


class Migration(migrations.Migration):
    dependencies = [
        ("advising", "0042_electronics_communication_engineering_full_credit_snapshot"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
