from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("final_results", "0009_offering_signature_images"),
    ]

    operations = [
        migrations.AddField(
            model_name="finalresultsoffering",
            name="fail_justification",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="finalresultsoffering",
            name="fail_percentage",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                help_text="Snapshot of fail rate vs course pass_grade when justifications were last saved.",
                max_digits=6,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="finalresultsoffering",
            name="grade_justification_updated_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="finalresultsoffering",
            name="grade_justification_updated_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="final_results_grade_justification_updates",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="finalresultsoffering",
            name="high_a_justification",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="finalresultsoffering",
            name="high_a_percentage",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                help_text="Snapshot of exact A (not A-) rate when justifications were last saved.",
                max_digits=6,
                null=True,
            ),
        ),
    ]
