import csv
import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.hr_missing_staff_import import run_hr_missing_staff_import
from apps.accounts.models import CommitteeMembership, Role, StaffProfile
from apps.accounts.staff_org import CANONICAL_ENGINEERING_DEPT
from apps.accounts.utas_branches import UtasBranch

User = get_user_model()

CAE_UNIT = "Civil & Architectural Engineering"
EECE_UNIT = "Electrical, Electronics & Computer Engineering"
MCE_UNIT = "Mechanical & Chemical Engineering"


def write_import_csv(path: Path, rows: list[dict]) -> None:
    fieldnames = [
        "hr_full_name",
        "hr_email",
        "hr_unit",
        "hr_branch",
        "hr_department",
        "hr_is_hod",
        "hr_is_hou",
        "reason",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


class HRRosterCR2BTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.csv_path = Path(self.temp_dir.name) / "hr_missing_in_db.csv"
        self.role_lecturer = Role.objects.create(key="LECTURER", name="Lecturer")
        self.role_hou = Role.objects.create(key="HOU", name="Head of Unit")
        self.role_hod = Role.objects.create(key="HOD", name="Head of Department")

    def tearDown(self):
        self.temp_dir.cleanup()

    def _base_row(self, **overrides):
        row = {
            "hr_full_name": "Mr. New Import Staff",
            "hr_email": "new.import@example.com",
            "hr_unit": EECE_UNIT,
            "hr_branch": "Muscat",
            "hr_department": CANONICAL_ENGINEERING_DEPT,
            "hr_is_hod": "FALSE",
            "hr_is_hou": "FALSE",
            "reason": "No StaffProfile/User match by HR email",
        }
        row.update(overrides)
        return row

    def test_dry_run_creates_nothing(self):
        write_import_csv(self.csv_path, [self._base_row()])
        before_users = User.objects.count()
        before_profiles = StaffProfile.objects.count()
        report = run_hr_missing_staff_import(csv_path=self.csv_path, apply=False)
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(StaffProfile.objects.count(), before_profiles)
        self.assertEqual(report.summary.created, 1)
        self.assertTrue(any(o.status == "created" and "dry-run" in o.reason for o in report.outcomes))

    def test_apply_creates_user_and_staff_profile(self):
        write_import_csv(self.csv_path, [self._base_row()])
        report = run_hr_missing_staff_import(csv_path=self.csv_path, apply=True)
        self.assertEqual(report.summary.created, 1)
        user = User.objects.get(email="new.import@example.com")
        profile = StaffProfile.objects.get(user=user)
        self.assertEqual(profile.name, "Mr. New Import Staff")
        self.assertEqual(profile.unit, EECE_UNIT)
        self.assertEqual(profile.department, CANONICAL_ENGINEERING_DEPT)
        self.assertEqual(profile.branch, UtasBranch.MUSCAT)
        self.assertEqual(profile.role, self.role_lecturer)
        self.assertEqual(profile.office, "")
        self.assertEqual(profile.extension, "")
        self.assertEqual(profile.designation, "")
        self.assertFalse(user.has_usable_password())

    def test_duplicate_identical_email_creates_one_only(self):
        row = self._base_row(
            hr_full_name="Dr. Mayra Fulgar",
            hr_email="mayra.sanchez@example.com",
            hr_unit=CAE_UNIT,
        )
        write_import_csv(self.csv_path, [row, dict(row)])
        report = run_hr_missing_staff_import(csv_path=self.csv_path, apply=True)
        self.assertEqual(report.summary.created, 1)
        self.assertEqual(report.summary.duplicate_rows_skipped, 1)
        self.assertEqual(User.objects.filter(email="mayra.sanchez@example.com").count(), 1)

    def test_existing_user_or_profile_by_email_skipped(self):
        user = User.objects.create_user(
            username="existing.user",
            email="existing.user@example.com",
            password="unused",
        )
        StaffProfile.objects.create(
            user=user,
            name="Existing User",
            email="existing.user@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            unit=EECE_UNIT,
            role=self.role_lecturer,
        )
        write_import_csv(
            self.csv_path,
            [self._base_row(hr_email="existing.user@example.com", hr_full_name="Existing User")],
        )
        before = User.objects.count()
        report = run_hr_missing_staff_import(csv_path=self.csv_path, apply=True)
        self.assertEqual(User.objects.count(), before)
        self.assertEqual(report.summary.already_exists, 1)

    def test_name_only_match_different_email_skipped_for_review(self):
        user = User.objects.create_user(
            username="arul.sivanantham",
            email="arul.sivanantham@example.com",
            password="unused",
        )
        StaffProfile.objects.create(
            user=user,
            name="Arul Sivanantham Panneerselvam",
            email="arul.sivanantham@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            unit=CAE_UNIT,
            role=self.role_lecturer,
        )
        write_import_csv(
            self.csv_path,
            [
                self._base_row(
                    hr_full_name="Mr. Arul Sivanantham Panneerselvam",
                    hr_email="arul.panneerselvam@example.com",
                    hr_unit=CAE_UNIT,
                )
            ],
        )
        report = run_hr_missing_staff_import(csv_path=self.csv_path, apply=True)
        self.assertEqual(report.summary.needs_review_name_match, 1)
        self.assertFalse(User.objects.filter(email="arul.panneerselvam@example.com").exists())

    def test_invalid_email_skipped(self):
        write_import_csv(
            self.csv_path,
            [self._base_row(hr_email="not-an-email", hr_full_name="Bad Email Person")],
        )
        report = run_hr_missing_staff_import(csv_path=self.csv_path, apply=True)
        self.assertEqual(report.summary.invalid_email, 1)
        self.assertEqual(report.summary.created, 0)

    def test_unit_mapping_for_cae_eece_mce(self):
        rows = [
            self._base_row(hr_email="cae.import@example.com", hr_unit=CAE_UNIT),
            self._base_row(hr_email="eece.import@example.com", hr_unit=EECE_UNIT),
            self._base_row(hr_email="mce.import@example.com", hr_unit=MCE_UNIT),
        ]
        write_import_csv(self.csv_path, rows)
        report = run_hr_missing_staff_import(csv_path=self.csv_path, apply=True)
        self.assertEqual(report.summary.created, 3)
        self.assertEqual(StaffProfile.objects.get(email="cae.import@example.com").unit, CAE_UNIT)
        self.assertEqual(StaffProfile.objects.get(email="eece.import@example.com").unit, EECE_UNIT)
        self.assertEqual(StaffProfile.objects.get(email="mce.import@example.com").unit, MCE_UNIT)

    def test_no_committee_memberships_created(self):
        write_import_csv(self.csv_path, [self._base_row()])
        before = CommitteeMembership.objects.count()
        run_hr_missing_staff_import(csv_path=self.csv_path, apply=True)
        self.assertEqual(CommitteeMembership.objects.count(), before)

    def test_command_dry_run_via_management_command(self):
        write_import_csv(self.csv_path, [self._base_row()])
        out = StringIO()
        call_command(
            "import_hr_missing_staff_profiles",
            f"--csv={self.csv_path}",
            stdout=out,
        )
        self.assertIn("Dry-run only", out.getvalue())
        self.assertFalse(User.objects.filter(email="new.import@example.com").exists())

    def test_hod_hou_role_from_csv_markers(self):
        write_import_csv(
            self.csv_path,
            [
                self._base_row(
                    hr_email="hou.import@example.com",
                    hr_full_name="Mr. Unit Head",
                    hr_is_hou="TRUE",
                )
            ],
        )
        run_hr_missing_staff_import(csv_path=self.csv_path, apply=True)
        profile = StaffProfile.objects.get(email="hou.import@example.com")
        self.assertEqual(profile.role, self.role_hou)
