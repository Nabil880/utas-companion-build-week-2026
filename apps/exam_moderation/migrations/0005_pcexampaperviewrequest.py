# Generated manually for PC exam paper view workflow

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("exam_moderation", "0004_exam_moderation_tos_prepared_signature"),
    ]

    operations = [
        migrations.CreateModel(
            name="PcExamPaperViewRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("status", models.CharField(
                    choices=[
                        ("PENDING", "Pending"),
                        ("APPROVED", "Approved"),
                        ("REJECTED", "Rejected"),
                        ("REVOKED", "Revoked"),
                    ],
                    default="PENDING",
                    max_length=16,
                )),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                (
                    "access_expires_at",
                    models.DateTimeField(
                        blank=True,
                        help_text="Set when approved; viewing allowed until this time (server-side).",
                        null=True,
                    ),
                ),
                (
                    "decided_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="pc_exam_paper_view_decisions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "exam_moderation_request",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="pc_exam_paper_view_requests",
                        to="exam_moderation.exammoderationrequest",
                    ),
                ),
                (
                    "requested_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="pc_exam_paper_view_requests_made",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
            },
        ),
        migrations.AddIndex(
            model_name="pcexampaperviewrequest",
            index=models.Index(fields=["exam_moderation_request", "status"], name="em_pc_view_req_status_idx"),
        ),
    ]
