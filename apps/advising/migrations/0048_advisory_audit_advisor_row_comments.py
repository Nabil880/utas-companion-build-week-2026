from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0047_advisory_audit_models"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="system_auditor_comments",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="registrar_auditor_comments",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="final_auditor_comments",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="comments_updated_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="comments_updated_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="advisory_audit_comment_updates",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
