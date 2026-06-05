# Generated manually: secure storage version 3 = key answers / marking scheme

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("exam_moderation", "0020_secure_exam_paper_access"),
    ]

    operations = [
        migrations.AlterField(
            model_name="secureexampaper",
            name="version",
            field=models.PositiveSmallIntegerField(
                choices=[
                    (1, "Exam paper — Version 1"),
                    (2, "Exam paper — Version 2"),
                    (3, "Key answers / marking scheme"),
                ]
            ),
        ),
    ]
