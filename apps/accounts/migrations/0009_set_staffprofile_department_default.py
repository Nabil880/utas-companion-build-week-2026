from django.db import migrations


DEPT_NAME = "Department of Engineering & Technology"


def set_department_for_existing_staff(apps, schema_editor):
    StaffProfile = apps.get_model("accounts", "StaffProfile")
    StaffProfile.objects.filter(department__isnull=True).update(department=DEPT_NAME)
    StaffProfile.objects.filter(department="").update(department=DEPT_NAME)


def noop_reverse(apps, schema_editor):
    # Keep existing values; no-op on reverse.
    return


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0008_staffprofile_department"),
    ]

    operations = [
        migrations.RunPython(set_department_for_existing_staff, noop_reverse),
    ]

