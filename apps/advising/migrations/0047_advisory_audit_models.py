import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0046_advisingaijob"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AdvisoryAuditRun",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("scope_unit", models.CharField(blank=True, max_length=128)),
                ("scope_json", models.JSONField(blank=True, default=dict)),
                ("target_term_code", models.CharField(blank=True, max_length=16)),
                ("target_term_label", models.CharField(blank=True, max_length=64)),
                (
                    "status",
                    models.CharField(
                        choices=[("COMPLETED", "Completed"), ("FAILED", "Failed")],
                        default="COMPLETED",
                        max_length=16,
                    ),
                ),
                ("selected_advisor_ids", models.JSONField(blank=True, default=list)),
                ("summary_json", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="advisory_audit_runs",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
            },
        ),
        migrations.CreateModel(
            name="AdvisoryAuditAdvisorRow",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("selected", models.BooleanField(default=True)),
                ("has_pt_advisees", models.BooleanField(default=False)),
                ("advisee_count", models.PositiveIntegerField(default=0)),
                ("sample_size", models.PositiveSmallIntegerField(default=0)),
                (
                    "advisor",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="advisory_audit_advisor_rows",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "run",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="advisor_rows",
                        to="advising.advisoryauditrun",
                    ),
                ),
            ],
            options={
                "ordering": ["advisor__first_name", "advisor__last_name", "advisor__username", "id"],
            },
        ),
        migrations.AddConstraint(
            model_name="advisoryauditadvisorrow",
            constraint=models.UniqueConstraint(
                fields=("run", "advisor"),
                name="advisory_audit_unique_run_advisor",
            ),
        ),
        migrations.CreateModel(
            name="AdvisoryAuditSampleRow",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("student_id", models.CharField(max_length=32)),
                ("student_name", models.CharField(blank=True, max_length=255)),
                ("academic_level", models.CharField(blank=True, max_length=128)),
                ("specialization", models.CharField(blank=True, max_length=255)),
                ("checks_json", models.JSONField(blank=True, default=dict)),
                ("stratification_tags", models.JSONField(blank=True, default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "advisor_row",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="sample_rows",
                        to="advising.advisoryauditadvisorrow",
                    ),
                ),
                (
                    "profile",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="advisory_audit_samples",
                        to="advising.advisingstudentprofile",
                    ),
                ),
            ],
            options={
                "ordering": ["student_name", "student_id", "id"],
            },
        ),
    ]
