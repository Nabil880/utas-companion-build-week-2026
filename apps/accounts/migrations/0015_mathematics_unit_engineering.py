# Mathematics lecturers: Engineering & Technology / Mathematics unit; no specialization.

from django.db import migrations

_MATH_EMAILS = (
    "demo.math.01@example.com",
    "demo.math.02@example.com",
    "demo.math.03@example.com",
)


def forwards(apps, schema_editor):
    StaffProfile = apps.get_model("accounts", "StaffProfile")
    for row in StaffProfile.objects.filter(email__in=_MATH_EMAILS):
        row.department = "Engineering & Technology"
        row.unit = "Mathematics"
        row.specialization = ""
        row.save(update_fields=["department", "unit", "specialization"])


def backwards(apps, schema_editor):
    StaffProfile = apps.get_model("accounts", "StaffProfile")
    for row in StaffProfile.objects.filter(email__in=_MATH_EMAILS):
        row.department = "Preparatory Studies Centre"
        row.unit = "Preparatory Studies Centre"
        row.save(update_fields=["department", "unit"])


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0014_normalize_staff_department_unit"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
