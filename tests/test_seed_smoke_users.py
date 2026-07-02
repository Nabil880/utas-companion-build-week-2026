"""Tests for seed_smoke_users management command."""

from __future__ import annotations

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from apps.accounts.models import Role, StaffProfile


class SeedSmokeUsersCommandTests(TestCase):
    @override_settings(DEBUG=True)
    def test_creates_synthetic_users_idempotently(self) -> None:
        call_command("seed_smoke_users")
        self.assertTrue(StaffProfile.objects.filter(user__username="smoke_lecturer").exists())
        self.assertTrue(StaffProfile.objects.filter(user__username="smoke_pc").exists())
        self.assertTrue(StaffProfile.objects.filter(user__username="smoke_registrar").exists())
        self.assertTrue(StaffProfile.objects.filter(user__username="smoke_hr").exists())
        self.assertTrue(StaffProfile.objects.filter(user__username="smoke_hou").exists())

        lecturer = StaffProfile.objects.get(user__username="smoke_lecturer")
        self.assertEqual(lecturer.role.key, "LECTURER")
        self.assertEqual(lecturer.email, "smoke_lecturer@smoke.invalid")

        call_command("seed_smoke_users")
        self.assertEqual(StaffProfile.objects.filter(user__username="smoke_lecturer").count(), 1)

    @override_settings(DEBUG=False)
    def test_refuses_when_not_debug_and_flag_unset(self) -> None:
        with self.assertRaises(CommandError):
            call_command("seed_smoke_users")

    @override_settings(DEBUG=False)
    def test_allows_with_allow_smoke_user_seeding_env(self) -> None:
        import os

        previous = os.environ.get("ALLOW_SMOKE_USER_SEEDING")
        os.environ["ALLOW_SMOKE_USER_SEEDING"] = "1"
        try:
            call_command("seed_smoke_users")
            self.assertTrue(Role.objects.filter(key="REGISTRAR").exists())
        finally:
            if previous is None:
                os.environ.pop("ALLOW_SMOKE_USER_SEEDING", None)
            else:
                os.environ["ALLOW_SMOKE_USER_SEEDING"] = previous
