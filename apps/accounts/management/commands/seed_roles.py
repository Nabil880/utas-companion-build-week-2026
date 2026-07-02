from django.core.management.base import BaseCommand
from apps.accounts.models import Role

# Roles used for audit scope and app logic; align with admin groups (Program Coordinators, Head of Units, etc.)
DEFAULT_ROLES = [
    ("PROGRAM_COORDINATOR", "Program Coordinator"),
    ("DEPUTY_PC", "Deputy Program Coordinator"),
    ("HOU", "Head of Unit"),
    ("HOD", "Head of Department"),
    ("REGISTRAR", "Registrar"),
    ("DEPT_REGISTRAR", "Department Registrar"),
    ("ADMIN", "Admin"),
    ("CHIEF_T", "Chief Technician"),
    ("LECTURER", "Lecturer / Staff"),
    ("HR", "HR"),
    # Academic operations board (dept- / unit-scoped operational task visibility)
    ("OPERATIONS_COORDINATOR_DEPARTMENT", "Operations coordinator (department)"),
    ("OPERATIONS_COORDINATOR_UNIT", "Operations coordinator (unit)"),
    ("UNIT_PROJECT_COORDINATOR", "Unit Project Coordinator"),
]

class Command(BaseCommand):
    help = "Seed default roles (includes academic operations coordinator roles)."

    def handle(self, *args, **options):
        for key, name in DEFAULT_ROLES:
            Role.objects.get_or_create(key=key, defaults={"name": name})
        self.stdout.write(self.style.SUCCESS("Seeded roles."))
