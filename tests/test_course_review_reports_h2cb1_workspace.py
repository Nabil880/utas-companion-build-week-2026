"""COURSE-WORKSPACE-H2C-B1 — Course Review & Reports workspace listing."""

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
from apps.course_workspace.models import CourseOffering
from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering
from apps.workflows.models import AuditLog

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


def _make_staff(username, *, name, role, branch=UtasBranch.MUSCAT, unit=UNIT):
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


class CourseReviewReportsH2CB1WorkspaceTests(TestCase):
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
        cls.term.term_label = "2026 Spring"
        cls.term.save(update_fields=["start_date", "end_date", "is_active", "term_label"])

        cls.course = Course.objects.create(
            code="EGCP1130",
            title="COMPUTER PROGRAMMING FOR ENGINEERING",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.cross_course = Course.objects.create(
            code="MECH1000",
            title="Cross Unit Course",
            department=DEPT,
            unit=OTHER_UNIT,
            specialization="Mechanical",
            branch=UtasBranch.MUSCAT,
            active=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="h2cb1w_super", email="h2cb1w.super@example.com", password="pass"
        )
        cls.hou = _make_staff("h2cb1w_hou", name="HoU", role=cls.role_hou)
        cls.qa_head = _make_staff("h2cb1w_qa", name="QA Head", role=cls.role_lecturer)
        cls.coord = _make_staff("h2cb1w_coord", name="Coord Person", role=cls.role_lecturer)
        cls.lecturer = _make_staff(
            "h2cb1w_lect", name="Lecturer Person", role=cls.role_lecturer
        )
        cls.instructor = _make_staff(
            "h2cb1w_inst", name="Instructor Person", role=cls.role_lecturer
        )
        cls.empty_qa = _make_staff(
            "h2cb1w_empty",
            name="Empty Scope QA",
            role=cls.role_lecturer,
            unit="Civil Engineering",
        )

        committee = Committee.objects.create(
            name="Quality Assurance Committee",
            scope_level="UNIT",
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department="",
            definition=_ensure_qa_definition(),
            active=True,
        )
        CommitteeMembership.objects.create(
            committee=committee,
            staff_profile=cls.qa_head.staff_profile,
            role="HEAD",
        )
        empty_committee = Committee.objects.create(
            name="Quality Assurance Committee Civil",
            scope_level="UNIT",
            branch=UtasBranch.MUSCAT,
            unit="Civil Engineering",
            department="",
            definition=_ensure_qa_definition(),
            active=True,
        )
        CommitteeMembership.objects.create(
            committee=empty_committee,
            staff_profile=cls.empty_qa.staff_profile,
            role="HEAD",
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
        assign_course_staff(
            offering=cls.offering,
            staff_profile=cls.lecturer.staff_profile,
            role="LECTURER",
            actor=cls.superuser,
        )
        assign_course_staff(
            offering=cls.offering,
            staff_profile=cls.instructor.staff_profile,
            role="INSTRUCTOR",
            actor=cls.superuser,
        )

        cls.cross_offering, _ = create_or_get_course_offering(
            course=cls.cross_course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=OTHER_UNIT,
            department=DEPT,
            specialization="Mechanical",
            actor=cls.superuser,
        )
        assign_course_staff(
            offering=cls.cross_offering,
            staff_profile=cls.coord.staff_profile,
            role="COORDINATOR",
            actor=cls.superuser,
        )

        cls.archived_course = Course.objects.create(
            code="ARCH9000",
            title="Archived Course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.archived_offering, _ = create_or_get_course_offering(
            course=cls.archived_course,
            term=cls.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            actor=cls.superuser,
        )
        cls.archived_offering.status = CourseOffering.Status.ARCHIVED
        cls.archived_offering.save(update_fields=["status"])

    def setUp(self):
        self.client = Client()

    def test_12_page_renders_for_qa_unit_coordinator(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Course Review &amp; Reports")

    def test_13_page_renders_for_hou(self):
        self.client.force_login(self.hou)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Course Review &amp; Reports")

    def test_14_shows_current_term_label(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertContains(resp, "2026 Spring")

    def test_15_groups_by_specialization(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertContains(resp, "Specialization: Computer Engineering")

    def test_16_groups_staff_under_course(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertContains(resp, "EGCP1130 — COMPUTER PROGRAMMING FOR ENGINEERING")
        self.assertContains(resp, "Coord Person")
        self.assertContains(resp, "Lecturer Person")
        self.assertContains(resp, "Instructor Person")

    def test_17_18_19_role_rows_appear(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertContains(resp, "Coordinator")
        self.assertContains(resp, "Lecturer")
        self.assertContains(resp, "Instructor")

    def test_20_instructor_display_uses_p_suffix(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertContains(resp, "EGCP1130P")

    def test_21_lecturer_display_without_p_suffix(self):
        self.client.force_login(self.qa_head)
        page = resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertEqual(page.status_code, 200)
        # Lecturer and coordinator use EGCP1130; instructor uses EGCP1130P.
        content = resp.content.decode()
        self.assertIn("EGCP1130", content)
        # Ensure lecturer row context exists with non-P code in table cells.
        self.assertRegex(content, r"Lecturer Person[\s\S]*?EGCP1130(?!P)")

    def test_22_23_evidence_score_and_result(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertContains(resp, "/ 100")
        # Result bands from score helper
        content = resp.content.decode()
        self.assertTrue(
            any(band in content for band in ("Exceed", "Meet", "Below")),
            msg="Expected a current evidence result band label",
        )

    def test_24_archived_offerings_excluded(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertNotContains(resp, "ARCH9000")

    def test_25_cross_unit_offerings_excluded(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertNotContains(resp, "MECH1000")

    def test_26_empty_state(self):
        self.client.force_login(self.empty_qa)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(
            resp,
            "No current-semester course evidence is available for this unit yet.",
        )

    def test_27_cfa_checklist_coming_next(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertContains(resp, "Course File Audit Checklist")
        self.assertContains(resp, "Coming next")

    def test_28_verify_results_action_present(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertContains(resp, "Verify Results")
        self.assertContains(
            resp, reverse("course_workspace:course_review_reports_add_to_verify")
        )

    def test_49_opening_reports_creates_no_audit(self):
        before = AuditLog.objects.count()
        self.client.force_login(self.qa_head)
        self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertEqual(AuditLog.objects.count(), before)

    def test_56_my_courses_still_renders_for_normal_staff(self):
        normal = _make_staff(
            "h2cb1w_normal", name="Normal", role=self.role_lecturer
        )
        self.client.force_login(normal)
        resp = self.client.get(reverse("course_workspace:my_courses"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "My Courses")
        self.assertNotContains(resp, "Course Review &amp; Reports")
