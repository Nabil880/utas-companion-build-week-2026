# Add office and extension to StaffProfile for CDP autofill

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0002_staffprofile"),
    ]

    operations = [
        migrations.AddField(
            model_name="staffprofile",
            name="office",
            field=models.CharField(blank=True, help_text="Room/office from config", max_length=128),
        ),
        migrations.AddField(
            model_name="staffprofile",
            name="extension",
            field=models.CharField(blank=True, help_text="Office extension from config", max_length=64),
        ),
    ]
