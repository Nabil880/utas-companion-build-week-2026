"""
Import staff from config YAML into DB: creates/updates User + StaffProfile.
Username = email local part (before @). Role is set from is_pc and designation (HoU, HOD, etc.).

Branch: optional per-lecturer key `branch` in YAML (UTAS campus name). If absent, new profiles
default to Muscat; existing profiles keep their current branch (sync does not overwrite).
Run: python manage.py sync_staff_from_config
"""
from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model

from apps.accounts.staff_config import load_staff_roster
from apps.accounts.models import StaffProfile, Role
from apps.accounts.utas_branches import UtasBranch, branch_from_config_value

User = get_user_model()


def _role_from_config(s):
    """Map config is_pc + designation to Role key."""
    designation = (s.get("designation") or "").strip().upper()
    is_pc = bool(s.get("is_pc", False))
    if is_pc:
        return "PROGRAM_COORDINATOR"
    if designation in ("HOU", "HEAD OF UNIT"):
        return "HOU"
    if designation in ("HOD", "HEAD OF DEPARTMENT"):
        return "HOD"
    if "ADMIN" in designation:
        return "ADMIN"
    if "CHIEF" in designation and "TECH" in designation:
        return "CHIEF_T"
    return "LECTURER"


class Command(BaseCommand):
    help = "Sync staff from config YAML into Django User table (username = email local part)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Only print what would be done.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        roster, load_error = load_staff_roster()
        if load_error:
            self.stdout.write(self.style.ERROR(f"Config load error: {load_error}"))
            return
        if not roster:
            self.stdout.write(self.style.WARNING("No staff in config or config not found."))
            return
        created = 0
        updated = 0
        for s in roster:
            email = (s.get("email") or "").strip()
            if "@" not in email:
                continue
            username = email.split("@", 1)[0].strip()
            if not username:
                continue
            name = (s.get("name") or "").strip()
            parts = name.split(None, 1)
            first_name = parts[0] if parts else ""
            last_name = parts[1] if len(parts) > 1 else ""

            if dry_run:
                self.stdout.write(f"Would sync: {username} ({email})")
                continue

            unit = (s.get("unit") or "").strip()
            designation = (s.get("designation") or "").strip()
            office = (s.get("office") or "").strip()
            extension = (s.get("extension") or "").strip()
            specialization = (s.get("specialization") or "").strip()
            cfg_branch = branch_from_config_value(s.get("branch"))
            role_key = _role_from_config(s)
            try:
                role = Role.objects.get(key=role_key)
            except Role.DoesNotExist:
                role = None

            try:
                user = User.objects.get(username__iexact=username)
            except User.DoesNotExist:
                user = User(username=username, email=email, first_name=first_name, last_name=last_name)
                user.set_unusable_password()
                user.save()
                StaffProfile.objects.create(
                    user=user,
                    name=name or username,
                    email=email,
                    branch=cfg_branch or UtasBranch.MUSCAT,
                    unit=unit,
                    designation=designation,
                    office=office,
                    extension=extension,
                    specialization=specialization,
                    role=role,
                    initial_code="",
                )
                created += 1
            else:
                updated += 1
                user.email = email
                user.first_name = first_name
                user.last_name = last_name
                user.save()
                defaults = {
                    "name": name or username,
                    "email": email,
                    "branch": cfg_branch or UtasBranch.MUSCAT,
                    "unit": unit,
                    "designation": designation,
                    "office": office,
                    "extension": extension,
                    "specialization": specialization,
                    "role": role,
                    "initial_code": "",
                }
                profile, created_profile = StaffProfile.objects.get_or_create(user=user, defaults=defaults)
                if not created_profile:
                    profile.name = name or username
                    profile.email = email
                    profile.unit = unit
                    profile.designation = designation
                    profile.office = office
                    profile.extension = extension
                    profile.specialization = specialization
                    profile.role = role
                    profile.initial_code = ""
                    if cfg_branch is not None:
                        profile.branch = cfg_branch
                    profile.save()

        self.stdout.write(self.style.SUCCESS(f"Synced: {created} created, {updated} updated (User + StaffProfile)."))
