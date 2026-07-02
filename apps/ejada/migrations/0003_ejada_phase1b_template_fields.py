# Generated manually for Ejada Phase 1B template field updates

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("ejada", "0002_ejadakeyresulttemplate_ejadaobjective_and_more"),
    ]

    operations = [
        migrations.RenameField(
            model_name="ejadaobjectivetemplate",
            old_name="weight",
            new_name="intended_weight",
        ),
        migrations.AddField(
            model_name="ejadaobjectivetemplate",
            name="active",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="ejadaobjectivetemplate",
            name="required_selected_weight",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=6),
        ),
        migrations.AddField(
            model_name="ejadaobjectivetemplate",
            name="selection_mode",
            field=models.CharField(
                choices=[("FIXED", "Fixed"), ("OPTIONAL_POOL", "Optional pool")],
                default="FIXED",
                max_length=16,
            ),
        ),
        migrations.RenameField(
            model_name="ejadaobjective",
            old_name="weight",
            new_name="intended_weight",
        ),
        migrations.AddField(
            model_name="ejadaobjective",
            name="required_selected_weight",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=6),
        ),
        migrations.AddField(
            model_name="ejadaobjective",
            name="selection_mode",
            field=models.CharField(
                choices=[("FIXED", "Fixed"), ("OPTIONAL_POOL", "Optional pool")],
                default="FIXED",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="ejadakeyresulttemplate",
            name="contributes_to_optional_pool",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="ejadakeyresulttemplate",
            name="is_optional",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="contributes_to_optional_pool",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="ejadakeyresult",
            name="is_optional",
            field=models.BooleanField(default=False),
        ),
    ]
