# Generated manually for CA admin deletion (soft delete)

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("course_audit", "0011_courseauditaijob_cancelled_status"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="courseauditrequest",
            name="deletion_reason",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="courseauditrequest",
            name="deleted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="courseauditrequest",
            name="deleted_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="course_audit_requests_deleted",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="courseauditrequest",
            name="is_deleted",
            field=models.BooleanField(db_index=True, default=False),
        ),
    ]
