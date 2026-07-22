"""COURSE-WORKSPACE-H2C-B1 — Course Review & Reports permissions."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import (
    Committee,
    CommitteeDefinition,
    CommitteeMembership,
    Role,
    StaffProfile,
)
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.qa_review_permissions import (
    can_access_course_review_reports,
    is_quality_assurance_unit_coordinator,
)
from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
OTHER_UNIT = "Mechanical Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


def _ensure_qa_definition() -> CommitteeDefinition:
    definition, _ = CommitteeDefinition.objects.get_or_create(
        key="QUALITY_ASSURANCE_COMMITTEE",
        defaults={
            "display_name": "Quality Assurance Committee",
            "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
            "default_scope_level": "UNIT",
            "sort_order": 10,
        },
    )
    return definition


def _make_staff(
    username: str,
    *,
    name: str,
    role: Role,
    branch=UtasBranch.MUSCAT,
    unit: str = UNIT,
) -> User:
    user = User.objects.create_user(
        username=username, email=f"{username}@example.com", password="pass"
    )
    StaffProfile.objects.create(
        user=user,
        name=name,
        email=f"{username}@example.com",
        role=role,
        branch=branch,
        unit=unit,
        department=DEPT,
        specialization=SPEC,
    )
    return user


def _qa_committee(*, branch=UtasBranch.MUSCAT, unit: str = UNIT) -> Committee:
    definition = _ensure_qa_definition()
    committee, _ = Committee.objects.get_or_create(
        name="Quality Assurance Committee",
        scope_level="UNIT",
        branch=branch,
        unit=unit,
        department="",
        defaults={"definition": definition, "active": True},
    )
    if committee.definition_id is None:
        committee.definition = definition
        committee.save(update_fields=["definition"])
    if not committee.active:
        committee.active = True
        committee.save(update_fields=["active"])
    return committee


class CourseReviewReportsH2CB1PermissionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        today = timezone.localdate()
        cls.term, _ = AcademicTermSequence.objects.get_or_create(
            year=2026,
            term_code=AcademicTermSequence.TERM_SPRING,
            defaults={
                "term_label": "2026 Spring",
                "semester_number": 69,
                "sort_order": 69,
                "is_active": True,
            },
        )
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None, end_date=None
        )
        cls.term.start_date = today - timedelta(days=7)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

        cls.course = Course.objects.create(
            code="H2CB1130",
            title="COMPUTER PROGRAMMING FOR ENGINEERING",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="h2cb1_super", email="h2cb1.super@example.com", password="pass"
        )
        cls.hou = _make_staff("h2cb1_hou", name="HoU EECE", role=cls.role_hou)
        cls.qa_head = _make_staff("h2cb1_qa_head", name="Demo QA Lead", role=cls.role_lecturer)
        cls.qa_member = _make_staff(
            "h2cb1_qa_member", name="QA Member", role=cls.role_lecturer
        )
        cls.normal = _make_staff("h2cb1_staff", name="Normal Staff", role=cls.role_lecturer)
        cls.coord = _make_staff("h2cb1_coord", name="Course Coord", role=cls.role_lecturer)
        cls.qa_other_unit = _make_staff(
            "h2cb1_qa_other",
            name="Other Unit QA Head",
            role=cls.role_lecturer,
            unit=OTHER_UNIT,
        )

        committee = _qa_committee()
        CommitteeMembership.objects.get_or_create(
            committee=committee,
            staff_profile=cls.qa_head.staff_profile,
            defaults={"role": "HEAD"},
        )
        CommitteeMembership.objects.get_or_create(
            committee=committee,
            staff_profile=cls.qa_member.staff_profile,
            defaults={"role": "MEMBER"},
        )
        other_committee = _qa_committee(unit=OTHER_UNIT)
        CommitteeMembership.objects.get_or_create(
            committee=other_committee,
            staff_profile=cls.qa_other_unit.staff_profile,
            defaults={"role": "HEAD"},
        )

        cls.offering, _ = create_or_get_course_offering(
            course=cls.course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            actor=cls.superuser,
        )
        assign_course_staff(
            offering=cls.offering,
            staff_profile=cls.coord.staff_profile,
            role="COORDINATOR",
            actor=cls.superuser,
        )

        cls.inactive_qa = _make_staff(
            "h2cb1_qa_inactive", name="Inactive QA Head", role=cls.role_lecturer
        )
        inactive_committee = Committee.objects.create(
            name="Quality Assurance Committee Inactive",
            scope_level="UNIT",
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department="",
            definition=_ensure_qa_definition(),
            active=False,
        )
        CommitteeMembership.objects.create(
            committee=inactive_committee,
            staff_profile=cls.inactive_qa.staff_profile,
            role="HEAD",
        )

    def setUp(self):
        self.client = Client()

    def _my_courses(self, user):
        self.client.force_login(user)
        return self.client.get(reverse("course_workspace:my_courses"))

    def test_01_superuser_sees_button(self):
        resp = self._my_courses(self.superuser)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Course Review &amp; Reports")
        self.assertContains(resp, reverse("course_workspace:course_review_reports"))

    def test_02_hou_sees_button(self):
        resp = self._my_courses(self.hou)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Course Review &amp; Reports")

    def test_03_qa_committee_head_sees_button(self):
        resp = self._my_courses(self.qa_head)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Course Review &amp; Reports")

    def test_04_qa_committee_member_does_not_see_button(self):
        resp = self._my_courses(self.qa_member)
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Course Review &amp; Reports")

    def test_05_normal_staff_does_not_see_button(self):
        resp = self._my_courses(self.normal)
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Course Review &amp; Reports")

    def test_06_course_coordinator_without_hou_qa_does_not_see_button(self):
        resp = self._my_courses(self.coord)
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Course Review &amp; Reports")

    def test_07_qa_head_other_unit_cannot_access_this_unit(self):
        self.assertFalse(
            can_access_course_review_reports(
                self.qa_other_unit, branch=UtasBranch.MUSCAT, unit=UNIT
            )
        )
        self.assertTrue(
            can_access_course_review_reports(
                self.qa_other_unit, branch=UtasBranch.MUSCAT, unit=OTHER_UNIT
            )
        )
        self.client.force_login(self.qa_other_unit)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertEqual(resp.status_code, 200)
        # Other-unit head may open page but must not see this unit's course.
        self.assertNotContains(resp, "H2CB1130")

    def test_08_direct_url_denied_for_unauthorized(self):
        self.client.force_login(self.normal)
        for name in (
            "course_workspace:course_review_reports",
            "course_workspace:course_review_reports_verify_queue",
        ):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 403, msg=name)

    def test_09_qa_head_resolves_as_unit_coordinator(self):
        self.assertTrue(
            is_quality_assurance_unit_coordinator(
                self.qa_head, branch=UtasBranch.MUSCAT, unit=UNIT
            )
        )

    def test_10_qa_member_does_not_resolve_as_unit_coordinator(self):
        self.assertFalse(
            is_quality_assurance_unit_coordinator(
                self.qa_member, branch=UtasBranch.MUSCAT, unit=UNIT
            )
        )

    def test_11_inactive_committee_does_not_grant_access(self):
        self.assertFalse(
            is_quality_assurance_unit_coordinator(
                self.inactive_qa, branch=UtasBranch.MUSCAT, unit=UNIT
            )
        )
        self.assertFalse(can_access_course_review_reports(self.inactive_qa))
