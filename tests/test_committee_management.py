from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Committee, CommitteeDefinition, CommitteeMembership, Role, StaffProfile


User = get_user_model()


class CommitteeManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hou = Role.objects.create(key="HOU", name="Head of Unit")
        cls.role_hod = Role.objects.create(key="HOD", name="Head of Department")
        cls.role_lecturer = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.manager = User.objects.create_user(
            username="committee_manager",
            email="manager@example.com",
            password="committee-pass",
        )
        cls.staff = User.objects.create_user(
            username="committee_staff",
            email="staff@example.com",
            password="committee-pass",
        )
        cls.outsider = User.objects.create_user(
            username="committee_outsider",
            email="outsider@example.com",
            password="committee-pass",
        )
        cls.hod_manager = User.objects.create_user(
            username="committee_hod",
            email="hod@example.com",
            password="committee-pass",
        )
        StaffProfile.objects.create(
            user=cls.manager,
            name="Committee Manager",
            email=cls.manager.email,
            role=cls.role_hou,
            branch="MUSCAT",
            unit="EECE",
        )
        StaffProfile.objects.create(
            user=cls.hod_manager,
            name="Department Manager",
            email=cls.hod_manager.email,
            role=cls.role_hod,
            branch="MUSCAT",
            department="Department of Engineering & Technology",
        )
        cls.staff_profile = StaffProfile.objects.create(
            user=cls.staff,
            name="Committee Staff",
            email=cls.staff.email,
            role=cls.role_lecturer,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.committee, _ = Committee.objects.get_or_create(
            name="QA Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            defaults={"active": True},
        )

    def test_hou_can_open_committee_management_and_assign_member(self):
        self.client.login(username="committee_manager", password="committee-pass")
        get_response = self.client.get(reverse("committee_management"))
        self.assertEqual(get_response.status_code, 200)
        self.assertContains(get_response, "Committee Management")

        post_response = self.client.post(
            reverse("committee_management"),
            {
                "action": "assign",
                "committee_id": self.committee.id,
                "staff_profile_id": self.staff_profile.id,
                "membership_role": "HEAD",
            },
        )
        self.assertEqual(post_response.status_code, 302)
        membership = CommitteeMembership.objects.get(committee=self.committee, staff_profile=self.staff_profile)
        self.assertEqual(membership.role, "HEAD")

    def test_plain_user_cannot_open_committee_management(self):
        self.client.login(username="committee_outsider", password="committee-pass")
        response = self.client.get(reverse("committee_management"))
        self.assertEqual(response.status_code, 403)

    def test_same_committee_name_allowed_across_different_scopes(self):
        unit_committee = Committee.objects.create(
            name="Curriculum Committee",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            active=True,
        )
        department_committee = Committee.objects.create(
            name="Curriculum Committee",
            scope_level="DEPARTMENT",
            branch="MUSCAT",
            unit="",
            department="Department of Engineering & Technology",
            active=True,
        )

        self.assertTrue(Committee.objects.filter(pk=unit_committee.pk, scope_level="UNIT").exists())
        self.assertTrue(Committee.objects.filter(pk=department_committee.pk, scope_level="DEPARTMENT").exists())

    def test_hod_creates_department_level_committee_for_own_department(self):
        call_command("seed_committee_definitions", stdout=__import__("io").StringIO())
        assessment = CommitteeDefinition.objects.get(key="ASSESSMENT_COMMITTEE")
        self.client.login(username="committee_hod", password="committee-pass")
        response = self.client.post(
            reverse("committee_management"),
            {
                "action": "create_committee",
                "committee_definition_id": assessment.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Committee.objects.filter(
                definition=assessment,
                scope_level="DEPARTMENT",
                branch__iexact="MUSCAT",
                department="Department of Engineering & Technology",
            ).exists()
        )
