from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("advising", "0035_rules_first_curriculum_type_and_level_choices"),
    ]

    operations = [
        migrations.AddField(
            model_name="curriculumplancourse",
            name="credit_hours",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="curriculumplancourse",
            name="prerequisite_code",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="curriculumplancourse",
            name="corequisite_code",
            field=models.CharField(blank=True, max_length=255),
        ),
    ]
