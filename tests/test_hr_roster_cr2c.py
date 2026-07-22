import csv
import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.hr_identity_resolution import (
    default_resolution_csv_path,
    run_identity_resolutions,
)
from apps.accounts.hr_roster import parse_hr_roster_workbook
from apps.accounts.hr_roster_reconciliation import build_hr_reconciliation_report
from apps.accounts.models import CommitteeMembership, Role, StaffProfile
from apps.accounts.staff_org import CANONICAL_ENGINEERING_DEPT
from apps.accounts.utas_branches import UtasBranch

User = get_user_model()

CAE_UNIT = "Civil & Architectural Engineering"
EECE_UNIT = "Electrical, Electronics & Computer Engineering"


def write_resolution_csv(path: Path, rows: list[dict]) -> None:
    fieldnames = [
        "hr_email",
        "hr_full_name",
        "db_email",
        "action",
        "hr_unit",
        "hr_branch",
        "hr_department",
        "hr_is_hod",
        "hr_is_hou",
        "notes",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


class HRRosterCR2CTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.csv_path = Path(self.temp_dir.name) / "hr_identity_resolution_review.csv"
        self.role_lecturer = Role.objects.create(key="LECTURER", name="Lecturer")

        self.demo_roster_user = User.objects.create_user(
            username="demo.roster.member",
            email="demo.roster.member@example.com",
            password="unused",
        )
        self.demo_roster_profile = StaffProfile.objects.create(
            user=self.demo_roster_user,
            name="Demo HR Staff",
            email="demo.roster.member@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            unit=CAE_UNIT,
            role=self.role_lecturer,
        )
        self.demo_roster_before = {
            "email": self.demo_roster_user.email,
            "name": self.demo_roster_profile.name,
            "office": self.demo_roster_profile.office,
        }

        self.arul_existing_user = User.objects.create_user(
            username="arul.sivanantham",
            email="arul.sivanantham@example.com",
            password="unused",
        )
        self.arul_existing_profile = StaffProfile.objects.create(
            user=self.arul_existing_user,
            name="Arul Sivanantham Panneerselvam",
            email="arul.sivanantham@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            unit=CAE_UNIT,
            role=self.role_lecturer,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _accepted_row(self, **overrides):
        row = {
            "hr_email": "demo.roster.hr@example.com",
            "hr_full_name": "Mrs. Demo HR Staff",
            "db_email": "demo.roster.member@example.com",
            "action": "ACCEPTED_VARIANT",
            "hr_unit": CAE_UNIT,
            "hr_branch": "Muscat",
            "hr_department": CANONICAL_ENGINEERING_DEPT,
            "hr_is_hod": "FALSE",
            "hr_is_hou": "FALSE",
            "notes": "KEEP_DB_EMAIL",
        }
        row.update(overrides)
        return row

    def test_accepted_variant_does_not_mutate_user_or_profile(self):
        write_resolution_csv(self.csv_path, [self._accepted_row()])
        report = run_identity_resolutions(csv_path=self.csv_path, apply=True)
        self.assertEqual(report.summary.accepted_variants, 1)
        self.demo_roster_user.refresh_from_db()
        self.demo_roster_profile.refresh_from_db()
        self.assertEqual(self.demo_roster_user.email, self.demo_roster_before["email"])
        self.assertEqual(self.demo_roster_profile.name, self.demo_roster_before["name"])
        self.assertEqual(self.demo_roster_profile.office, self.demo_roster_before["office"])
        self.assertFalse(User.objects.filter(email="demo.roster.hr@example.com").exists())

    def test_accepted_variants_not_counted_as_unresolved_hr_missing(self):
        write_resolution_csv(self.csv_path, [self._accepted_row()])
        from apps.accounts.hr_roster import HRRosterEntry, HRRosterParseResult

        parse_result = HRRosterParseResult(
            entries=[
                HRRosterEntry(
                    full_name="Mrs. Demo HR Staff",
                    email="demo.roster.hr@example.com",
                    branch=UtasBranch.MUSCAT,
                    department=CANONICAL_ENGINEERING_DEPT,
                    unit=CAE_UNIT,
                    unit_code="CAE",
                    marker="",
                    is_hod=False,
                    is_hou=False,
                    row_number=1,
                )
            ]
        )
        hr_report = build_hr_reconciliation_report(parse_result, resolution_csv_path=self.csv_path)
        self.assertEqual(hr_report.summary.hr_missing_in_db, 0)
        self.assertEqual(hr_report.summary.accepted_email_variants, 1)

    def test_create_separate_profile_despite_name_candidate(self):
        write_resolution_csv(
            self.csv_path,
            [
                self._accepted_row(
                    hr_email="arul.panneerselvam@example.com",
                    hr_full_name="Mr. Arul Sivanantham Panneerselvam",
                    db_email="arul.sivanantham@example.com",
                    action="CREATE_SEPARATE_PROFILE",
                )
            ],
        )
        report = run_identity_resolutions(csv_path=self.csv_path, apply=True)
        self.assertEqual(report.summary.separate_profiles_created, 1)
        new_profile = StaffProfile.objects.get(email="arul.panneerselvam@example.com")
        self.assertNotEqual(new_profile.pk, self.arul_existing_profile.pk)
        user = User.objects.get(email="arul.panneerselvam@example.com")
        self.assertFalse(user.has_usable_password())
        self.assertEqual(new_profile.office, "")
        self.assertEqual(new_profile.extension, "")
        self.assertEqual(new_profile.designation, "")

    def test_second_apply_run_is_idempotent(self):
        write_resolution_csv(
            self.csv_path,
            [
                self._accepted_row(),
                self._accepted_row(
                    hr_email="arul.panneerselvam@example.com",
                    hr_full_name="Mr. Arul Sivanantham Panneerselvam",
                    db_email="arul.sivanantham@example.com",
                    action="CREATE_SEPARATE_PROFILE",
                ),
            ],
        )
        run_identity_resolutions(csv_path=self.csv_path, apply=True)
        before_users = User.objects.count()
        before_profiles = StaffProfile.objects.count()
        report = run_identity_resolutions(csv_path=self.csv_path, apply=True)
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(StaffProfile.objects.count(), before_profiles)
        self.assertEqual(report.summary.already_applied, 1)
        self.assertEqual(report.summary.accepted_variants, 1)

    def test_no_committee_memberships_created(self):
        write_resolution_csv(
            self.csv_path,
            [
                self._accepted_row(
                    hr_email="arul.panneerselvam@example.com",
                    hr_full_name="Mr. Arul Sivanantham Panneerselvam",
                    db_email="arul.sivanantham@example.com",
                    action="CREATE_SEPARATE_PROFILE",
                )
            ],
        )
        before = CommitteeMembership.objects.count()
        run_identity_resolutions(csv_path=self.csv_path, apply=True)
        self.assertEqual(CommitteeMembership.objects.count(), before)

    def test_command_dry_run_via_management_command(self):
        write_resolution_csv(self.csv_path, [self._accepted_row()])
        out = StringIO()
        call_command(
            "apply_hr_identity_resolutions",
            f"--csv={self.csv_path}",
            stdout=out,
        )
        self.assertIn("Dry-run only", out.getvalue())
        self.assertFalse(User.objects.filter(email="demo.roster.hr@example.com").exists())

    def test_checked_in_resolution_csv_exists(self):
        path = default_resolution_csv_path()
        self.assertTrue(path.exists())
