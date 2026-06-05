from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0007_remove_staffprofile_is_pc"),
    ]

    operations = [
        migrations.AddField(
            model_name="staffprofile",
            name="department",
            field=models.CharField(
                max_length=255,
                blank=True,
                help_text="e.g. Department of Engineering & Technology",
            ),
        ),
    ]

