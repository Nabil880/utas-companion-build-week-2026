from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0049_advisory_audit_signoff_workflow"),
        ("artifacts", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="advisor_signature_artifact",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="artifacts.artifact",
            ),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="advisor_signed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="advisor_signed_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="signed_docx_artifact",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="artifacts.artifact",
            ),
        ),
        migrations.AddField(
            model_name="advisoryauditadvisorrow",
            name="signed_docx_generated_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
