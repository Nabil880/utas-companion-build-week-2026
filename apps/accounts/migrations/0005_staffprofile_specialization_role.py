# Add specialization and role to StaffProfile (replaces is_pc for app logic)

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0004_staffprofile_is_pc"),
    ]

    operations = [
        migrations.AddField(
            model_name="staffprofile",
            name="specialization",
            field=models.CharField(blank=True, help_text="e.g. Computer Engineering; used for PC audit scope", max_length=128),
        ),
        migrations.AddField(
            model_name="staffprofile",
            name="role",
            field=models.ForeignKey(
                blank=True,
                help_text="Program Coordinator, Head of Unit, etc.; used for audit dashboard and permissions",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="staff_profiles",
                to="accounts.role",
            ),
        ),
    ]
