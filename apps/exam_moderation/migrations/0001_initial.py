from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("catalog", "0001_initial"),
        ("artifacts", "0001_initial"),
        ("workflows", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="ExamModerationRequest",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "source_type",
                    models.CharField(
                        choices=[
                            ("COURSE_DB", "Course DB"),
                            ("CDP_UPLOAD", "CDP Upload"),
                            ("MANUAL", "Manual"),
                        ],
                        max_length=16,
                    ),
                ),
                ("semester", models.CharField(max_length=32)),
                ("academic_year", models.CharField(max_length=32)),
                ("unit", models.CharField(max_length=255)),
                ("course_code", models.CharField(max_length=32)),
                ("course_title", models.CharField(max_length=255)),
                ("nature_of_course", models.CharField(blank=True, max_length=255)),
                ("level", models.CharField(blank=True, max_length=64)),
                ("specialization", models.CharField(blank=True, max_length=128)),
                (
                    "template_used_for",
                    models.CharField(
                        choices=[("MID", "MID"), ("FINAL", "FINAL")], max_length=8
                    ),
                ),
                ("mid_sem_exam_marks", models.PositiveSmallIntegerField()),
                ("final_exam_marks", models.PositiveSmallIntegerField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("DRAFT", "Draft"),
                            ("SUBMITTED_TO_PROGRAM_COORDINATOR", "Submitted to Program Coordinator"),
                            ("MODERATOR_ASSIGNED", "Moderator Assigned"),
                            ("AWAITING_MAPPING_MATRIX", "Awaiting Mapping Matrix"),
                            ("RETURNED_FOR_REVISION", "Returned for Revision"),
                            ("APPROVED", "Approved"),
                            ("CANCELLED", "Cancelled"),
                        ],
                        default="DRAFT",
                        max_length=32,
                    ),
                ),
                ("submitted_at", models.DateTimeField(blank=True, null=True)),
                ("moderator_assigned_at", models.DateTimeField(blank=True, null=True)),
                ("returned_at", models.DateTimeField(blank=True, null=True)),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="exam_moderation_created",
                        to="auth.user",
                    ),
                ),
                (
                    "exam_paper_artifact",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="exam_moderation_exam_papers",
                        to="artifacts.artifact",
                    ),
                ),
                (
                    "moderator",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="exam_moderation_moderator",
                        to="auth.user",
                    ),
                ),
                (
                    "owner",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="exam_moderation_owned",
                        to="auth.user",
                    ),
                ),
                (
                    "program_coordinator",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="exam_moderation_pc",
                        to="auth.user",
                    ),
                ),
                (
                    "source_course",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="exam_moderation_requests",
                        to="catalog.course",
                    ),
                ),
                (
                    "source_document",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="exam_moderation_source_for",
                        to="artifacts.artifact",
                    ),
                ),
                (
                    "workflow",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="exam_moderation_requests",
                        to="workflows.workflowinstance",
                    ),
                ),
            ],
            options={
                "ordering": ["-updated_at"],
            },
        ),
        migrations.CreateModel(
            name="ExamModerationCLO",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("clo_no", models.CharField(max_length=32)),
                ("clo_text", models.TextField()),
                ("contact_hours", models.FloatField()),
                (
                    "included_for",
                    models.CharField(
                        choices=[
                            ("MID", "MID"),
                            ("FINAL", "FINAL"),
                            ("MID_AND_FINAL", "MID & FINAL"),
                        ],
                        max_length=16,
                    ),
                ),
                ("sort_order", models.PositiveSmallIntegerField(default=0)),
                ("mid_weightage_exact", models.FloatField(blank=True, null=True)),
                ("mid_marks_exact", models.FloatField(blank=True, null=True)),
                ("mid_marks_display", models.IntegerField(blank=True, null=True)),
                ("final_weightage_exact", models.FloatField(blank=True, null=True)),
                ("final_marks_exact", models.FloatField(blank=True, null=True)),
                ("final_marks_display", models.IntegerField(blank=True, null=True)),
                (
                    "request",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="clos",
                        to="exam_moderation.exammoderationrequest",
                    ),
                ),
            ],
            options={
                "ordering": ["sort_order", "id"],
            },
        ),
    ]

