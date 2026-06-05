from django.db import migrations


def seed_registrar_roles(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    for key, name in [
        ("REGISTRAR", "Registrar"),
        ("DEPT_REGISTRAR", "Department Registrar"),
    ]:
        Role.objects.get_or_create(key=key, defaults={"name": name})


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0012_scoped_committees"),
    ]

    operations = [
        migrations.RunPython(seed_registrar_roles, migrations.RunPython.noop),
    ]
