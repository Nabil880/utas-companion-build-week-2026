import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0028_student_registration_session_slots"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="RegistrarProjectionRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=255)),
                ("target_academic_year", models.CharField(blank=True, max_length=32)),
                (
                    "target_term_label",
                    models.CharField(
                        choices=[("ANY", "All terms"), ("FALL", "Fall"), ("SPRING", "Spring"), ("SUMMER", "Summer")],
                        default="ANY",
                        max_length=16,
                    ),
                ),
                ("target_unit", models.CharField(blank=True, max_length=128)),
                ("due_date", models.DateField(blank=True, null=True)),
                ("note", models.TextField(blank=True)),
                ("status", models.CharField(choices=[("OPEN", "Open"), ("CLOSED", "Closed"), ("ARCHIVED", "Archived")], default="OPEN", max_length=16)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="created_projection_requests",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
            },
        ),
        migrations.CreateModel(
            name="ProjectionRunSubmission",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("status", models.CharField(choices=[("SUBMITTED", "Submitted"), ("RETURNED", "Returned"), ("ACCEPTED", "Accepted")], default="SUBMITTED", max_length=16)),
                ("submitted_at", models.DateTimeField(auto_now_add=True)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("return_note", models.TextField(blank=True)),
                (
                    "advisor",
                    models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="projection_run_submissions", to=settings.AUTH_USER_MODEL),
                ),
                (
                    "projection_run",
                    models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="submissions", to="advising.projectionrun"),
                ),
                (
                    "request",
                    models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="submissions", to="advising.registrarprojectionrequest"),
                ),
                (
                    "reviewed_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="reviewed_projection_run_submissions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-submitted_at", "-id"],
            },
        ),
        migrations.AddConstraint(
            model_name="projectionrunsubmission",
            constraint=models.UniqueConstraint(fields=("request", "advisor"), name="advising_projection_submission_unique_request_advisor"),
        ),
        migrations.AddConstraint(
            model_name="projectionrunsubmission",
            constraint=models.UniqueConstraint(fields=("request", "projection_run"), name="advising_projection_submission_unique_request_run"),
        ),
    ]
