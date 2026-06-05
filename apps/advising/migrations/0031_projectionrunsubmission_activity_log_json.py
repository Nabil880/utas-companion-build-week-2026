from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0030_alter_studentprojectionitem_source_bucket"),
    ]

    operations = [
        migrations.AddField(
            model_name="projectionrunsubmission",
            name="activity_log_json",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
