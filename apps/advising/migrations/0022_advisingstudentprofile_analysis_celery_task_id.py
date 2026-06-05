from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0021_probation_two_rows_repeat_withdrawal_field"),
    ]

    operations = [
        migrations.AddField(
            model_name="advisingstudentprofile",
            name="analysis_celery_task_id",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
    ]
