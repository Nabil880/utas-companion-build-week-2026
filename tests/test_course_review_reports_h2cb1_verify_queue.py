"""COURSE-WORKSPACE-H2C-B1 — Course Review verification queue."""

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
from apps.course_workspace.models import CourseReviewVerificationEntry
from apps.course_workspace.qa_review_services import (
    AUDIT_COURSE_REVIEW_VERIFICATION_QUEUED,
    AUDIT_COURSE_REVIEW_VERIFICATION_REMOVED,
)
from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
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


class CourseReviewReportsH2CB1VerifyQueueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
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
            code="EGCP2130",
            title="DATA STRUCTURES",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        cls.superuser = User.objects.create_superuser(
            username="h2cb1v_super", email="h2cb1v.super@example.com", password="pass"
        )
        cls.qa_head = _make_staff("h2cb1v_qa", name="QA Head", role=cls.role_lecturer)
        cls.normal = _make_staff("h2cb1v_staff", name="Normal", role=cls.role_lecturer)
        cls.coord = _make_staff("h2cb1v_coord", name="Coord", role=cls.role_lecturer)
        cls.lecturer = _make_staff("h2cb1v_lect", name="Lect", role=cls.role_lecturer)
        cls.instructor = _make_staff("h2cb1v_inst", name="Inst", role=cls.role_lecturer)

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

    def setUp(self):
        self.client = Client()
        CourseReviewVerificationEntry.objects.all().delete()
        AuditLog.objects.filter(
            action__in=(
                AUDIT_COURSE_REVIEW_VERIFICATION_QUEUED,
                AUDIT_COURSE_REVIEW_VERIFICATION_REMOVED,
            )
        ).delete()

    def _queue(self, user, staff_profile, *, expect_redirect=True):
        self.client.force_login(user)
        return self.client.post(
            reverse("course_workspace:course_review_reports_add_to_verify"),
            {
                "course_offering_id": self.offering.pk,
                "staff_profile_id": staff_profile.pk,
            },
        )

    def test_29_verify_results_post_only(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(
            reverse("course_workspace:course_review_reports_add_to_verify")
        )
        self.assertEqual(resp.status_code, 405)

    def test_30_unauthorized_cannot_queue(self):
        resp = self._queue(self.normal, self.instructor.staff_profile)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(CourseReviewVerificationEntry.objects.count(), 0)

    def test_31_35_37_queue_creates_entry_with_snapshots(self):
        resp = self._queue(self.qa_head, self.instructor.staff_profile)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(CourseReviewVerificationEntry.objects.count(), 1)
        entry = CourseReviewVerificationEntry.objects.get()
        self.assertEqual(entry.course_offering_id, self.offering.pk)
        self.assertEqual(entry.staff_profile_id, self.instructor.staff_profile.pk)
        self.assertEqual(entry.role_snapshot, "INSTRUCTOR")
        self.assertEqual(entry.course_display_code_snapshot, "EGCP2130P")
        self.assertEqual(entry.branch_snapshot, UtasBranch.MUSCAT)
        self.assertEqual(entry.unit_snapshot, UNIT)
        self.assertEqual(entry.specialization_snapshot, SPEC)
        self.assertEqual(entry.term_label_snapshot, "2026 Spring")
        self.assertEqual(entry.status, CourseReviewVerificationEntry.Status.PENDING)

    def test_32_39_duplicate_queue_no_duplicate_entry_or_audit(self):
        self._queue(self.qa_head, self.lecturer.staff_profile)
        self.assertEqual(CourseReviewVerificationEntry.objects.count(), 1)
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_COURSE_REVIEW_VERIFICATION_QUEUED).count(),
            1,
        )
        self._queue(self.qa_head, self.lecturer.staff_profile)
        self.assertEqual(CourseReviewVerificationEntry.objects.count(), 1)
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_COURSE_REVIEW_VERIFICATION_QUEUED).count(),
            1,
        )

    def test_38_queued_audit_once(self):
        self._queue(self.qa_head, self.coord.staff_profile)
        logs = AuditLog.objects.filter(action=AUDIT_COURSE_REVIEW_VERIFICATION_QUEUED)
        self.assertEqual(logs.count(), 1)
        log = logs.get()
        self.assertEqual(log.entity_type, "CourseReviewVerificationEntry")
        self.assertEqual(log.scope_unit, UNIT)

    def test_40_41_42_43_results_to_verify_page(self):
        self._queue(self.qa_head, self.instructor.staff_profile)
        self.client.force_login(self.qa_head)
        resp = self.client.get(
            reverse("course_workspace:course_review_reports_verify_queue")
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Results to Verify")
        self.assertContains(resp, "Computer Engineering")
        self.assertContains(resp, "EGCP2130")
        self.assertContains(resp, "EGCP2130P")
        self.assertContains(resp, "Inst")

    def test_44_removed_entries_hidden(self):
        self._queue(self.qa_head, self.lecturer.staff_profile)
        entry = CourseReviewVerificationEntry.objects.get()
        self.client.force_login(self.qa_head)
        self.client.post(
            reverse("course_workspace:course_review_reports_remove_from_verify"),
            {"entry_id": entry.pk},
        )
        resp = self.client.get(
            reverse("course_workspace:course_review_reports_verify_queue")
        )
        self.assertContains(resp, "No results are queued for verification yet.")
        entry.refresh_from_db()
        self.assertEqual(entry.status, CourseReviewVerificationEntry.Status.REMOVED)

    def test_45_remove_post_only(self):
        self.client.force_login(self.qa_head)
        resp = self.client.get(
            reverse("course_workspace:course_review_reports_remove_from_verify")
        )
        self.assertEqual(resp.status_code, 405)

    def test_46_47_remove_sets_status_and_audit(self):
        self._queue(self.qa_head, self.coord.staff_profile)
        entry = CourseReviewVerificationEntry.objects.get()
        self.client.force_login(self.qa_head)
        resp = self.client.post(
            reverse("course_workspace:course_review_reports_remove_from_verify"),
            {"entry_id": entry.pk},
        )
        self.assertEqual(resp.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.status, CourseReviewVerificationEntry.Status.REMOVED)
        self.assertEqual(entry.removed_by_id, self.qa_head.pk)
        self.assertIsNotNone(entry.removed_at)
        self.assertEqual(
            AuditLog.objects.filter(
                action=AUDIT_COURSE_REVIEW_VERIFICATION_REMOVED
            ).count(),
            1,
        )

    def test_48_unauthorized_cannot_remove(self):
        self._queue(self.qa_head, self.coord.staff_profile)
        entry = CourseReviewVerificationEntry.objects.get()
        self.client.force_login(self.normal)
        resp = self.client.post(
            reverse("course_workspace:course_review_reports_remove_from_verify"),
            {"entry_id": entry.pk},
        )
        self.assertEqual(resp.status_code, 403)
        entry.refresh_from_db()
        self.assertEqual(entry.status, CourseReviewVerificationEntry.Status.PENDING)

    def test_50_opening_verify_queue_no_audit(self):
        before = AuditLog.objects.count()
        self.client.force_login(self.qa_head)
        self.client.get(reverse("course_workspace:course_review_reports_verify_queue"))
        self.assertEqual(AuditLog.objects.count(), before)

    def test_51_score_calc_no_audit_on_listing(self):
        before = AuditLog.objects.count()
        self.client.force_login(self.qa_head)
        self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertEqual(AuditLog.objects.count(), before)
