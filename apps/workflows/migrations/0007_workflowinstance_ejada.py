from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0006_workflowinstance_advisory_audit"),
    ]

    operations = [
        migrations.AlterField(
            model_name="workflowinstance",
            name="workflow_type",
            field=models.CharField(
                choices=[
                    ("CDP_APPROVAL", "CDP Approval"),
                    ("EXAM_MODERATION", "Exam Moderation"),
                    ("COURSE_AUDIT", "Course Auditing"),
                    ("FINAL_RESULTS", "Course Grade Analysis"),
                    ("FYP_TEMPLATE", "Final Year Projects"),
                    ("ADVISORY_AUDIT", "Advisory Audit"),
                    ("EJADA", "Ejada"),
                ],
                max_length=32,
            ),
        ),
    ]
