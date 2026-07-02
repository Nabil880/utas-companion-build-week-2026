# Academic term calendar dates for date-based current-term resolution (FYP, etc.)

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0008_course_branch"),
    ]

    operations = [
        migrations.AddField(
            model_name="academictermsequence",
            name="start_date",
            field=models.DateField(
                blank=True,
                help_text="Optional inclusive start of this term for calendar-based current-term resolution.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="academictermsequence",
            name="end_date",
            field=models.DateField(
                blank=True,
                help_text="Optional inclusive end of this term for calendar-based current-term resolution.",
                null=True,
            ),
        ),
    ]
