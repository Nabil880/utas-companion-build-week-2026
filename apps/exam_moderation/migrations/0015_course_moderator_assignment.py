from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("exam_moderation", "0014_exam_moderation_completed_vs_approved"),
    ]

    operations = [
        migrations.CreateModel(
            name="ExamModerationCourseModeratorAssignment",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("assigned_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "assigned_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="exam_moderation_course_assignments_made",
                        to="auth.user",
                    ),
                ),
                (
                    "moderator",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="exam_moderation_course_assignments_as_moderator",
                        to="auth.user",
                    ),
                ),
                (
                    "course",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="exam_moderation_moderator_assignment",
                        to="catalog.course",
                    ),
                ),
            ],
            options={
                "ordering": ["course__code"],
            },
        ),
    ]

