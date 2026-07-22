import csv
import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.committee_missing_profiles_export import (
    CSV_COLUMNS,
    build_missing_profile_export_rows,
    export_missing_profiles_template,
)
from apps.accounts.committee_reconciliation import build_reconciliation_report
from apps.accounts.committee_seed import eece_muscat_s2_2526
from apps.accounts.models import StaffProfile

User = get_user_model()

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
MUSCAT = "Muscat"

LIVE_MATCHED_STAFF = [
    ("cr1d_demo_005", "Demo Committee Person 005", "Ms. Demo Committee Person 005"),
    ("cr1d_demo_019", "Demo Committee Person 019", "Dr. Demo Committee Person 019"),
    ("cr1d_demo_034", "Demo Committee Person 034", "Mr. Demo Committee Person 034"),
    ("cr1d_demo_012", "Demo Committee Person 012", "Dr. Demo Committee Person 012"),
    ("cr1d_demo_010", "Demo Committee Person 010", "Dr. Demo Committee Person 010"),
    ("cr1d_demo_040", "Demo Committee Person 040", "Ms. Demo Committee Person 040"),
    ("cr1d_demo_020", "Demo Committee Person 020", "Mr. Demo Committee Person 020"),
    ("cr1d_demo_017", "Demo Committee Person 017", "Ms. Demo Committee Person 017"),
    ("cr1d_demo_053", "Demo Committee Person 053", "Dr. Demo Committee Person 053"),
    ("cr1d_demo_039", "Demo Committee Person 039", "Mr. Demo Committee Person 039"),
    ("cr1d_demo_028", "Demo Committee Person 028", "Mr. Demo Committee Person 028"),
    ("cr1d_demo_033", "Demo Committee Person 033", "Dr. Demo Committee Person 033"),
    ("cr1d_demo_031", "Demo Committee Person 031", "Mr. Demo Committee Person 031"),
    ("cr1d_demo_001", "Demo Committee Person 001", "Mr. Demo Committee Person 001"),
]


class CommitteeCR1DTests(TestCase):
    def _seed_live_matched_profiles(self):
        for username, _canonical, display_name in LIVE_MATCHED_STAFF:
            user = User.objects.create_user(
                username=username,
                email=f"{username}@example.com",
                password="cr1d-pass",
            )
            StaffProfile.objects.create(
                user=user,
                name=display_name,
                email=user.email,
                branch=MUSCAT,
                unit=EECE_UNIT,
            )

    def test_export_matches_reconciliation_missing_unique_count(self):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        rows = build_missing_profile_export_rows(report)
        self.assertEqual(len(rows), len(report.missing_profile_unique_people))

    def test_live_style_export_has_thirty_nine_missing_unique_profiles(self):
        self._seed_live_matched_profiles()
        with tempfile.TemporaryDirectory() as tmp:
            result = export_missing_profiles_template(
                eece_muscat_s2_2526,
                output_path=Path(tmp) / "missing.csv",
            )
        self.assertEqual(result.exported_count, 39)

    def test_export_excludes_department_level_rows_by_default(self):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        rows = build_missing_profile_export_rows(report)
        exported_names = {row["source_name"] for row in rows}
        for dept_only_name in ("Dr. Demo Committee Person 008", "Dr. Demo Committee Person 044"):
            self.assertNotIn(dept_only_name, exported_names)

    def test_export_excludes_coordinator_lab_only_by_default(self):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        default_rows = build_missing_profile_export_rows(report)
        default_names = {row["source_name"] for row in default_rows}
        coord_only_name = "Mr. Demo Committee Person 060"
        self.assertTrue(
            any(
                row.source_name == coord_only_name and row.category == "COORDINATOR"
                for row in report.excluded_non_committee_optional
                if row.status == "MISSING_PROFILE"
            )
        )
        self.assertNotIn(coord_only_name, default_names)
        with tempfile.TemporaryDirectory() as tmp:
            extended = export_missing_profiles_template(
                eece_muscat_s2_2526,
                output_path=Path(tmp) / "extended.csv",
                include_coordinators=True,
            )
        self.assertGreater(extended.exported_count, len(default_rows))

    def test_include_coordinators_flag_adds_missing_coordinator_people(self):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        base = build_missing_profile_export_rows(report)
        extended = build_missing_profile_export_rows(report, include_coordinators=True)
        self.assertGreater(len(extended), len(base))

    def test_duplicate_source_names_appear_once(self):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        rows = build_missing_profile_export_rows(report)
        normalized = [row["normalized_name"] for row in rows]
        self.assertEqual(len(normalized), len(set(normalized)))

    def test_csv_has_required_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.csv"
            export_missing_profiles_template(eece_muscat_s2_2526, output_path=path)
            with path.open(encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(reader.fieldnames, CSV_COLUMNS)

    def test_command_prints_export_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = StringIO()
            call_command(
                "export_committee_missing_profiles_template",
                f"--output={Path(tmp) / 'missing.csv'}",
                stdout=out,
            )
            text = out.getvalue()
            self.assertIn("Exported", text)
            self.assertIn("Fill email, designation, and office", text)
            self.assertIn("Do not edit source_name", text)

    def test_command_does_not_create_profiles_or_users(self):
        before_users = User.objects.count()
        before_profiles = StaffProfile.objects.count()
        with tempfile.TemporaryDirectory() as tmp:
            call_command(
                "export_committee_missing_profiles_template",
                f"--output={Path(tmp) / 'missing.csv'}",
                stdout=StringIO(),
            )
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(StaffProfile.objects.count(), before_profiles)

    def test_intake_columns_left_blank_for_manual_fill(self):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        rows = build_missing_profile_export_rows(report)
        self.assertTrue(rows)
        first = rows[0]
        for column in ("email", "designation", "office", "employee_id", "notes"):
            self.assertEqual(first[column], "")
