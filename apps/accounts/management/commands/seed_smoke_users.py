"""
Create or update synthetic smoke-test users for local browser automation.

Safe for development only. Refuses to run unless DEBUG=True or ALLOW_SMOKE_USER_SEEDING=1.
Never reads staff YAML/config.
"""
from __future__ import annotations

import os

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch

User = get_user_model()

SMOKE_UNIT = "Computer Engineering"
SMOKE_DEPARTMENT = "Engineering & Technology"

# Dev-only defaults — override via SMOKE_*_PASSWORD env vars for local smoke runs.
DEFAULT_SMOKE_PASSWORD = "smoke-dev-local-only"

SMOKE_USERS = (
    {
        "username": "smoke_lecturer",
        "email": "smoke_lecturer@smoke.invalid",
        "name": "Smoke Lecturer",
        "role_key": "LECTURER",
        "password_env": "SMOKE_LECTURER_PASSWORD",
    },
    {
        "username": "smoke_pc",
        "email": "smoke_pc@smoke.invalid",
        "name": "Smoke Program Coordinator",
        "role_key": "PROGRAM_COORDINATOR",
        "password_env": "SMOKE_PC_PASSWORD",
    },
    {
        "username": "smoke_registrar",
        "email": "smoke_registrar@smoke.invalid",
        "name": "Smoke Registrar",
        "role_key": "REGISTRAR",
        "password_env": "SMOKE_REGISTRAR_PASSWORD",
    },
    {
        "username": "smoke_hr",
        "email": "smoke_hr@smoke.invalid",
        "name": "Smoke HR",
        "role_key": "HR",
        "password_env": "SMOKE_HR_PASSWORD",
    },
    {
        "username": "smoke_hou",
        "email": "smoke_hou@smoke.invalid",
        "name": "Smoke Head of Unit",
        "role_key": "HOU",
        "password_env": "SMOKE_HOU_PASSWORD",
    },
)


def _seeding_allowed() -> bool:
    if getattr(settings, "DEBUG", False):
        return True
    return os.getenv("ALLOW_SMOKE_USER_SEEDING", "").strip() == "1"


def _password_for(entry: dict) -> str:
    return os.getenv(entry["password_env"], DEFAULT_SMOKE_PASSWORD)


def _disable_mfa(user) -> None:
    try:
        from apps.auth_security.models import UserMFASetting
    except ImportError:
        return
    setting, _ = UserMFASetting.objects.get_or_create(user=user, defaults={"is_enabled": False})
    if setting.is_enabled or setting.encrypted_totp_secret:
        setting.is_enabled = False
        setting.encrypted_totp_secret = ""
        setting.totp_secret_fingerprint = ""
        setting.confirmed_at = None
        setting.last_verified_at = None
        setting.recovery_codes_generated_at = None
        setting.recovery_codes_remaining = 0
        setting.save(
            update_fields=[
                "is_enabled",
                "encrypted_totp_secret",
                "totp_secret_fingerprint",
                "confirmed_at",
                "last_verified_at",
                "recovery_codes_generated_at",
                "recovery_codes_remaining",
                "updated_at",
            ]
        )


class Command(BaseCommand):
    help = "Seed synthetic smoke-test users (local/dev only; idempotent)."

    def handle(self, *args, **options):
        if not _seeding_allowed():
            raise CommandError(
                "Refusing to seed smoke users: set DEBUG=True or ALLOW_SMOKE_USER_SEEDING=1 "
                "(local smoke use only; never on production)."
            )

        created = 0
        updated = 0
        lines: list[str] = []

        for entry in SMOKE_USERS:
            role, _ = Role.objects.get_or_create(
                key=entry["role_key"],
                defaults={"name": entry["role_key"].replace("_", " ").title()},
            )
            password = _password_for(entry)
            user, user_created = User.objects.get_or_create(
                username=entry["username"],
                defaults={
                    "email": entry["email"],
                    "first_name": entry["name"].split()[0],
                    "last_name": " ".join(entry["name"].split()[1:]) or "User",
                    "is_staff": True,
                    "is_active": True,
                },
            )
            if not user_created:
                user.email = entry["email"]
                user.is_staff = True
                user.is_active = True
                user.save(update_fields=["email", "is_staff", "is_active"])

            user.set_password(password)
            user.save(update_fields=["password"])

            profile, profile_created = StaffProfile.objects.get_or_create(
                user=user,
                defaults={
                    "name": entry["name"],
                    "email": entry["email"],
                    "unit": SMOKE_UNIT,
                    "department": SMOKE_DEPARTMENT,
                    "branch": UtasBranch.MUSCAT,
                    "specialization": SMOKE_UNIT,
                    "role": role,
                    "initial_code": "",
                },
            )
            if not profile_created:
                profile.name = entry["name"]
                profile.email = entry["email"]
                profile.unit = SMOKE_UNIT
                profile.department = SMOKE_DEPARTMENT
                profile.branch = UtasBranch.MUSCAT
                profile.specialization = SMOKE_UNIT
                profile.role = role
                profile.initial_code = ""
                profile.save()

            _disable_mfa(user)

            action = "created" if user_created else "updated"
            if user_created:
                created += 1
            else:
                updated += 1
            lines.append(
                f"  {action}: {entry['username']} ({entry['role_key']}) — password from "
                f"{entry['password_env']} or dev default"
            )

        self.stdout.write(self.style.SUCCESS("Synthetic smoke users seeded:"))
        for line in lines:
            self.stdout.write(line)
        self.stdout.write(
            self.style.SUCCESS(f"Done. created={created}, updated={updated}, total={len(SMOKE_USERS)}")
        )
