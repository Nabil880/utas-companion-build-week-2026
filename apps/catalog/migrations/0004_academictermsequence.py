from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0003_course_semester_number"),
    ]

    operations = [
        migrations.CreateModel(
            name="AcademicTermSequence",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("term_label", models.CharField(max_length=32, unique=True)),
                ("year", models.PositiveIntegerField()),
                ("term_code", models.CharField(choices=[("FALL", "Fall"), ("SPRING", "Spring"), ("SUMMER", "Summer")], max_length=16)),
                ("semester_number", models.PositiveIntegerField(unique=True)),
                ("sort_order", models.IntegerField(blank=True, null=True)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "ordering": ["sort_order", "semester_number", "year", "term_code"],
            },
        ),
        migrations.AddConstraint(
            model_name="academictermsequence",
            constraint=models.UniqueConstraint(fields=("year", "term_code"), name="catalog_unique_term_year_code"),
        ),
    ]
