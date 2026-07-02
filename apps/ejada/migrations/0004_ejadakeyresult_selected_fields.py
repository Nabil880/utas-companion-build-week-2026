# Ejada Phase 1C — staff KR selection fields

from django.db import migrations, models


def backfill_fixed_kr_selection(apps, schema_editor):
    EjadaKeyResult = apps.get_model("ejada", "EjadaKeyResult")
    EjadaKeyResult.objects.filter(contributes_to_optional_pool=False).update(selected_by_staff=True)


class Migration(migrations.Migration):

    dependencies = [
        ("ejada", "0003_ejada_phase1b_template_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="ejadakeyresult",
            name="selected_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="selected_by_staff",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(backfill_fixed_kr_selection, migrations.RunPython.noop),
    ]
