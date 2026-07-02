"""Committee branch normalization and branch-aware lookup (BS-1)."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.accounts.committee_branch_backfill import build_committee_branch_backfill_report
from apps.accounts.committee_branch_scope import (
    branches_equivalent,
    normalize_branch_value,
    resolve_unit_committee,
)
from apps.accounts.committee_definitions import create_or_reuse_committee_from_definition
from apps.accounts.models import Committee, CommitteeDefinition, CommitteeMembership, Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.permissions import user_is_assessment_committee_head

User = get_user_model()


class CommitteeBranchNormalizationHelperTests(TestCase):
    def test_normalize_branch_value_canonical_variants(self):
        self.assertEqual(normalize_branch_value("Muscat"), UtasBranch.MUSCAT)
        self.assertEqual(normalize_branch_value("MUSCAT"), UtasBranch.MUSCAT)
        self.assertEqual(normalize_branch_value(" muscat "), UtasBranch.MUSCAT)
        self.assertEqual(normalize_branch_value(""), "")
        self.assertEqual(normalize_branch_value(None), "")

    def test_branches_equivalent_matches_casing(self):
        self.assertTrue(branches_equivalent("Muscat", "MUSCAT"))
        self.assertTrue(branches_equivalent("", ""))
        self.assertFalse(branches_equivalent("Muscat", "Sohar"))
        self.assertFalse(branches_equivalent("Muscat", ""))


class CommitteeReuseBranchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_committee_definitions", stdout=StringIO())
        cls.definition = CommitteeDefinition.objects.get(key="CURRICULUM_COMMITTEE")
        cls.user = User.objects.create_user(
            username="bs1_creator",
            email="bs1@example.com",
            password="bs1-pass",
        )

    def test_create_reuse_does_not_duplicate_muscat_vs_muscats(self):
        existing = Committee.objects.create(
            name="Curriculum Committee",
            scope_level="UNIT",
            branch="Muscat",
            unit="EECE",
            department="",
            active=True,
        )
        committee, created, linked = create_or_reuse_committee_from_definition(
            definition=self.definition,
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            created_by=self.user,
        )
        self.assertFalse(created)
        self.assertEqual(committee.pk, existing.pk)
        self.assertEqual(Committee.objects.filter(name="Curriculum Committee", unit="EECE").count(), 1)

    def test_resolve_unit_committee_finds_muscats_with_muscat_branch(self):
        committee = Committee.objects.create(
            name="Assessment Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            active=True,
        )
        found = resolve_unit_committee(
            "Assessment Committee",
            unit="EECE",
            branch="Muscat",
        )
        self.assertEqual(found.pk, committee.pk)


class CommitteeManagementBranchScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hou = Role.objects.create(key="HOU", name="Head of Unit")
        cls.manager = User.objects.create_user(
            username="bs1_hou",
            email="bs1_hou@example.com",
            password="bs1-pass",
        )
        cls.staff = User.objects.create_user(
            username="bs1_staff",
            email="bs1_staff@example.com",
            password="bs1-pass",
        )
        StaffProfile.objects.create(
            user=cls.manager,
            name="HoU Manager",
            email=cls.manager.email,
            role=cls.role_hou,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.staff_profile = StaffProfile.objects.create(
            user=cls.staff,
            name="Staff Member",
            email=cls.staff.email,
            branch="Muscat",
            unit="EECE",
        )
        cls.committee = Committee.objects.create(
            name="QA Committee",
            scope_level="UNIT",
            branch="Muscat",
            unit="EECE",
            department="",
            active=True,
        )

    def test_hou_with_muscats_profile_sees_muscat_committee(self):
        self.client.login(username="bs1_hou", password="bs1-pass")
        response = self.client.get(reverse("committee_management"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "QA Committee")

    def test_hou_can_assign_staff_with_muscat_profile(self):
        self.client.login(username="bs1_hou", password="bs1-pass")
        response = self.client.post(
            reverse("committee_management"),
            {
                "action": "assign",
                "committee_id": self.committee.id,
                "staff_profile_id": self.staff_profile.id,
                "membership_role": "MEMBER",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            CommitteeMembership.objects.filter(
                committee=self.committee,
                staff_profile=self.staff_profile,
            ).exists()
        )


class InvigilationCommitteeBranchScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from apps.accounts.models import CommitteeDefinition

        cls.role = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.user = User.objects.create_user(
            username="bs1_ac_head",
            email="bs1_ac@example.com",
            password="bs1-pass",
        )
        cls.profile = StaffProfile.objects.create(
            user=cls.user,
            name="AC Head",
            email=cls.user.email,
            role=cls.role,
            unit="EECE",
            branch="Muscat",
        )
        definition, _ = CommitteeDefinition.objects.get_or_create(
            key="ASSESSMENT_COMMITTEE",
            defaults={
                "display_name": "Assessment Committee",
                "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
                "default_scope_level": "UNIT",
            },
        )
        cls.committee = Committee.objects.create(
            name="Assessment Committee",
            definition=definition,
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            active=True,
        )
        CommitteeMembership.objects.create(
            committee=cls.committee,
            staff_profile=cls.profile,
            role="HEAD",
        )
        cls.cycle = InvigilationCycle.objects.create(
            academic_year="2025-26",
            semester="Spring",
            branch="Muscat",
            unit="EECE",
            status=InvigilationCycle.STATUS_DRAFT,
            created_by=cls.user,
        )

    def test_ac_head_recognized_when_committee_branch_casing_differs(self):
        self.assertTrue(user_is_assessment_committee_head(self.user, cycle=self.cycle))


class CommitteeBranchBackfillCommandTests(TestCase):
    def test_dry_run_reports_candidates_and_updates_nothing(self):
        committee = Committee.objects.create(
            name="Test Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            active=True,
        )
        out = StringIO()
        call_command("report_committee_branch_backfill", stdout=out)
        committee.refresh_from_db()
        self.assertEqual(committee.branch, "MUSCAT")
        self.assertIn("DRY RUN — no records updated.", out.getvalue())
        self.assertIn("Normalization candidates: 1", out.getvalue())

    def test_apply_normalizes_safe_row(self):
        committee = Committee.objects.create(
            name="Normalize Me",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="MCE",
            department="",
            active=True,
        )
        out = StringIO()
        call_command("report_committee_branch_backfill", "--apply", stdout=out)
        committee.refresh_from_db()
        self.assertEqual(committee.branch, UtasBranch.MUSCAT)
        self.assertIn("Updated rows: 1", out.getvalue())

    def test_duplicate_group_reported_not_merged(self):
        c1 = Committee.objects.create(
            name="Dup Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="CAE",
            department="",
            active=True,
        )
        c2 = Committee.objects.create(
            name="Dup Committee",
            scope_level="UNIT",
            branch="Muscat",
            unit="CAE",
            department="",
            active=True,
        )
        report = build_committee_branch_backfill_report()
        self.assertEqual(len(report.duplicate_groups), 1)
        group_ids = set(report.duplicate_groups[0])
        self.assertEqual(group_ids, {c1.pk, c2.pk})
        out = StringIO()
        call_command("report_committee_branch_backfill", "--apply", stdout=out)
        c1.refresh_from_db()
        c2.refresh_from_db()
        self.assertEqual({c1.branch, c2.branch}, {"MUSCAT", "Muscat"})
