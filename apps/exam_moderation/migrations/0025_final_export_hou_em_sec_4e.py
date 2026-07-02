# Generated manually for EM-SEC-4E

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("exam_moderation", "0024_final_export_em_sec_4c"),
    ]

    operations = [
        migrations.AddField(
            model_name="exammoderationrequest",
            name="final_export_hou_downloaded_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="exammoderationrequest",
            name="final_export_hou_downloaded_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="exammoderationrequest",
            name="final_export_lecturer_downloaded_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="exammoderationrequest",
            name="final_export_lecturer_downloaded_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="exammoderationrequest",
            name="final_export_available_until",
            field=models.DateTimeField(
                blank=True,
                help_text="Final package download window (24h after PC approval) for lecturer and HoU.",
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="exammoderationrequest",
            name="final_export_downloaded_at",
            field=models.DateTimeField(
                blank=True,
                help_text="First final package download timestamp (any actor).",
                null=True,
            ),
        ),
    ]
