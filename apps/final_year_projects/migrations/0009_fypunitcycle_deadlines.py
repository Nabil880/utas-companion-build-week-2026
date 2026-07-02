# Generated for FYP C2.4 — cycle-level deadline fields

from django.db import migrations, models


def backfill_cycle_deadlines_from_children(apps, schema_editor):
    FYPUnitCycle = apps.get_model("final_year_projects", "FYPUnitCycle")
    FYPTemplate = apps.get_model("final_year_projects", "FYPTemplate")
    for cycle in FYPUnitCycle.objects.all().iterator():
        children = FYPTemplate.objects.filter(unit_cycle_id=cycle.pk)
        if not children.exists():
            continue
        proposal_dates = [
            d
            for d in children.exclude(proposal_deadline__isnull=True).values_list(
                "proposal_deadline", flat=True
            )
            if d is not None
        ]
        hou_dates = [
            d
            for d in children.exclude(hou_review_deadline__isnull=True).values_list(
                "hou_review_deadline", flat=True
            )
            if d is not None
        ]
        updates = {}
        if proposal_dates:
            updates["proposal_deadline"] = max(proposal_dates)
        if hou_dates:
            updates["hou_review_deadline"] = max(hou_dates)
        if updates:
            FYPUnitCycle.objects.filter(pk=cycle.pk).update(**updates)


class Migration(migrations.Migration):

    dependencies = [
        ("final_year_projects", "0008_fypunitcycle_fyptemplate_unit_cycle_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="fypunitcycle",
            name="proposal_deadline",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="fypunitcycle",
            name="hou_review_deadline",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.RunPython(
            backfill_cycle_deadlines_from_children,
            migrations.RunPython.noop,
        ),
    ]
