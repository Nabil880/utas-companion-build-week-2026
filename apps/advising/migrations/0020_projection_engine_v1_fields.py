# Generated manually for projection engine v1

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0019_reseed_prerequisite_coreg_rules"),
    ]

    operations = [
        migrations.AddField(
            model_name="projectionsettings",
            name="max_recommended_courses_per_student",
            field=models.PositiveSmallIntegerField(default=8),
        ),
        migrations.AddField(
            model_name="projectionsettings",
            name="include_failed_repeats_first",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="projectionsettings",
            name="include_mixed_level_if_allowed",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="projectionsettings",
            name="enforce_term_offering_if_known",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="projectionrun",
            name="engine_config_json",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="studentprojection",
            name="recommendation_status",
            field=models.CharField(blank=True, default="", max_length=32),
        ),
        migrations.AddField(
            model_name="studentprojection",
            name="recommendation_reasoning",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="studentprojection",
            name="rule_flags_json",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="studentprojection",
            name="engine_payload_json",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="studentprojectionitem",
            name="metadata_json",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
