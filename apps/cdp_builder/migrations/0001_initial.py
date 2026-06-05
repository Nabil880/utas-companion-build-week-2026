# Generated manually for CDP Builder Phase 1

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("artifacts", "0001_initial"),
        ("workflows", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CDPDocument",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("course_code", models.CharField(max_length=32)),
                ("course_title", models.CharField(max_length=255)),
                ("semester", models.CharField(max_length=32)),
                ("academic_year", models.CharField(max_length=32)),
                ("status", models.CharField(choices=[("DRAFT", "Draft"), ("IN_SIGNOFF", "In Sign-off"), ("SUBMITTED", "Submitted"), ("APPROVED", "Approved")], default="DRAFT", max_length=16)),
                ("data", models.JSONField(blank=True, default=dict)),
                ("revision", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("owner", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="cdp_documents", to=settings.AUTH_USER_MODEL)),
                ("workflow", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="cdp_documents", to="workflows.workflowinstance")),
            ],
            options={
                "ordering": ["-updated_at"],
            },
        ),
        migrations.CreateModel(
            name="CDPSignOff",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("signoff_key", models.CharField(max_length=64)),
                ("status", models.CharField(choices=[("PENDING", "Pending"), ("SIGNED", "Signed"), ("STALE", "Stale")], default="PENDING", max_length=16)),
                ("signed_at", models.DateTimeField(blank=True, null=True)),
                ("revision_at_sign", models.PositiveIntegerField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("assigned_to", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="cdp_signoffs", to=settings.AUTH_USER_MODEL)),
                ("cdp_document", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="signoffs", to="cdp_builder.cdpdocument")),
                ("related_task", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="cdp_signoff", to="workflows.task")),
                ("signature_artifact", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="cdp_signoffs", to="artifacts.artifact")),
                ("signed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="cdp_signoffs_completed", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["signoff_key"],
                "unique_together": {("cdp_document", "signoff_key")},
            },
        ),
    ]
