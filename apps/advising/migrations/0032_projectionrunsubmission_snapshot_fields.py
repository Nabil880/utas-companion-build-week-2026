from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0031_projectionrunsubmission_activity_log_json"),
    ]

    operations = [
        migrations.AddField(
            model_name="projectionrunsubmission",
            name="snapshot_json",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="projectionrunsubmission",
            name="snapshot_refreshed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
