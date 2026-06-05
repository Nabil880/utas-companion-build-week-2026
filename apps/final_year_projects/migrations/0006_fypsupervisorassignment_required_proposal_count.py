from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("final_year_projects", "0005_fyptemplatepanelmember_level"),
    ]

    operations = [
        migrations.AddField(
            model_name="fypsupervisorassignment",
            name="required_proposal_count",
            field=models.PositiveSmallIntegerField(
                default=1,
                validators=[
                    MinValueValidator(1),
                    MaxValueValidator(10),
                ],
            ),
        ),
    ]
