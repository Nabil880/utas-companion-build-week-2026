"""ROLE-H2-1A: Deputy Program Coordinator role foundation (accounts layer only)."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.deputy_pc import DEPUTY_PC_ROLE_KEY, user_is_deputy_pc
from apps.accounts.models import Role, StaffProfile
from apps.accounts.role_policy import user_may_view_audit_dashboard
from apps.dashboard.audit_scope import get_allowed_course_codes_for_user

User = get_user_model()


class DeputyPcRoleSeedTests(TestCase):
    def test_seed_roles_creates_deputy_pc_role(self):
        out = StringIO()
        call_command("seed_roles", stdout=out)
        role = Role.objects.get(key=DEPUTY_PC_ROLE_KEY)
        self.assertEqual(role.name, "Deputy Program Coordinator")
        self.assertIn("Seeded roles.", out.getvalue())


class DeputyPcRoleHelperTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_deputy_pc, _ = Role.objects.get_or_create(
            key=DEPUTY_PC_ROLE_KEY,
            defaults={"name": "Deputy Program Coordinator"},
        )
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR",
            defaults={"name": "Program Coordinator"},
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER",
            defaults={"name": "Lecturer / Staff"},
        )

        cls.deputy_user = User.objects.create_user(
            username="deputy_pc_user",
            email="deputy.pc@example.com",
            password="pass-deputy",
        )
        cls.pc_user = User.objects.create_user(
            username="pc_user",
            email="pc@example.com",
            password="pass-pc",
        )
        cls.lecturer_user = User.objects.create_user(
            username="lecturer_user",
            email="lecturer@example.com",
            password="pass-lecturer",
        )

        StaffProfile.objects.create(
            user=cls.deputy_user,
            name="Deputy PC",
            email=cls.deputy_user.email,
            role=cls.role_deputy_pc,
            branch="Muscat",
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.pc_user,
            name="Program Coordinator",
            email=cls.pc_user.email,
            role=cls.role_pc,
            branch="Muscat",
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.lecturer_user,
            name="Lecturer",
            email=cls.lecturer_user.email,
            role=cls.role_lecturer,
            branch="Muscat",
            unit="EECE",
        )

    def test_deputy_pc_staff_profile_returns_true_from_helper(self):
        self.assertTrue(user_is_deputy_pc(self.deputy_user))

    def test_program_coordinator_returns_false_from_helper(self):
        self.assertFalse(user_is_deputy_pc(self.pc_user))

    def test_lecturer_returns_false_from_helper(self):
        self.assertFalse(user_is_deputy_pc(self.lecturer_user))

    def test_deputy_pc_does_not_gain_audit_dashboard_access(self):
        self.assertFalse(user_may_view_audit_dashboard(self.deputy_user))

    def test_deputy_pc_does_not_gain_leadership_course_scope(self):
        self.assertEqual(get_allowed_course_codes_for_user(self.deputy_user), set())
