from django.db import migrations, models


LEVELS = ("BTECH_B", "BTECH_A", "ADVANCED_DIPLOMA", "DIPLOMA")


def expand_panel_members_to_all_levels(apps, schema_editor):
    FYPTemplatePanelMember = apps.get_model("final_year_projects", "FYPTemplatePanelMember")
    seen: set[tuple[int, int]] = set()
    for row in FYPTemplatePanelMember.objects.all().iterator():
        key = (row.template_id, row.user_id)
        if key in seen:
            continue
        seen.add(key)
        for level in LEVELS:
            FYPTemplatePanelMember.objects.get_or_create(
                template_id=row.template_id,
                level=level,
                user_id=row.user_id,
            )


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("final_year_projects", "0004_phase4_students_hou_package"),
    ]

    operations = [
        migrations.AlterUniqueTogether(
            name="fyptemplatepanelmember",
            unique_together=set(),
        ),
        migrations.AddField(
            model_name="fyptemplatepanelmember",
            name="level",
            field=models.CharField(
                choices=[
                    ("BTECH_B", "B.Tech.B"),
                    ("BTECH_A", "B.Tech.A"),
                    ("ADVANCED_DIPLOMA", "Advanced Diploma"),
                    ("DIPLOMA", "Diploma"),
                ],
                default="BTECH_B",
                max_length=32,
            ),
            preserve_default=False,
        ),
        migrations.RunPython(expand_panel_members_to_all_levels, migrations.RunPython.noop),
        migrations.AlterUniqueTogether(
            name="fyptemplatepanelmember",
            unique_together={("template", "level", "user")},
        ),
    ]
