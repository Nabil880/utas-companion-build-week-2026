import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0011_committee_committeemembership"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="committee",
            name="scope_level",
            field=models.CharField(
                choices=[
                    ("UNIT", "Unit"),
                    ("DEPARTMENT", "Department"),
                    ("COLLEGE", "College"),
                    ("BRANCH", "Branch"),
                ],
                default="COLLEGE",
                max_length=16,
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="committee",
            name="branch",
            field=models.CharField(blank=True, max_length=32),
        ),
        migrations.AddField(
            model_name="committee",
            name="unit",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="committee",
            name="department",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="committee",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="created_committees",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="committee",
            name="name",
            field=models.CharField(max_length=128),
        ),
        migrations.AlterModelOptions(
            name="committee",
            options={"ordering": ["scope_level", "name", "branch", "unit", "department"]},
        ),
        migrations.AlterUniqueTogether(
            name="committee",
            unique_together={("name", "scope_level", "branch", "unit", "department")},
        ),
        migrations.RemoveField(
            model_name="committee",
            name="key",
        ),
    ]
