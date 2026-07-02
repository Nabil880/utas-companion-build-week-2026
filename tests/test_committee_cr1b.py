from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.accounts.committee_definitions import create_or_reuse_committee_from_definition
from apps.accounts.committee_linking import build_committee_link_report
from apps.accounts.models import Committee, CommitteeDefinition, Role, StaffProfile

User = get_user_model()

MUSCAT = "Muscat"
MUSCAT_LEGACY = "MUSCAT"
EECE_UNIT = "Electrical, Electronics & Computer Engineering"
EECE_SHORT = "EECE"
DEPT = "Department of Engineering & Technology"


class CommitteeCR1BTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_committee_definitions", stdout=StringIO())
        cls.qa_definition = CommitteeDefinition.objects.get(key="QUALITY_ASSURANCE_COMMITTEE")
        cls.assessment_definition = CommitteeDefinition.objects.get(key="ASSESSMENT_COMMITTEE")
        cls.curriculum_definition = CommitteeDefinition.objects.get(key="CURRICULUM_COMMITTEE")
        cls.role_hou = Role.objects.create(key="HOU", name="Head of Unit")
        cls.role_hod = Role.objects.create(key="HOD", name="Head of Department")
        cls.role_lecturer = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.hou_user = User.objects.create_user(
            username="cr1b_hou",
            email="cr1b_hou@example.com",
            password="cr1b-pass",
        )
        cls.hod_user = User.objects.create_user(
            username="cr1b_hod",
            email="cr1b_hod@example.com",
            password="cr1b-pass",
        )
        cls.superuser = User.objects.create_superuser(
            username="cr1b_super",
            email="cr1b_super@example.com",
            password="cr1b-pass",
        )
        StaffProfile.objects.create(
            user=cls.hou_user,
            name="CR1B HoU",
            email=cls.hou_user.email,
            role=cls.role_hou,
            branch=MUSCAT_LEGACY,
            unit=EECE_SHORT,
        )
        StaffProfile.objects.create(
            user=cls.hod_user,
            name="CR1B HoD",
            email=cls.hod_user.email,
            role=cls.role_hod,
            branch=MUSCAT_LEGACY,
            department=DEPT,
        )
        cls.staff_user = User.objects.create_user(
            username="cr1b_staff",
            email="cr1b_staff@example.com",
            password="cr1b-pass",
        )
        StaffProfile.objects.create(
            user=cls.staff_user,
            name="CR1B Staff",
            email=cls.staff_user.email,
            role=cls.role_lecturer,
            branch=MUSCAT_LEGACY,
            unit=EECE_SHORT,
        )

    def test_dry_run_linker_does_not_mutate(self):
        qa_committee = Committee.objects.create(
            name="QA Committee",
            scope_level="UNIT",
            branch=MUSCAT_LEGACY,
            unit=EECE_SHORT,
            department="",
            active=True,
        )
        before = qa_committee.definition_id
        report = build_committee_link_report()
        qa_committee.refresh_from_db()
        self.assertIsNone(before)
        self.assertIsNone(qa_committee.definition_id)
        self.assertEqual(len(report.linked), 1)
        self.assertEqual(report.linked[0].definition_key, "QUALITY_ASSURANCE_COMMITTEE")

    def test_apply_links_exact_and_alias_matches(self):
        curriculum = Committee.objects.create(
            name="Curriculum Committee",
            scope_level="UNIT",
            branch=MUSCAT,
            unit=EECE_UNIT,
            department="",
            active=True,
        )
        qa = Committee.objects.create(
            name="QA Committee",
            scope_level="UNIT",
            branch=MUSCAT_LEGACY,
            unit=EECE_SHORT,
            department="",
            active=True,
        )
        quality_assurance = Committee.objects.create(
            name="Quality Assurance",
            scope_level="DEPARTMENT",
            branch=MUSCAT,
            unit="",
            department=DEPT,
            active=True,
        )
        out = StringIO()
        call_command("link_existing_committees_to_definitions", "--apply", stdout=out)
        curriculum.refresh_from_db()
        qa.refresh_from_db()
        quality_assurance.refresh_from_db()
        self.assertEqual(curriculum.definition_id, self.curriculum_definition.pk)
        self.assertEqual(qa.definition_id, self.qa_definition.pk)
        self.assertEqual(quality_assurance.definition_id, self.qa_definition.pk)

    def test_apply_does_not_link_college_scope_mismatch(self):
        college_assessment = Committee.objects.create(
            name="Assessment Committee",
            scope_level="COLLEGE",
            branch=MUSCAT,
            unit="",
            department=DEPT,
            active=True,
        )
        call_command("link_existing_committees_to_definitions", "--apply", stdout=StringIO())
        college_assessment.refresh_from_db()
        self.assertIsNone(college_assessment.definition_id)
        report = build_committee_link_report()
        self.assertTrue(any(row.committee_id == college_assessment.pk for row in report.scope_mismatch))

    def test_ambiguous_matches_reported_and_skipped(self):
        other = CommitteeDefinition.objects.create(
            key="OTHER_QA_ALIAS",
            display_name="Other QA",
            definition_kind=CommitteeDefinition.KIND_COMMITTEE,
            default_scope_level="UNIT",
            aliases=["QA Committee"],
            active=True,
            sort_order=999,
        )
        committee = Committee.objects.create(
            name="QA Committee",
            scope_level="UNIT",
            branch=MUSCAT,
            unit=EECE_UNIT,
            department="",
            active=True,
        )
        report = build_committee_link_report()
        self.assertTrue(any(row.committee_id == committee.pk for row in report.ambiguous))
        call_command("link_existing_committees_to_definitions", "--apply", stdout=StringIO())
        committee.refresh_from_db()
        self.assertIsNone(committee.definition_id)
        other.delete()

    def test_hou_sees_definition_dropdown_not_free_text(self):
        self.client.login(username="cr1b_hou", password="cr1b-pass")
        response = self.client.get(reverse("committee_management"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="committee_definition_id"')
        self.assertNotContains(response, 'name="committee_name"')

    def test_hou_creates_committee_from_definition_in_own_scope(self):
        self.client.login(username="cr1b_hou", password="cr1b-pass")
        response = self.client.post(
            reverse("committee_management"),
            {
                "action": "create_committee",
                "committee_definition_id": self.assessment_definition.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Committee.objects.filter(
                definition=self.assessment_definition,
                scope_level="UNIT",
                branch__iexact="MUSCAT",
                unit=EECE_SHORT,
            ).exists()
        )

    def test_create_from_definition_reuses_legacy_alias_committee(self):
        legacy = Committee.objects.create(
            name="QA Committee",
            scope_level="UNIT",
            branch=MUSCAT_LEGACY,
            unit=EECE_SHORT,
            department="",
            active=True,
        )
        before_count = Committee.objects.count()
        committee, created, linked_legacy = create_or_reuse_committee_from_definition(
            definition=self.qa_definition,
            scope_level="UNIT",
            branch=MUSCAT_LEGACY,
            unit=EECE_SHORT,
            department="",
            created_by=self.hou_user,
        )
        self.assertFalse(created)
        self.assertTrue(linked_legacy)
        self.assertEqual(committee.pk, legacy.pk)
        self.assertEqual(committee.definition_id, self.qa_definition.pk)
        self.assertEqual(committee.name, "QA Committee")
        self.assertEqual(Committee.objects.count(), before_count)

    def test_superuser_can_create_custom_committee(self):
        self.client.login(username="cr1b_super", password="cr1b-pass")
        response = self.client.post(
            reverse("committee_management"),
            {
                "action": "create_committee",
                "creation_mode": "custom",
                "committee_name": "CECS Committee",
                "scope_level": "COLLEGE",
                "branch": MUSCAT,
                "department": DEPT,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Committee.objects.filter(
                name="CECS Committee",
                scope_level="COLLEGE",
                branch__iexact=MUSCAT,
                department=DEPT,
                definition__isnull=True,
            ).exists()
        )

    def test_linker_reports_unmatched_custom_committee(self):
        custom = Committee.objects.create(
            name="Department Innovation Board",
            scope_level="COLLEGE",
            branch=MUSCAT,
            unit="",
            department=DEPT,
            active=True,
        )
        report = build_committee_link_report()
        self.assertTrue(any(row.committee_id == custom.pk for row in report.unmatched))

    def test_linker_does_not_create_profiles_or_users(self):
        before_users = User.objects.count()
        before_profiles = StaffProfile.objects.count()
        call_command("link_existing_committees_to_definitions", stdout=StringIO())
        call_command("link_existing_committees_to_definitions", "--apply", stdout=StringIO())
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(StaffProfile.objects.count(), before_profiles)
