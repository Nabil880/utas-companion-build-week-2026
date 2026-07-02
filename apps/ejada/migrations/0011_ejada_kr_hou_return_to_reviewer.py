from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("ejada", "0010_ejadacycle_archive_remarks_ejadacycle_archived_at_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="ejadakeyresult",
            name="hou_returned_to_reviewer_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="hou_returned_to_reviewer_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ejada_hou_returned_krs_to_reviewer",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="hou_returned_to_reviewer_remarks",
            field=models.TextField(blank=True),
        ),
        migrations.AlterField(
            model_name="ejadakeyresult",
            name="status",
            field=models.CharField(
                choices=[
                    ("NOT_STARTED", "Not started"),
                    ("SYSTEM_EVIDENCE_FOUND", "System evidence found"),
                    ("EVIDENCE_REQUIRED", "Evidence required"),
                    ("SUBMITTED", "Submitted"),
                    ("RETURNED", "Returned"),
                    ("REVIEWED", "Reviewed"),
                    ("AWAITING_REVIEWER_REVISION", "Awaiting reviewer revision"),
                    ("HOU_APPROVED", "Head of Unit approved"),
                    ("NOT_APPLICABLE", "Not applicable"),
                ],
                default="NOT_STARTED",
                max_length=32,
            ),
        ),
    ]
