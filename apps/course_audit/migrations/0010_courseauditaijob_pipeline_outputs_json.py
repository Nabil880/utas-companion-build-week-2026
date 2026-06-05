from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("course_audit", "0009_course_audit_ai_job"),
    ]

    operations = [
        migrations.AddField(
            model_name="courseauditaijob",
            name="pipeline_outputs_json",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
