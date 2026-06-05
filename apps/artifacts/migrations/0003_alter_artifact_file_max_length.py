from django.db import migrations, models

import apps.artifacts.models


class Migration(migrations.Migration):

    dependencies = [
        ("artifacts", "0002_alter_artifact_file"),
    ]

    operations = [
        migrations.AlterField(
            model_name="artifact",
            name="file",
            field=models.FileField(max_length=512, upload_to=apps.artifacts.models.artifact_upload_to),
        ),
    ]
