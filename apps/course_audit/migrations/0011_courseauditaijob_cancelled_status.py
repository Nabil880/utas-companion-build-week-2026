from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("course_audit", "0010_courseauditaijob_pipeline_outputs_json"),
    ]

    operations = [
        migrations.AlterField(
            model_name="courseauditaijob",
            name="status",
            field=models.CharField(
                max_length=16,
                choices=[
                    ("QUEUED", "Queued"),
                    ("RUNNING", "Running"),
                    ("COMPLETED", "Completed"),
                    ("FAILED", "Failed"),
                    ("CANCELLED", "Cancelled"),
                ],
                default="QUEUED",
            ),
        ),
    ]
