"""
StaffProfile.branch: controlled UTAS campus field and sync helpers.
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch, branch_from_config_value

User = get_user_model()

EXPECTED_BRANCH_LABELS = frozenset(
    {
        "Muscat",
        "Shinas",
        "Sohar",
        "Nizwa",
        "Musannah",
        "Rustaq",
        "Salalah",
        "Sur",
        "Ibra",
        "Ibri",
        "Musandam",
    }
)


class UtasBranchChoicesTests(TestCase):
    def test_branch_choices_match_expected_utas_set(self):
        values = {c.value for c in UtasBranch}
        self.assertEqual(values, EXPECTED_BRANCH_LABELS)

    def test_branch_from_config_value_case_insensitive(self):
        self.assertEqual(branch_from_config_value("muscat"), "Muscat")
        self.assertEqual(branch_from_config_value(" SALALAH "), "Salalah")

    def test_branch_from_config_value_invalid_or_empty_returns_none(self):
        self.assertIsNone(branch_from_config_value(None))
        self.assertIsNone(branch_from_config_value(""))
        self.assertIsNone(branch_from_config_value("   "))
        self.assertIsNone(branch_from_config_value("Mars"))


class StaffProfileBranchFieldTests(TestCase):
    def test_new_profile_defaults_to_muscat(self):
        user = User.objects.create_user(
            username="branch_def",
            email="branch_def@example.com",
            password="test-pass-branch",
        )
        p = StaffProfile.objects.create(user=user, name="T", email=user.email)
        p.refresh_from_db()
        self.assertEqual(p.branch, UtasBranch.MUSCAT)

    def test_profile_accepts_each_canonical_branch(self):
        for i, choice in enumerate(UtasBranch):
            user = User.objects.create_user(
                username=f"branch_u{i}",
                email=f"branch_u{i}@example.com",
                password="test-pass-branch",
            )
            p = StaffProfile.objects.create(
                user=user,
                name=f"N-{choice.value}",
                email=user.email,
                branch=choice.value,
            )
            p.refresh_from_db()
            self.assertEqual(p.branch, choice.value)

    def test_full_clean_rejects_invalid_branch_string(self):
        user = User.objects.create_user(
            username="branch_inv",
            email="branch_inv@example.com",
            password="test-pass-branch",
        )
        p = StaffProfile(user=user, name="X", email=user.email, branch="Atlantis")
        with self.assertRaises(ValidationError):
            p.full_clean()


class StaffProfileBranchRegressionTests(TestCase):
    """Ensure branch does not change audit/role assumptions that only use other fields."""

    def test_audit_scope_pc_still_scoped_with_default_branch(self):
        from apps.accounts.models import Role
        from apps.catalog.models import Course
        from apps.dashboard.audit_scope import get_allowed_course_codes_for_user

        role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR",
            defaults={"name": "Program Coordinator"},
        )
        Course.objects.create(
            code="BR-P1",
            title="Scoped",
            specialization="Computer Engineering",
            unit="",
            active=True,
        )
        user = User.objects.create_user(
            username="pc_branch",
            email="pc_branch@example.com",
            password="audit-pass-phase1",
        )
        StaffProfile.objects.create(
            user=user,
            name="PC Branch",
            email=user.email,
            specialization="Computer Engineering",
            role=role_pc,
        )
        codes = get_allowed_course_codes_for_user(user)
        self.assertIn("BR-P1", codes)
