import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0007_workflowinstance_ejada"),
        ("ejada", "0004_ejadakeyresult_selected_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="ejadacycle",
            name="workflow",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ejada_cycles",
                to="workflows.workflowinstance",
            ),
        ),
        migrations.AddField(
            model_name="ejadastaffplan",
            name="confirmation_task",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ejada_staff_plans",
                to="workflows.task",
            ),
        ),
    ]
