from __future__ import annotations

from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.exams_invigilation.staff_profile_reconciliation import (
    build_reconciliation_report,
    format_verbose_matched_by_email_table,
    format_verbose_safe_create_table,
    parse_teams_staff_export,
    run_staff_profile_reconciliation,
)
from apps.workflows.models import AuditLog

User = get_user_model()

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "teams_staff_reconciliation_sample.txt"


class InvigilationStaffProfileReconciliationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superuser = User.objects.create_superuser(
            username="invig_reconcile_admin",
            email="invig_reconcile_admin@example.com",
            password="testpass123",
        )
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.existing_user = User.objects.create_user(
            username="sample.alpha",
            email="sample.alpha@example.com",
            password="testpass123",
        )
        cls.existing_profile = StaffProfile.objects.create(
            user=cls.existing_user,
            name="Dr. Sample Alpha Person",
            email="sample.alpha@example.com",
            role=role,
            unit="Civil & Architectural Engineering",
            department="Engineering & Technology",
            branch="Muscat",
        )

    def test_parse_teams_fixture_extracts_two_entries(self):
        text = FIXTURE_PATH.read_text(encoding="utf-8")
        entries = parse_teams_staff_export(text)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].email, "sample.alpha@example.com")
        self.assertEqual(entries[1].email, "sample.beta.newhire@example.com")

    def test_dry_run_matches_existing_profile_by_email(self):
        text = FIXTURE_PATH.read_text(encoding="utf-8")
        report = build_reconciliation_report(parse_teams_staff_export(text))
        matched = [row for row in report.outcomes if row.status == "MATCHED_BY_EMAIL"]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0].profile_id, self.existing_profile.pk)

    def test_dry_run_identifies_missing_profile_for_new_email(self):
        text = FIXTURE_PATH.read_text(encoding="utf-8")
        report = build_reconciliation_report(parse_teams_staff_export(text))
        safe = [row for row in report.outcomes if row.status == "SAFE_TO_CREATE"]
        self.assertEqual(len(safe), 1)
        self.assertEqual(safe[0].email, "sample.beta.newhire@example.com")

    def test_dry_run_creates_no_records(self):
        before_users = User.objects.count()
        before_profiles = StaffProfile.objects.count()
        report = run_staff_profile_reconciliation(
            input_path=FIXTURE_PATH,
            apply=False,
            actor=self.superuser,
        )
        self.assertEqual(report.summary.created, 0)
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(StaffProfile.objects.count(), before_profiles)
        self.assertTrue(
            AuditLog.objects.filter(action="INVIGILATION_STAFF_PROFILE_RECONCILIATION_DRY_RUN").exists()
        )

    def test_apply_creates_missing_user_and_profile(self):
        report = run_staff_profile_reconciliation(
            input_path=FIXTURE_PATH,
            apply=True,
            actor=self.superuser,
        )
        self.assertEqual(report.summary.created, 1)
        profile = StaffProfile.objects.filter(email="sample.beta.newhire@example.com").first()
        self.assertIsNotNone(profile)
        self.assertEqual(profile.unit, "Mechanical & Chemical Engineering")
        self.assertEqual(profile.branch, "Muscat")
        user = User.objects.get(email="sample.beta.newhire@example.com")
        self.assertFalse(user.has_usable_password())
        self.assertTrue(AuditLog.objects.filter(action="INVIGILATION_STAFF_PROFILE_CREATED").exists())

    def test_apply_skips_duplicate_email_on_second_run(self):
        run_staff_profile_reconciliation(input_path=FIXTURE_PATH, apply=True, actor=self.superuser)
        second = run_staff_profile_reconciliation(input_path=FIXTURE_PATH, apply=True, actor=self.superuser)
        self.assertEqual(second.summary.created, 0)
        self.assertGreaterEqual(second.summary.matched_by_email, 1)

    def test_management_command_dry_run(self):
        call_command("reconcile_invigilation_staff_profiles", str(FIXTURE_PATH), "--dry-run")

    def test_gitignore_excludes_local_teams_input_file(self):
        gitignore = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("staff_profile_reconciliation_input.txt", gitignore)

    def test_verbose_matched_by_email_table_includes_profile_fields(self):
        text = FIXTURE_PATH.read_text(encoding="utf-8")
        report = build_reconciliation_report(parse_teams_staff_export(text))
        table = format_verbose_matched_by_email_table(report)
        self.assertIn("sample.alpha@example.com", table)
        self.assertIn("EXISTS_NO_CHANGE", table)
        self.assertIn(str(self.existing_profile.pk), table)

    def test_verbose_safe_create_table_lists_create_action(self):
        text = FIXTURE_PATH.read_text(encoding="utf-8")
        report = build_reconciliation_report(parse_teams_staff_export(text))
        table = format_verbose_safe_create_table(report)
        self.assertIn("sample.beta.newhire@example.com", table)
        self.assertIn("CREATE_USER_AND_STAFF_PROFILE", table)

    def test_apply_only_safe_skips_manual_review_status(self):
        report = run_staff_profile_reconciliation(
            input_path=FIXTURE_PATH,
            apply=True,
            only_safe=True,
            actor=self.superuser,
        )
        manual = [row for row in report.outcomes if row.status == "NEEDS_MANUAL_REVIEW"]
        self.assertEqual(report.summary.created, 1)
        self.assertEqual(len(manual), 0)
