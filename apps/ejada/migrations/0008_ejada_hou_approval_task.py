# Generated manually for Ejada Phase 1F-A

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0007_workflowinstance_ejada"),
        ("ejada", "0007_ejada_kr_reviewer_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="ejadastaffplan",
            name="hou_approval_task",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ejada_hou_staff_plans",
                to="workflows.task",
            ),
        ),
    ]
