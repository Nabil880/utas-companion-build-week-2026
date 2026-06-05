from __future__ import annotations

from django.db import migrations


def forwards(apps, schema_editor):
    from apps.advising.electronics_communication_engineering_canonical_apply import (
        apply_electronics_communication_engineering_canonical_patch,
    )

    apply_electronics_communication_engineering_canonical_patch(active_only=True)


def backwards(apps, schema_editor):
    return


class Migration(migrations.Migration):
    dependencies = [
        ("advising", "0041_reapply_dfy_canonical_credits_prereqs"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
