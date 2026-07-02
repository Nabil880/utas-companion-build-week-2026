from __future__ import annotations

import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Committee, CommitteeDefinition, CommitteeMembership, Role, StaffProfile
from apps.exams_invigilation.models import InvigilationCycle

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_BRANCH = "Muscat"


def _ensure_assessment_committee_definition() -> CommitteeDefinition:
    definition, _ = CommitteeDefinition.objects.get_or_create(
        key="ASSESSMENT_COMMITTEE",
        defaults={
            "display_name": "Assessment Committee",
            "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
            "default_scope_level": "UNIT",
            "sort_order": 100,
        },
    )
    return definition


def _create_ac_head_user(username: str = "invig_ac_head") -> User:
    role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
    user = User.objects.create_user(username=username, email=f"{username}@example.com", password="testpass123")
    profile = StaffProfile.objects.create(
        user=user,
        name="AC Head User",
        email=f"{username}@example.com",
        role=role,
        unit=SHARED_UNIT,
        department="Engineering & Technology",
        branch=SHARED_BRANCH,
    )
    definition = _ensure_assessment_committee_definition()
    committee, _ = Committee.objects.get_or_create(
        name="Assessment Committee",
        scope_level="UNIT",
        branch=SHARED_BRANCH,
        unit=SHARED_UNIT,
        department="",
        defaults={"definition": definition, "active": True},
    )
    if committee.definition_id is None:
        committee.definition = definition
        committee.save(update_fields=["definition"])
    CommitteeMembership.objects.get_or_create(
        committee=committee,
        staff_profile=profile,
        defaults={"role": "HEAD"},
    )
    return user


def _create_staff_user(username: str, name: str) -> User:
    role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
    user = User.objects.create_user(username=username, email=f"{username}@example.com", password="testpass123")
    StaffProfile.objects.create(
        user=user,
        name=name,
        email=f"{username}@example.com",
        role=role,
        unit=SHARED_UNIT,
        department="Engineering & Technology",
        branch=SHARED_BRANCH,
    )
    return user


class InvigilationPermissionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head_user()
        cls.lecturer = _create_staff_user("invig_lecturer", "Lecturer Only")

    def test_ac_head_can_access_cycle_list(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:cycle_list"))
        self.assertEqual(resp.status_code, 200)

    def test_lecturer_cannot_access_cycle_list(self):
        client = Client()
        client.force_login(self.lecturer)
        resp = client.get(reverse("exams_invigilation:cycle_list"))
        self.assertEqual(resp.status_code, 403)

    def test_lecturer_can_access_module_home(self):
        client = Client()
        client.force_login(self.lecturer)
        resp = client.get(reverse("exams_invigilation:home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Exams & Invigilation Duties")

    def test_ac_head_can_create_cycle(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.post(
            reverse("exams_invigilation:cycle_create"),
            {"exam_type": InvigilationCycle.EXAM_TYPE_FINAL},
        )
        self.assertEqual(resp.status_code, 302)
        cycle = InvigilationCycle.objects.get(
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
        )
        self.assertEqual(cycle.status, InvigilationCycle.STATUS_DRAFT)
        self.assertEqual(cycle.created_by_id, self.ac_head.id)
        self.assertIn("Final Exams", cycle.title)

    def test_dashboard_tile_visible_for_staff(self):
        client = Client()
        client.force_login(self.lecturer)
        resp = client.get(reverse("dashboard_home"))
        self.assertContains(resp, "Exams & Invigilation Duties", html=False)
        self.assertContains(resp, reverse("exams_invigilation:home"))
