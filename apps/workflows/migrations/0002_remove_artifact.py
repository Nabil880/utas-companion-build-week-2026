# Generated manually to remove old Artifact model
# This migration removes the old Artifact model from workflows app
# The new Artifact model is in apps.artifacts

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('workflows', '0001_initial'),
        ('artifacts', '0001_initial'),  # Ensure new Artifact exists first
    ]

    operations = [
        migrations.DeleteModel(
            name='Artifact',
        ),
    ]
