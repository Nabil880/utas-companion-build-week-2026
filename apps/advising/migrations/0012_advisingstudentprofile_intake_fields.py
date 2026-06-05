from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0011_advisingaioutput"),
    ]

    operations = [
        migrations.AddField(
            model_name="advisingstudentprofile",
            name="dept_entry_sem_number",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="advisingstudentprofile",
            name="dept_entry_term_label",
            field=models.CharField(blank=True, max_length=32),
        ),
        migrations.AddField(
            model_name="advisingstudentprofile",
            name="intake_classification_basis",
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AddField(
            model_name="advisingstudentprofile",
            name="intake_regime",
            field=models.CharField(blank=True, max_length=8),
        ),
    ]
