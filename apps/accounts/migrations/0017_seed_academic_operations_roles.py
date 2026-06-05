from django.db import migrations


def seed_academic_operations_roles(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    for key, name in [
        (
            "OPERATIONS_COORDINATOR_DEPARTMENT",
            "Operations coordinator (department)",
        ),
        (
            "OPERATIONS_COORDINATOR_UNIT",
            "Operations coordinator (unit)",
        ),
    ]:
        Role.objects.get_or_create(key=key, defaults={"name": name})


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0016_alter_staffprofile_department"),
    ]

    operations = [
        migrations.RunPython(
            seed_academic_operations_roles, migrations.RunPython.noop
        ),
    ]
