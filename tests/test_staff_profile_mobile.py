"""StaffProfile.mobile_number (ACC-R1)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.forms import StaffProfileAdminForm
from apps.accounts.models import StaffProfile
from apps.accounts.staff_mobile import get_staff_mobile_number
from apps.accounts.utas_branches import UtasBranch

User = get_user_model()


class StaffProfileMobileFieldTests(TestCase):
    def test_profile_stores_mobile_number(self):
        user = User.objects.create_user(
            username="mobile_user",
            email="mobile_user@example.com",
            password="test-pass-mobile",
        )
        profile = StaffProfile.objects.create(
            user=user,
            name="Mobile User",
            email=user.email,
            branch=UtasBranch.MUSCAT,
            mobile_number="+968 9123 4567",
        )
        profile.refresh_from_db()
        self.assertEqual(profile.mobile_number, "+968 9123 4567")

    def test_profile_creation_without_mobile_number(self):
        user = User.objects.create_user(
            username="mobile_blank",
            email="mobile_blank@example.com",
            password="test-pass-mobile",
        )
        profile = StaffProfile.objects.create(
            user=user,
            name="Blank Mobile",
            email=user.email,
            branch=UtasBranch.MUSCAT,
        )
        profile.refresh_from_db()
        self.assertEqual(profile.mobile_number, "")

    def test_get_staff_mobile_number_from_profile_and_user(self):
        user = User.objects.create_user(
            username="mobile_helper",
            email="mobile_helper@example.com",
            password="test-pass-mobile",
        )
        profile = StaffProfile.objects.create(
            user=user,
            name="Helper User",
            email=user.email,
            mobile_number="90000999",
        )
        self.assertEqual(get_staff_mobile_number(profile), "90000999")
        self.assertEqual(get_staff_mobile_number(user), "90000999")
        self.assertEqual(get_staff_mobile_number(None), "")

    def test_admin_form_includes_mobile_number(self):
        self.assertIn("mobile_number", StaffProfileAdminForm().fields)


class SyncStaffMobilePreservationTests(TestCase):
    @patch("apps.accounts.management.commands.sync_staff_from_config.load_staff_roster")
    def test_sync_does_not_wipe_mobile_number_when_omitted_from_config(self, mock_roster):
        user = User.objects.create_user(
            username="sync_mobile",
            email="sync_mobile@example.com",
            password="test-pass-mobile",
        )
        profile = StaffProfile.objects.create(
            user=user,
            name="Sync Mobile",
            email=user.email,
            branch=UtasBranch.MUSCAT,
            unit="EECE",
            mobile_number="+968 9999 0000",
        )
        mock_roster.return_value = (
            [
                {
                    "email": user.email,
                    "name": profile.name,
                    "unit": "EECE",
                    "designation": "",
                    "branch": "Muscat",
                    "office": "",
                    "extension": "",
                    "specialization": "",
                    "is_pc": False,
                }
            ],
            None,
        )
        call_command("sync_staff_from_config")
        profile.refresh_from_db()
        self.assertEqual(profile.mobile_number, "+968 9999 0000")
