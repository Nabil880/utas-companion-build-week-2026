# Generated manually for Ejada Phase 1F-B

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("ejada", "0008_ejada_hou_approval_task"),
    ]

    operations = [
        migrations.AddField(
            model_name="ejadastaffplan",
            name="approved_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="ejadastaffplan",
            name="approved_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ejada_approved_staff_plans",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="ejadastaffplan",
            name="final_index_preview",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True),
        ),
        migrations.AddField(
            model_name="ejadastaffplan",
            name="final_index_snapshot_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="ejadastaffplan",
            name="hou_decision_remarks",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="ejadastaffplan",
            name="hou_return_remarks",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="ejadastaffplan",
            name="returned_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="ejadastaffplan",
            name="returned_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ejada_returned_staff_plans",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
