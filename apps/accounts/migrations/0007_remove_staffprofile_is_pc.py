# Remove is_pc; use StaffProfile.role instead (split from 0006 to avoid PostgreSQL pending trigger error)

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0006_remove_staffprofile_is_pc"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="staffprofile",
            name="is_pc",
        ),
    ]
