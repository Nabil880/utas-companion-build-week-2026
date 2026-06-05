from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0048_advisory_audit_advisor_row_comments"),
        ("workflows", "0006_workflowinstance_advisory_audit"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="advisoryauditrun",
            name="workflow",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="advisory_audit_runs",
                to="workflows.workflowinstance",
            ),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="related_task",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="advisory_audit_advisor_rows",
                to="workflows.task",
            ),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="sent_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="advisory_audit_rows_sent",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="sent_to_advisor_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="status",
            field=models.CharField(
                choices=[
                    ("REVIEW_READY", "Review ready"),
                    ("SENT_TO_ADVISOR", "Sent to advisor"),
                    ("ADVISOR_SIGNED", "Advisor signed"),
                    ("COMPLETED", "Completed"),
                ],
                default="REVIEW_READY",
                max_length=24,
            ),
        ),
    ]
