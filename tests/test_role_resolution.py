"""
Role resolution compatibility layer: precedence and get_first_user_for_role_key.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile, UserRole
from apps.accounts.role_resolution import (
    get_effective_role_key,
    get_first_user_for_role_key,
    user_effective_role_in,
)

User = get_user_model()


class RoleResolutionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR",
            defaults={"name": "Program Coordinator"},
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER",
            defaults={"name": "Lecturer"},
        )

    def test_staff_profile_role_wins_over_userrole(self):
        user = User.objects.create_user(
            username="sp_wins",
            email="sp_wins@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=user,
            name="SP Wins",
            email=user.email,
            role=self.role_lecturer,
        )
        UserRole.objects.create(user=user, role=self.role_pc)
        self.assertEqual(get_effective_role_key(user), "LECTURER")
        self.assertFalse(user_effective_role_in(user, "PROGRAM_COORDINATOR"))

    def test_userrole_used_when_staff_profile_has_no_role(self):
        user = User.objects.create_user(
            username="ur_fallback",
            email="ur_fallback@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=user,
            name="UR Fallback",
            email=user.email,
            role=None,
        )
        UserRole.objects.create(user=user, role=self.role_pc)
        self.assertEqual(get_effective_role_key(user), "PROGRAM_COORDINATOR")
        self.assertTrue(user_effective_role_in(user, "PROGRAM_COORDINATOR"))

    def test_get_first_user_prefers_staff_profile_over_userrole(self):
        u_staff = User.objects.create_user(
            username="pc_staff",
            email="pc_staff@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=u_staff,
            name="PC Staff",
            email=u_staff.email,
            role=self.role_pc,
        )
        u_ur_only = User.objects.create_user(
            username="pc_ur",
            email="pc_ur@example.com",
            password="pw",
        )
        UserRole.objects.create(user=u_ur_only, role=self.role_pc)
        first = get_first_user_for_role_key("PROGRAM_COORDINATOR")
        self.assertIsNotNone(first)
        self.assertEqual(first.pk, u_staff.pk)
