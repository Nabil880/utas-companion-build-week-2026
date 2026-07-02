"""
Phase 3: StaffProfile + effective role policy for audit visibility and admin menu link.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile, UserRole
from apps.accounts.role_policy import (
    has_staff_profile,
    user_may_manage_committees,
    user_may_see_admin_menu_link,
    user_may_view_audit_dashboard,
)

User = get_user_model()


class RolePolicyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR",
            defaults={"name": "Program Coordinator"},
        )
        cls.role_admin, _ = Role.objects.get_or_create(
            key="ADMIN",
            defaults={"name": "Administrator"},
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU",
            defaults={"name": "Head of Unit"},
        )
        cls.role_hod, _ = Role.objects.get_or_create(
            key="HOD",
            defaults={"name": "Head of Department"},
        )
        cls.role_vc, _ = Role.objects.get_or_create(
            key="VC",
            defaults={"name": "Vice Chancellor"},
        )

    def test_superuser_with_leadership_role_sees_admin_menu_link(self):
        user = User.objects.create_superuser(
            username="su_vc",
            email="su_vc@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=user,
            name="Super VC",
            email=user.email,
            role=self.role_vc,
            unit="Electrical, Electronics & Computer Engineering",
            specialization="",
        )
        self.assertTrue(user_may_see_admin_menu_link(user))

    def test_userrole_only_no_staff_profile_not_has_staff_profile(self):
        user = User.objects.create_user(username="norole", email="norole@example.com", password="pw")
        UserRole.objects.create(user=user, role=self.role_pc)
        self.assertFalse(has_staff_profile(user))

    def test_userrole_only_cannot_view_audit_or_admin_link(self):
        user = User.objects.create_user(username="ur_only", email="ur_only@example.com", password="pw")
        UserRole.objects.create(user=user, role=self.role_pc)
        self.assertFalse(user_may_view_audit_dashboard(user))
        self.assertFalse(user_may_see_admin_menu_link(user))

    def test_userrole_only_admin_cannot_view_audit_dashboard(self):
        user = User.objects.create_user(username="ur_adm", email="ur_adm@example.com", password="pw")
        UserRole.objects.create(user=user, role=self.role_admin)
        self.assertFalse(user_may_view_audit_dashboard(user))

    def test_staff_profile_plus_userrole_pc_can_view_audit_and_admin_link(self):
        user = User.objects.create_user(username="sp_ur", email="sp_ur@example.com", password="pw")
        StaffProfile.objects.create(
            user=user,
            name="Staff",
            email=user.email,
            unit="Electrical",
            specialization="Computer Engineering",
            role=None,
        )
        UserRole.objects.create(user=user, role=self.role_pc)
        self.assertTrue(has_staff_profile(user))
        self.assertTrue(user_may_view_audit_dashboard(user))
        self.assertTrue(user_may_see_admin_menu_link(user))

    def test_hou_with_staff_profile_may_manage_committees(self):
        user = User.objects.create_user(username="hou_user", email="hou@example.com", password="pw")
        StaffProfile.objects.create(
            user=user,
            name="HoU User",
            email=user.email,
            role=self.role_hou,
            unit="EECE",
            specialization="Computer Engineering",
        )
        self.assertTrue(user_may_manage_committees(user))

    def test_program_coordinator_may_not_manage_committees(self):
        user = User.objects.create_user(username="pc_user", email="pc@example.com", password="pw")
        StaffProfile.objects.create(
            user=user,
            name="PC User",
            email=user.email,
            role=self.role_pc,
            unit="EECE",
            specialization="Computer Engineering",
        )
        self.assertFalse(user_may_manage_committees(user))
