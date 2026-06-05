from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0032_projectionrunsubmission_snapshot_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="registrarprojectionrequest",
            name="scope_level",
            field=models.CharField(choices=[("UNIT", "Unit"), ("DEPARTMENT", "Department")], default="UNIT", max_length=16),
        ),
        migrations.AddField(
            model_name="registrarprojectionrequest",
            name="target_department",
            field=models.CharField(blank=True, max_length=128),
        ),
    ]
