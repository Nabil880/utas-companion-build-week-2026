# Normalize legacy StaffProfile department/unit strings to match staff_org canonical values.

from django.db import migrations

_DEPT_MAP = {
    "Department of Engineering & Technology": "Engineering & Technology",
}

_UNIT_MAP = {
    "Mechanical & Industrial Engineering": "Mechanical & Chemical Engineering",
    "Electrical & Electronics Engineering": "Electrical, Electronics & Computer Engineering",
    "Mechanical": "Mechanical & Chemical Engineering",
}


def forwards(apps, schema_editor):
    StaffProfile = apps.get_model("accounts", "StaffProfile")
    for row in StaffProfile.objects.all():
        dept_raw = (row.department or "").strip()
        unit_raw = (row.unit or "").strip()

        if unit_raw == "Mathematics":
            row.department = "Preparatory Studies Centre"
            row.unit = "Preparatory Studies Centre"
        else:
            if dept_raw in _DEPT_MAP:
                row.department = _DEPT_MAP[dept_raw]
            if unit_raw in _UNIT_MAP:
                row.unit = _UNIT_MAP[unit_raw]

        row.save(update_fields=["department", "unit"])


def backwards(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0013_seed_registrar_roles"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
