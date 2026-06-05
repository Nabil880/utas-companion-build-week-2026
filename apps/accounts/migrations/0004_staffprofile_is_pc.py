# Add is_pc to StaffProfile (Program Coordinator from config)

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0003_add_office_extension"),
    ]

    operations = [
        migrations.AddField(
            model_name="staffprofile",
            name="is_pc",
            field=models.BooleanField(default=False, help_text="Program Coordinator; from config is_pc"),
        ),
    ]
