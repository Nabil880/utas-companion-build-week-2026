from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.committee_reconciliation import (
    build_reconciliation_report,
    split_combined_holder_names,
    unique_person_key,
)
from apps.accounts.committee_seed import eece_muscat_s2_2526
from apps.accounts.committee_seed.metadata import (
    CATEGORY_DEPARTMENT_COMMITTEE,
    CATEGORY_UNIT_COMMITTEE,
    is_department_designation,
)
from apps.accounts.models import Role, StaffProfile

User = get_user_model()

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
MUSCAT = "Muscat"


class CommitteeCR1CTests(TestCase):
    def test_assignment_row_count_exceeds_unique_person_count(self):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        self.assertGreater(report.summary.total_assignment_rows, report.summary.total_unique_people)

    def test_repeated_name_counts_once_in_unique_missing(self):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        missing_names = [row.source_name for row in report.missing_profile_unique_people]
        self.assertEqual(len(missing_names), len(set(missing_names)))
        repeated_rows = [
            row
            for row in report.missing_profile_assignments
            if "Demo Committee Person 002" in row.source_name
        ]
        self.assertGreater(len(repeated_rows), 0)
        repeated_unique = [
            row for row in report.missing_profile_unique_people if "Demo Committee Person 002" in row.source_name
        ]
        self.assertEqual(len(repeated_unique), 1)

    def test_department_designation_rows_excluded_from_unit_readiness(self):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        dept_rows = report.excluded_department_level
        self.assertEqual(len(dept_rows), 4)
        self.assertTrue(any("Dept QAC Head" in row.source_designation for row in dept_rows))
        self.assertTrue(
            all(not row.include_in_unit_membership_seed for row in dept_rows)
        )
        self.assertTrue(all(not row.ejada_relevant for row in dept_rows))
        unit_buckets = (
            report.matched_assignments
            + report.missing_profile_assignments
            + report.ambiguous_assignments
            + report.scope_mismatch_assignments
            + report.no_linked_user_assignments
        )
        dept_keys = {
            (row.source_name, row.assignment_label, row.source_designation) for row in dept_rows
        }
        unit_keys = {
            (row.source_name, row.assignment_label, row.source_designation) for row in unit_buckets
        }
        self.assertFalse(dept_keys & unit_keys)
        self.assertGreaterEqual(report.summary.unique_people_department_excluded, 1)

    def test_department_level_rows_preserved_in_seed_data(self):
        qa_block = next(
            block
            for block in eece_muscat_s2_2526.COMMITTEE_ASSIGNMENTS
            if block["definition_key"] == "QUALITY_ASSURANCE_COMMITTEE"
        )
        dept_head = next(
            member for member in qa_block["members"] if member.get("source_designation") == "Dept QAC Head"
        )
        self.assertEqual(dept_head["category"], CATEGORY_DEPARTMENT_COMMITTEE)
        self.assertFalse(dept_head["include_in_unit_membership_seed"])
        self.assertTrue(is_department_designation("Dept. CECS Head"))

    def test_split_combined_lab_holder_cells(self):
        self.assertEqual(
            split_combined_holder_names("Demo Committee Person 068 + Mr. Demo Committee Person 049"),
            ["Demo Committee Person 068", "Mr. Demo Committee Person 049"],
        )
        self.assertEqual(
            split_combined_holder_names("Demo Committee Person 069 + Mr. Demo Committee Person 043"),
            ["Demo Committee Person 069", "Mr. Demo Committee Person 043"],
        )
        report = build_reconciliation_report(eece_muscat_s2_2526)
        machines_rows = [
            row
            for row in report.excluded_non_committee_optional
            if "CE008" in row.assignment_label
        ]
        self.assertEqual(len(machines_rows), 2)
        self.assertTrue(any(row.source_name == "Demo Committee Person 068" for row in machines_rows))
        self.assertTrue(any("Person 049" in row.source_name for row in machines_rows))

    def test_reconciliation_does_not_create_profiles_or_users(self):
        before_users = User.objects.count()
        before_profiles = StaffProfile.objects.count()
        call_command("report_committee_seed_reconciliation", stdout=StringIO())
        build_reconciliation_report(eece_muscat_s2_2526)
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(StaffProfile.objects.count(), before_profiles)

    def test_summary_section_present_in_command_output(self):
        out = StringIO()
        call_command("report_committee_seed_reconciliation", stdout=out)
        text = out.getvalue()
        self.assertIn("## SUMMARY", text)
        self.assertIn("total unique source people=", text)
        self.assertIn("MISSING_PROFILE_UNIQUE_PEOPLE", text)
        self.assertIn("EXCLUDED_DEPARTMENT_LEVEL", text)

    def test_unit_committee_member_metadata_defaults(self):
        qa_block = next(
            block
            for block in eece_muscat_s2_2526.COMMITTEE_ASSIGNMENTS
            if block["definition_key"] == "QUALITY_ASSURANCE_COMMITTEE"
        )
        unit_member = next(
            member for member in qa_block["members"] if member["name"] == "Ms. Demo Committee Person 005"
        )
        self.assertEqual(unit_member["category"], CATEGORY_UNIT_COMMITTEE)
        self.assertTrue(unit_member["include_in_unit_membership_seed"])
        self.assertTrue(unit_member["ejada_relevant"])

    def test_unique_person_key_uses_normalized_name(self):
        self.assertEqual(
            unique_person_key("Dr. Demo Committee Person 002"),
            unique_person_key("Demo Committee Person 002"),
        )
