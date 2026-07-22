"""H2C-B2 attendance-only QA verification."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Committee, CommitteeDefinition, CommitteeMembership, Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.attendance_self_assessment_services import (
    get_or_create_attendance_self_assessment,
    update_attendance_self_assessment,
)
from apps.course_workspace.models import CourseReviewVerificationEntry, CourseReviewVerificationItem
from apps.course_workspace.qa_review_services import (
    AUDIT_COURSE_REVIEW_VERIFICATION_CONFIRMED,
    AUDIT_COURSE_REVIEW_VERIFICATION_UPDATED,
    build_verification_detail_context,
    queue_course_review_verification,
    save_attendance_verification,
)
from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering
from apps.workflows.models import AuditLog

User = get_user_model()
UNIT = "Electrical, Electronics & Computer Engineering"
OTHER_UNIT = "Mechanical Engineering"
DEPT = "Engineering & Technology"
SPEC = "Computer Engineering"


def _staff(username, name, role, unit=UNIT):
    user = User.objects.create_user(username=username, password="pass", email=f"{username}@example.com")
    StaffProfile.objects.create(
        user=user, name=name, email=f"{username}@example.com", role=role,
        branch=UtasBranch.MUSCAT, unit=unit, department=DEPT, specialization=SPEC,
    )
    return user


class AttendanceVerificationBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        hou_role, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        today = timezone.localdate()
        cls.term, _ = AcademicTermSequence.objects.get_or_create(
            year=2036, term_code=AcademicTermSequence.TERM_SPRING,
            defaults={"term_label": "2036 Spring", "semester_number": 136, "sort_order": 136},
        )
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(start_date=None, end_date=None)
        cls.term.term_label = "2036 Spring"
        cls.term.is_active = True
        cls.term.start_date = today - timedelta(days=7)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.save(update_fields=["term_label", "is_active", "start_date", "end_date"])
        cls.course = Course.objects.create(
            code="H2CB2210", title="ATTENDANCE QA COURSE", department=DEPT,
            unit=UNIT, specialization=SPEC, branch=UtasBranch.MUSCAT, active=True,
        )
        cls.superuser = User.objects.create_superuser("h2cb2_super", "super@example.com", "pass")
        cls.qa_head = _staff("h2cb2_qa", "QA Head", lecturer)
        cls.qa_member = _staff("h2cb2_member", "QA Member", lecturer)
        cls.hou = _staff("h2cb2_hou", "HoU", hou_role)
        cls.staff = _staff("h2cb2_staff", "Audited Staff", lecturer)
        cls.unrelated = _staff("h2cb2_unrelated", "Unrelated Staff", lecturer)
        cls.cross_qa = _staff("h2cb2_cross", "Cross QA", lecturer, OTHER_UNIT)

        definition, _ = CommitteeDefinition.objects.get_or_create(
            key="QUALITY_ASSURANCE_COMMITTEE",
            defaults={"display_name": "Quality Assurance Committee", "definition_kind": "COMMITTEE", "default_scope_level": "UNIT"},
        )
        committee = Committee.objects.create(
            name="Quality Assurance Committee", scope_level="UNIT", branch=UtasBranch.MUSCAT,
            unit=UNIT, definition=definition, active=True,
        )
        CommitteeMembership.objects.create(committee=committee, staff_profile=cls.qa_head.staff_profile, role="HEAD")
        CommitteeMembership.objects.create(committee=committee, staff_profile=cls.qa_member.staff_profile, role="MEMBER")
        cross = Committee.objects.create(
            name="Quality Assurance Committee - Other", scope_level="UNIT", branch=UtasBranch.MUSCAT,
            unit=OTHER_UNIT, definition=definition, active=True,
        )
        CommitteeMembership.objects.create(committee=cross, staff_profile=cls.cross_qa.staff_profile, role="HEAD")
        cls.offering, _ = create_or_get_course_offering(
            course=cls.course, term=cls.term, branch=UtasBranch.MUSCAT, unit=UNIT,
            department=DEPT, specialization=SPEC, actor=cls.superuser,
        )
        assign_course_staff(
            offering=cls.offering, staff_profile=cls.staff.staff_profile,
            role="COORDINATOR", actor=cls.superuser,
        )

    def setUp(self):
        self.client = Client()
        self.entry, _ = queue_course_review_verification(
            self.qa_head,
            course_offering_id=self.offering.pk,
            staff_profile_id=self.staff.staff_profile.pk,
        )
        self.assessment, _ = get_or_create_attendance_self_assessment(
            self.staff, self.offering, self.staff.staff_profile
        )
        update_attendance_self_assessment(
            self.staff, self.assessment,
            {
                "cf04_attendance_record": "NO", "cf05_classroom_attendance": "YES",
                "cf06_cims_uploaded_regularly": "YES", "cf07_cims_sample_available": "NO",
                "cf08_warning_letters": "NA",
            },
        )
        self.detail_url = reverse(
            "course_workspace:course_review_reports_verification_detail", args=[self.entry.pk]
        )

    def values(self, **overrides):
        data = {}
        for key in ("cf04", "cf05", "cf06", "cf07", "cf08"):
            data[f"qa_value_{key}"] = "YES"
            data[f"qa_remarks_{key}"] = f"Remark {key}"
        data.update(overrides)
        return data


class AttendanceVerificationModelAndDetailTests(AttendanceVerificationBase):
    def test_rows_initialize_once_with_staff_snapshots(self):
        ctx = build_verification_detail_context(self.qa_head, self.entry.pk)
        self.assertEqual(len(ctx["attendance_item_rows"]), 5)
        self.assertEqual(self.entry.verification_items.count(), 15)
        self.assertEqual(self.entry.verification_items.get(item_key="cf04").staff_value_snapshot, "NO")
        build_verification_detail_context(self.qa_head, self.entry.pk)
        self.assertEqual(self.entry.verification_items.count(), 15)

    def test_unique_item_per_entry_key(self):
        build_verification_detail_context(self.qa_head, self.entry.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CourseReviewVerificationItem.objects.create(verification_entry=self.entry, item_key="cf04")

    def test_na_validation_only_for_cf08(self):
        for key in ("cf04", "cf05", "cf06", "cf07"):
            item = CourseReviewVerificationItem(verification_entry=self.entry, item_key=key, qa_value="NA")
            with self.assertRaises(ValidationError):
                item.full_clean()
        CourseReviewVerificationItem(verification_entry=self.entry, item_key="cf08", qa_value="NA").full_clean()

    def test_authorized_detail_has_header_rows_and_controls(self):
        for user in (self.qa_head, self.hou, self.superuser):
            self.client.force_login(user)
            response = self.client.get(self.detail_url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "H2CB2210 — ATTENDANCE QA COURSE")
            self.assertContains(response, "Audited Staff")
            self.assertContains(response, "Evidence review")
            self.assertContains(response, 'name="qa_value_cf04"')

    def test_owner_read_only_and_unrelated_users_denied(self):
        self.client.force_login(self.staff)
        response = self.client.get(self.detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="qa_value_cf04"')
        for user in (self.unrelated, self.qa_member, self.cross_qa):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.detail_url).status_code, 403)

    def test_opening_detail_creates_no_audit_event(self):
        before = AuditLog.objects.count()
        self.client.force_login(self.qa_head)
        self.client.get(self.detail_url)
        self.assertEqual(AuditLog.objects.count(), before)


class AttendanceVerificationSaveConfirmTests(AttendanceVerificationBase):
    def test_save_draft_preserves_values_remarks_and_pending_status(self):
        self.client.force_login(self.qa_head)
        response = self.client.post(self.detail_url, {**self.values(), "action": "draft"})
        self.assertEqual(response.status_code, 302)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, CourseReviewVerificationEntry.Status.PENDING)
        item = self.entry.verification_items.get(item_key="cf04")
        self.assertEqual(item.qa_value, "YES")
        self.assertEqual(item.qa_remarks, "Remark cf04")
        self.assertEqual(AuditLog.objects.filter(action=AUDIT_COURSE_REVIEW_VERIFICATION_UPDATED).count(), 1)

    def test_confirm_requires_every_value_and_writes_no_failed_audit(self):
        data = self.values(qa_value_cf04="BLANK")
        with self.assertRaisesMessage(Exception, "every attendance item"):
            save_attendance_verification(self.qa_head, entry_id=self.entry.pk, data=data, confirm=True)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, CourseReviewVerificationEntry.Status.PENDING)
        self.assertFalse(AuditLog.objects.filter(action=AUDIT_COURSE_REVIEW_VERIFICATION_CONFIRMED).exists())

    def test_confirm_and_reconfirm_snapshots_without_duplicate_rows(self):
        save_attendance_verification(self.qa_head, entry_id=self.entry.pk, data=self.values(), confirm=True)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, CourseReviewVerificationEntry.Status.CONFIRMED)
        self.assertEqual(self.entry.confirmed_by, self.qa_head)
        self.assertIsNotNone(self.entry.confirmed_at)
        self.assertEqual(self.entry.verification_items.get(item_key="cf04").confirmed_value_snapshot, "YES")
        second = self.values(qa_value_cf04="NO")
        save_attendance_verification(self.qa_head, entry_id=self.entry.pk, data=second, confirm=True)
        self.assertEqual(self.entry.verification_items.count(), 5)
        self.assertEqual(self.entry.verification_items.get(item_key="cf04").confirmed_value_snapshot, "NO")
        self.assertEqual(AuditLog.objects.filter(action=AUDIT_COURSE_REVIEW_VERIFICATION_CONFIRMED).count(), 2)

    def test_unauthorized_users_cannot_save_or_confirm(self):
        for user in (self.unrelated, self.qa_member, self.cross_qa, self.staff):
            for confirm in (False, True):
                with self.assertRaisesMessage(Exception, "permission"):
                    save_attendance_verification(user, entry_id=self.entry.pk, data=self.values(), confirm=confirm)
