# Generated manually for catalog app

from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Course",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=32, unique=True)),
                ("title", models.CharField(max_length=255)),
                ("credit_hours", models.PositiveSmallIntegerField(default=3)),
                ("hours_theory", models.PositiveSmallIntegerField(default=2, help_text="Contact hours (theory) per week")),
                ("hours_practical", models.PositiveSmallIntegerField(default=2, help_text="Contact hours (practical) per week")),
                ("course_level", models.CharField(blank=True, max_length=64)),
                ("pass_mark", models.PositiveSmallIntegerField(default=67, help_text="Numeric passing mark")),
                ("pass_grade", models.CharField(blank=True, help_text="Letter grade e.g. C", max_length=16)),
                ("course_type", models.CharField(blank=True, max_length=64)),
                ("department", models.CharField(default="Engineering", max_length=128)),
                ("unit", models.CharField(blank=True, max_length=255)),
                ("specialization", models.CharField(blank=True, max_length=128)),
                ("active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "ordering": ["code"],
            },
        ),
        migrations.AddField(
            model_name="course",
            name="prerequisites",
            field=models.ManyToManyField(
                blank=True,
                related_name="prerequisite_for",
                to="catalog.course",
            ),
        ),
    ]
