from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0017_reseed_postponement_rules"),
    ]

    operations = [
        migrations.AddField(
            model_name="courseadvisingmeta",
            name="pairing_role",
            field=models.CharField(
                blank=True,
                choices=[
                    ("NONE", "None"),
                    ("THEORY", "Theory"),
                    ("PRACTICAL", "Practical"),
                    ("COMBINED", "Combined"),
                ],
                default="NONE",
                max_length=16,
            ),
        ),
    ]
