import csv
import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.hr_roster import (
    clean_email,
    parse_hr_roster_workbook,
)
from apps.accounts.hr_roster_reconciliation import (
    build_hr_reconciliation_report,
    export_hr_reconciliation_csvs,
)
from apps.accounts.models import Role, StaffProfile
from apps.accounts.staff_org import CANONICAL_ENGINEERING_DEPT
from apps.accounts.utas_branches import UtasBranch

User = get_user_model()

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
CAE_UNIT = "Civil & Architectural Engineering"


def write_sample_hr_roster(path: Path) -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Department"
    ws.append(["Role/Unit", "S/N", "Full Name", "email"])
    ws.append(["HoD", 1, "Dr. Engineering Head", "eng.hod@example.com"])
    ws.append(["HoU", 2, "Mr. CAE Unit Head", "cae.hou@example.com"])
    ws.append(["CAE", "", "", ""])
    ws.append(["", 3, "Ms. Alice Architect", "alice@example.com"])
    ws.append(["", 4, "Mr. Bob Builder", "bob.builder@example.com "])
    ws.append(["EECE", "", "", ""])
    ws.append(["HoU", 5, "Mr. EECE Unit Head", "eece.hou@example.com"])
    ws.append(["", 6, "Dr. Demo Committee Person 002", "demo.committee.002@example.com."])
    ws.append(["", 7, "Ms. New Person", "new.person@example.com"])
    ws.append(["MCE", "", "", ""])
    ws.append(["", 8, "Mr. No Email Person", ""])
    wb.save(path)


class HRRosterCR2ATests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.roster_path = Path(self.temp_dir.name) / "sample_hr_roster.xlsx"
        write_sample_hr_roster(self.roster_path)
        self.parse_result = parse_hr_roster_workbook(self.roster_path)

        self.role_hod = Role.objects.create(key="HOD", name="Head of Department")
        self.role_hou = Role.objects.create(key="HOU", name="Head of Unit")
        self.role_lecturer = Role.objects.create(key="LECTURER", name="Lecturer")

        self.hod_user = User.objects.create_user(
            username="cr2a_hod",
            email="eng.hod@example.com",
            password="cr2a-pass",
        )
        StaffProfile.objects.create(
            user=self.hod_user,
            name="Dr. Engineering Head",
            email="eng.hod@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            role=self.role_hod,
        )

        self.alice_user = User.objects.create_user(
            username="cr2a_alice",
            email="alice@example.com",
            password="cr2a-pass",
        )
        StaffProfile.objects.create(
            user=self.alice_user,
            name="Ms. Alice Architect",
            email="alice@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            unit=CAE_UNIT,
            role=self.role_lecturer,
        )

        self.demo_committee_user = User.objects.create_user(
            username="cr2a_demo_committee",
            email="demo.committee.002@example.com",
            password="cr2a-pass",
        )
        StaffProfile.objects.create(
            user=self.demo_committee_user,
            name="Demo Committee Person 002",
            email="demo.committee.002@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            unit=EECE_UNIT,
            role=self.role_lecturer,
        )

        self.db_only_user = User.objects.create_user(
            username="cr2a_dbonly",
            email="db.only@example.com",
            password="cr2a-pass",
        )
        StaffProfile.objects.create(
            user=self.db_only_user,
            name="Legacy DB Staff",
            email="db.only@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            unit=EECE_UNIT,
            role=self.role_lecturer,
        )

        self.cae_hou_user = User.objects.create_user(
            username="cr2a_caehou",
            email="cae.hou@example.com",
            password="cr2a-pass",
        )
        StaffProfile.objects.create(
            user=self.cae_hou_user,
            name="Mr. CAE Unit Head",
            email="cae.hou@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            unit=CAE_UNIT,
            role=self.role_lecturer,
        )

        self.bob_user = User.objects.create_user(
            username="cr2a_bob",
            email="old.bob@example.com",
            password="cr2a-pass",
        )
        StaffProfile.objects.create(
            user=self.bob_user,
            name="Mr. Bob Builder",
            email="old.bob@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            unit=CAE_UNIT,
            role=self.role_lecturer,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_parser_reads_markers_and_carries_unit_forward(self):
        entries = {entry.full_name: entry for entry in self.parse_result.entries}
        self.assertEqual(entries["Ms. Alice Architect"].unit, CAE_UNIT)
        self.assertEqual(entries["Dr. Demo Committee Person 002"].unit, EECE_UNIT)
        self.assertTrue(entries["Dr. Engineering Head"].is_hod)
        self.assertTrue(entries["Mr. CAE Unit Head"].is_hou)
        self.assertTrue(entries["Mr. EECE Unit Head"].is_hou)
        self.assertEqual(len(self.parse_result.rows_without_valid_email), 1)

    def test_email_normalization(self):
        self.assertEqual(clean_email("bob.builder@example.com "), "bob.builder@example.com")
        self.assertEqual(clean_email("demo.committee.002@example.com."), "demo.committee.002@example.com")

    def test_email_match_beats_name_mismatch(self):
        report = build_hr_reconciliation_report(self.parse_result)
        self.assertTrue(any(row.section == "NAME_MISMATCH" for row in report.name_mismatch))
        self.assertGreaterEqual(len(report.hr_in_db_matched), 3)

    def test_email_mismatch_reported_for_same_name_different_email(self):
        report = build_hr_reconciliation_report(self.parse_result)
        self.assertTrue(any(row.section == "EMAIL_MISMATCH" for row in report.email_mismatch))

    def test_hr_missing_in_db_reported(self):
        report = build_hr_reconciliation_report(self.parse_result)
        missing_emails = {row.hr_email for row in report.hr_missing_in_db}
        self.assertIn("new.person@example.com", missing_emails)

    def test_db_missing_in_hr_reported(self):
        report = build_hr_reconciliation_report(self.parse_result)
        self.assertTrue(any(row.db_email == "db.only@example.com" for row in report.db_missing_in_hr))

    def test_scope_mismatch_reported(self):
        wrong_unit_user = User.objects.create_user(
            username="cr2a_wrongunit",
            email="eece.hou@example.com",
            password="cr2a-pass",
        )
        StaffProfile.objects.create(
            user=wrong_unit_user,
            name="Mr. EECE Unit Head",
            email="eece.hou@example.com",
            branch=UtasBranch.MUSCAT,
            department=CANONICAL_ENGINEERING_DEPT,
            unit=CAE_UNIT,
            role=self.role_hou,
        )
        report = build_hr_reconciliation_report(parse_hr_roster_workbook(self.roster_path))
        self.assertTrue(any(row.section == "SCOPE_MISMATCH" for row in report.scope_mismatch))

    def test_hod_hou_marker_mismatch_reported(self):
        report = build_hr_reconciliation_report(self.parse_result)
        self.assertTrue(
            any(row.section == "ROLE_OR_TITLE_MISMATCH" for row in report.role_or_title_mismatch)
        )

    def test_command_does_not_create_profiles_or_users(self):
        before_users = User.objects.count()
        before_profiles = StaffProfile.objects.count()
        out = StringIO()
        call_command(
            "report_hr_roster_reconciliation",
            f"--roster={self.roster_path}",
            f"--output-dir={self.temp_dir.name}",
            stdout=out,
        )
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(StaffProfile.objects.count(), before_profiles)

    def test_csv_exports_have_required_columns(self):
        report = build_hr_reconciliation_report(self.parse_result)
        paths = export_hr_reconciliation_csvs(
            report,
            self.parse_result,
            export_dir=Path(self.temp_dir.name),
        )
        with open(paths["hr_missing"], encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            self.assertIn("hr_full_name", reader.fieldnames)

        with open(paths["unit_head_intake"], encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            self.assertIn("full_name", reader.fieldnames)
            self.assertIn("employee_id", reader.fieldnames)

    def test_committee_pdf_missing_person_found_via_hr_roster(self):
        StaffProfile.objects.filter(email="demo.committee.002@example.com").delete()
        User.objects.filter(email="demo.committee.002@example.com").delete()
        report = build_hr_reconciliation_report(self.parse_result)
        self.assertTrue(
            any(
                row.committee_source_name == "Dr. Demo Committee Person 002"
                and "HR" in row.status
                for row in report.committee_crosscheck
            )
        )

    def test_duplicate_names_exported_once_in_hr_missing_csv(self):
        report = build_hr_reconciliation_report(self.parse_result)
        paths = export_hr_reconciliation_csvs(
            report,
            self.parse_result,
            export_dir=Path(self.temp_dir.name),
        )
        with open(paths["hr_missing"], encoding="utf-8") as handle:
            names = [row["hr_full_name"] for row in csv.DictReader(handle)]
        self.assertEqual(len(names), len(set(names)))
