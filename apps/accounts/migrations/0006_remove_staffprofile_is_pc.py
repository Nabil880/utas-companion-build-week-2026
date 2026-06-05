# Migrate is_pc -> role=PROGRAM_COORDINATOR (RemoveField is_pc in 0007 to avoid PostgreSQL pending trigger)

from django.db import migrations


def set_role_from_is_pc(apps, schema_editor):
    StaffProfile = apps.get_model("accounts", "StaffProfile")
    Role = apps.get_model("accounts", "Role")
    try:
        pc_role = Role.objects.get(key="PROGRAM_COORDINATOR")
    except Role.DoesNotExist:
        return
    StaffProfile.objects.filter(is_pc=True).update(role=pc_role)


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0005_staffprofile_specialization_role"),
    ]

    operations = [
        migrations.RunPython(set_role_from_is_pc, noop),
    ]
