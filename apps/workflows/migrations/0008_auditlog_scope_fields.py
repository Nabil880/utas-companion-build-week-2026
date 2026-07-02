from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0007_workflowinstance_ejada"),
    ]

    operations = [
        migrations.AddField(
            model_name="auditlog",
            name="scope_branch",
            field=models.CharField(blank=True, db_index=True, default="", max_length=32),
        ),
        migrations.AddField(
            model_name="auditlog",
            name="scope_unit",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="auditlog",
            name="scope_department",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="auditlog",
            name="scope_course_code",
            field=models.CharField(blank=True, db_index=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="auditlog",
            name="scope_specialization",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
    ]
