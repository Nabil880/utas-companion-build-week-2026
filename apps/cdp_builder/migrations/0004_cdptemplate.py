from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0001_initial"),
        ("cdp_builder", "0003_cdpaiapprovalreview"),
    ]

    operations = [
        migrations.CreateModel(
            name="CDPTemplate",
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
                ("title", models.CharField(blank=True, max_length=255)),
                (
                    "revision_label",
                    models.CharField(
                        blank=True,
                        help_text="Optional, e.g. Sem 68 / Revision 1",
                        max_length=64,
                    ),
                ),
                ("data", models.JSONField(blank=True, default=dict)),
                (
                    "source",
                    models.CharField(
                        default="DOCX",
                        help_text="How this template was created (DOCX/manual)",
                        max_length=32,
                    ),
                ),
                ("active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "course",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="cdp_template",
                        to="catalog.course",
                    ),
                ),
            ],
            options={
                "ordering": ["course__code"],
            },
        ),
    ]

