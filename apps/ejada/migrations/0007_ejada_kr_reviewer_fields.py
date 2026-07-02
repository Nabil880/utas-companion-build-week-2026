# Generated manually for Ejada Phase 1E-B

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0007_workflowinstance_ejada"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("ejada", "0006_ejadaevidence"),
    ]

    operations = [
        migrations.AddField(
            model_name="ejadakeyresult",
            name="return_remarks",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="returned_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="review_task",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ejada_key_result_reviews",
                to="workflows.task",
            ),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="reviewed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="reviewed_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ejada_reviewed_key_results",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="reviewer_assignment_status",
            field=models.CharField(
                choices=[
                    ("UNASSIGNED", "Unassigned"),
                    ("ASSIGNED", "Assigned"),
                    ("REVIEWED", "Reviewed"),
                    ("RETURNED", "Returned"),
                ],
                default="UNASSIGNED",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="reviewer_remarks",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="reviewer_user",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ejada_reviewer_key_results",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
