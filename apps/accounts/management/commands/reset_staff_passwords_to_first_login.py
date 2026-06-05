"""
One-off: set all staff (Users with StaffProfile) to "no password" so they must
log in with empty password once and set their own. Clears any old config codes.
Run: python manage.py reset_staff_passwords_to_first_login
"""
from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model

from apps.accounts.models import StaffProfile

User = get_user_model()


class Command(BaseCommand):
    help = "Set all staff to no password (first-time login); they will set their own."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Only print what would be done.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        profiles = StaffProfile.objects.select_related("user")
        count = 0
        for p in profiles:
            if dry_run:
                self.stdout.write(f"Would reset: {p.user.username} ({p.name})")
                count += 1
                continue
            p.user.set_unusable_password()
            p.user.save()
            p.initial_code = ""
            p.save()
            count += 1
        if dry_run:
            self.stdout.write(self.style.SUCCESS(f"Would reset {count} staff."))
        else:
            self.stdout.write(self.style.SUCCESS(f"Reset {count} staff. They can now log in with empty password and set their own."))
