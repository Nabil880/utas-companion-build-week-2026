from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.committee_reconciliation import (
    build_reconciliation_report,
    normalize_person_name,
)
from apps.accounts.committee_seed import eece_muscat_s2_2526
from apps.accounts.models import Committee, CommitteeDefinition, Role, StaffProfile

User = get_user_model()

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
MUSCAT = "Muscat"


class CommitteeCR1ATests(TestCase):
    def test_definition_seed_is_idempotent(self):
        out1 = StringIO()
        out2 = StringIO()
        call_command("seed_committee_definitions", stdout=out1)
        first_count = CommitteeDefinition.objects.count()
        call_command("seed_committee_definitions", stdout=out2)
        self.assertEqual(CommitteeDefinition.objects.count(), first_count)
        self.assertIn("created=", out1.getvalue())

    def test_definition_keys_are_unique(self):
        call_command("seed_committee_definitions", stdout=StringIO())
        keys = list(CommitteeDefinition.objects.values_list("key", flat=True))
        self.assertEqual(len(keys), len(set(keys)))

    def test_core_pdf_definitions_exist(self):
        call_command("seed_committee_definitions", stdout=StringIO())
        for key in (
            "QUALITY_ASSURANCE_COMMITTEE",
            "ASSESSMENT_COMMITTEE",
            "CURRICULUM_COMMITTEE",
            "EJADA_COORDINATOR",
            "LAB_INCHARGE",
        ):
            self.assertTrue(CommitteeDefinition.objects.filter(key=key).exists())

    def test_aliases_include_known_variants(self):
        call_command("seed_committee_definitions", stdout=StringIO())
        qa = CommitteeDefinition.objects.get(key="QUALITY_ASSURANCE_COMMITTEE")
        aliases = {item.casefold() for item in qa.aliases}
        self.assertIn("qa committee", aliases)
        self.assertIn("quality assurance", aliases)

        assessment = CommitteeDefinition.objects.get(key="ASSESSMENT_COMMITTEE")
        self.assertIn("assessment committee", {a.casefold() for a in assessment.aliases})

    def test_committee_definition_fk_nullable_legacy_committee_valid(self):
        committee = Committee.objects.create(
            name="Legacy Custom Committee",
            scope_level="UNIT",
            branch=MUSCAT,
            unit=EECE_UNIT,
            department="",
            active=True,
        )
        self.assertIsNone(committee.definition_id)
        committee.refresh_from_db()
        self.assertEqual(committee.name, "Legacy Custom Committee")

    def test_reconciliation_reports_matched_when_branch_and_unit_match(self):
        user = User.objects.create_user(username="cr1a_match", email="cr1a_match@example.com", password="x")
        StaffProfile.objects.create(
            user=user,
            name="Dr. Demo Committee Person 002",
            email=user.email,
            branch=MUSCAT,
            unit=EECE_UNIT,
            department="Engineering & Technology",
        )
        report = build_reconciliation_report(eece_muscat_s2_2526)
        matched_names = {row.source_name for row in report.matched}
        self.assertIn("Dr. Demo Committee Person 002", matched_names)

    def test_reconciliation_reports_missing_profiles(self):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        self.assertGreater(len(report.missing_profile), 0)

    def test_reconciliation_reports_ambiguous_matches(self):
        user_a = User.objects.create_user(username="cr1a_amb_a", email="cr1a_amb_a@example.com", password="x")
        user_b = User.objects.create_user(username="cr1a_amb_b", email="cr1a_amb_b@example.com", password="x")
        StaffProfile.objects.create(
            user=user_a,
            name="Mr. Demo Committee Person 001",
            email=user_a.email,
            branch=MUSCAT,
            unit=EECE_UNIT,
        )
        StaffProfile.objects.create(
            user=user_b,
            name="Mr. Demo Committee Person 001",
            email=user_b.email,
            branch=MUSCAT,
            unit=EECE_UNIT,
        )
        report = build_reconciliation_report(eece_muscat_s2_2526)
        self.assertGreater(len(report.ambiguous), 0)

    def test_reconciliation_reports_scope_mismatch_for_wrong_branch(self):
        user = User.objects.create_user(username="cr1a_scope", email="cr1a_scope@example.com", password="x")
        StaffProfile.objects.create(
            user=user,
            name="Dr. Demo Committee Person 002",
            email=user.email,
            branch="Shinas",
            unit=EECE_UNIT,
        )
        report = build_reconciliation_report(eece_muscat_s2_2526)
        self.assertTrue(any(row.source_name == "Dr. Demo Committee Person 002" for row in report.scope_mismatch))

    def test_blank_branch_does_not_match_muscat_seed(self):
        user = User.objects.create_user(username="cr1a_blank", email="cr1a_blank@example.com", password="x")
        StaffProfile.objects.create(
            user=user,
            name="Dr. Demo Committee Person 002",
            email=user.email,
            branch="",
            unit=EECE_UNIT,
        )
        report = build_reconciliation_report(eece_muscat_s2_2526)
        self.assertFalse(any(row.source_name == "Dr. Demo Committee Person 002" for row in report.matched))

    def test_reconciliation_does_not_create_profiles_or_users(self):
        before_users = User.objects.count()
        before_profiles = StaffProfile.objects.count()
        call_command("report_committee_seed_reconciliation", stdout=StringIO())
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(StaffProfile.objects.count(), before_profiles)

    def test_normalize_person_name_strips_titles(self):
        self.assertEqual(normalize_person_name("Dr. Demo Committee Person 002"), "demo committee person 002")

    def test_existing_committee_mapping_section_present(self):
        Committee.objects.create(
            name="Assessment Committee",
            scope_level="UNIT",
            branch=MUSCAT,
            unit=EECE_UNIT,
            department="",
            active=True,
        )
        call_command("seed_committee_definitions", stdout=StringIO())
        report = build_reconciliation_report(eece_muscat_s2_2526)
        self.assertTrue(report.mapping_matches or report.mapping_unlinked)
