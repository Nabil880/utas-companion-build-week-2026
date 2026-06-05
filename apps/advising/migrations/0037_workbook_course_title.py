from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("advising", "0036_curriculum_plan_course_workbook_snapshot_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="curriculumplancourse",
            name="workbook_course_title",
            field=models.CharField(
                blank=True,
                help_text="Exact workbook title for this curriculum row; overrides catalog title on the Curriculum Board when set.",
                max_length=255,
            ),
        ),
    ]
