from __future__ import annotations

from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.exams_invigilation.models import (
    ExamDuty,
    ExamSession,
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
    PdfExtractionRun,
)
from apps.exams_invigilation.services.pre_confirm_cleanup_services import (
    DEMO_CLEANUP_CANONICAL_EMAIL,
    DEMO_CLEANUP_DISPLAY_NAME,
    DEMO_CLEANUP_EXTENSION,
    DEMO_CLEANUP_RAW_NAME,
    DEMO_CLEANUP_UNIT,
    DEMO_FRAGMENT_FRAGMENT_REMARK,
    DEMO_FRAGMENT_RAW_NAME,
    resolve_demo_cleanup_teams_verified_profile,
    run_pre_confirm_cleanup,
    suppress_fragment_assignments,
)
from apps.exams_invigilation.services.publish_services import publish_cycle
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from apps.workflows.models import AuditLog
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, _create_ac_head_user

User = get_user_model()


class PreConfirmCleanupTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_preconfirm_head")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.wrong_profile = StaffProfile.objects.create(
            user=User.objects.create_user(
                username="unrelated_profile_wrong",
                email="wrong.unrelated_profile@example.com",
                password="testpass123",
            ),
            name="Demo Korian Vela Betara",
            email="wrong.unrelated_profile@example.com",
            role=cls.role,
            unit=DEMO_CLEANUP_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Pre-confirm cleanup test cycle",
            unit=DEMO_CLEANUP_UNIT,
            branch=SHARED_BRANCH,
            academic_year="2025-2026",
            semester="2",
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            status=InvigilationCycle.STATUS_EXTRACTED,
            created_by=cls.head,
        )
        PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
            blocking_issue_count=0,
        )
        session = ExamSession.objects.create(
            cycle=cls.cycle,
            exam_day="Monday",
            exam_date=date(2026, 6, 1),
            start_time=time(9, 0),
            sort_key="2026-06-01T09:00",
        )
        duty_a = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGME1000",
            exam_index="M10",
            source_row_index=1,
        )
        duty_b = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGME2000",
            exam_index="M11",
            source_row_index=2,
        )
        duty_demo_fragment = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGME3000",
            exam_index="M12",
            source_row_index=3,
        )
        cls.demo_cleanup_assignment_1 = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty_a,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=DEMO_CLEANUP_RAW_NAME,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        cls.demo_cleanup_assignment_2 = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty_b,
            role=InvigilationAssignment.ROLE_INVIGILATOR_2,
            staff_name_raw=DEMO_CLEANUP_RAW_NAME,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        cls.demo_fragment_assignment = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty_demo_fragment,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=DEMO_FRAGMENT_RAW_NAME,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        cls.demo_cleanup_match = InvigilationStaffNameMatch.objects.create(
            cycle=cls.cycle,
            raw_name=DEMO_CLEANUP_RAW_NAME,
            normalized_name=invigilator_identity_key(DEMO_CLEANUP_RAW_NAME),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
            auto_match_status=InvigilationAssignment.MATCH_UNMATCHED,
            remarks="Disabled: incorrect token-only match. DemoCleanup is not UnrelatedProfile.",
        )
        cls.conflicted_alias = InvigilationStaffNameAlias.objects.create(
            raw_name=DEMO_CLEANUP_RAW_NAME,
            normalized_name=invigilator_identity_key(DEMO_CLEANUP_RAW_NAME),
            staff_profile=cls.wrong_profile,
            unit=DEMO_CLEANUP_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_CONFLICTED,
            notes="Disabled: incorrect token-only match. DemoCleanup is not UnrelatedProfile.",
        )
        InvigilationStaffNameMatch.objects.create(
            cycle=cls.cycle,
            raw_name=DEMO_FRAGMENT_RAW_NAME,
            normalized_name=invigilator_identity_key(DEMO_FRAGMENT_RAW_NAME),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
            remarks=f"{DEMO_FRAGMENT_FRAGMENT_REMARK}; raw preserved.",
        )

    def test_demo_cleanup_links_existing_profile_by_teams_email(self):
        existing_user = User.objects.create_user(
            username="nasser.alverified_profile",
            email=DEMO_CLEANUP_CANONICAL_EMAIL,
            password="unused",
        )
        existing_user.set_unusable_password()
        existing_user.save()
        existing_profile = StaffProfile.objects.create(
            user=existing_user,
            name=DEMO_CLEANUP_DISPLAY_NAME,
            email=DEMO_CLEANUP_CANONICAL_EMAIL,
            role=self.role,
            unit=DEMO_CLEANUP_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
            designation="Lecturer",
            extension=DEMO_CLEANUP_EXTENSION,
        )

        result = resolve_demo_cleanup_teams_verified_profile(
            cycle=self.cycle,
            actor=self.head,
            dry_run=False,
        )

        self.assertEqual(result.profile_id, existing_profile.pk)
        self.assertFalse(result.profile_created)
        self.demo_cleanup_match.refresh_from_db()
        self.assertEqual(self.demo_cleanup_match.status, InvigilationStaffNameMatch.STATUS_CONFIRMED)
        self.assertEqual(self.demo_cleanup_match.staff_profile_id, existing_profile.pk)
        self.assertEqual(self.demo_cleanup_match.raw_name, DEMO_CLEANUP_RAW_NAME)
        self.demo_cleanup_assignment_1.refresh_from_db()
        self.demo_cleanup_assignment_2.refresh_from_db()
        self.assertEqual(self.demo_cleanup_assignment_1.staff_profile_id, existing_profile.pk)
        self.assertEqual(self.demo_cleanup_assignment_2.staff_profile_id, existing_profile.pk)
        self.assertEqual(self.demo_cleanup_assignment_1.staff_name_raw, DEMO_CLEANUP_RAW_NAME)
        active_alias = InvigilationStaffNameAlias.objects.get(
            normalized_name=invigilator_identity_key(DEMO_CLEANUP_RAW_NAME),
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        self.assertEqual(active_alias.staff_profile_id, existing_profile.pk)
        self.assertNotEqual(active_alias.staff_profile_id, self.wrong_profile.pk)
        self.conflicted_alias.refresh_from_db()
        self.assertEqual(self.conflicted_alias.status, InvigilationStaffNameAlias.STATUS_CONFLICTED)
        self.assertEqual(self.conflicted_alias.staff_profile_id, self.wrong_profile.pk)
        audit = AuditLog.objects.filter(action="INVIGILATION_DEMO_CLEANUP_TEAMS_VERIFIED_PROFILE_RESOLVED").first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.after["profile_id"], existing_profile.pk)
        self.assertEqual(audit.after["old_conflicted_profile_id"], self.wrong_profile.pk)

    def test_demo_cleanup_creates_profile_when_missing_using_existing_fields_only(self):
        before_profiles = StaffProfile.objects.count()
        result = resolve_demo_cleanup_teams_verified_profile(
            cycle=self.cycle,
            actor=self.head,
            dry_run=False,
        )
        self.assertTrue(result.profile_created)
        self.assertEqual(StaffProfile.objects.count(), before_profiles + 1)
        profile = StaffProfile.objects.get(email=DEMO_CLEANUP_CANONICAL_EMAIL)
        self.assertEqual(profile.name, DEMO_CLEANUP_DISPLAY_NAME)
        self.assertEqual(profile.unit, DEMO_CLEANUP_UNIT)
        self.assertEqual(profile.branch, SHARED_BRANCH)
        self.assertEqual(profile.designation, "Lecturer")
        self.assertEqual(profile.extension, DEMO_CLEANUP_EXTENSION)
        self.assertFalse(profile.user.has_usable_password())

    def test_demo_fragment_assignment_cannot_activate_on_publish(self):
        result = suppress_fragment_assignments(
            cycle=self.cycle,
            actor=self.head,
            dry_run=False,
        )
        self.assertEqual(result.assignments_cancelled, 1)
        self.demo_fragment_assignment.refresh_from_db()
        self.assertEqual(self.demo_fragment_assignment.status, InvigilationAssignment.STATUS_CANCELLED)
        self.assertEqual(self.demo_fragment_assignment.staff_name_raw, DEMO_FRAGMENT_RAW_NAME)
        self.assertTrue(
            AuditLog.objects.filter(action="INVIGILATION_FRAGMENT_ASSIGNMENT_SUPPRESSED").exists()
        )

        self.cycle.extraction_confirmed_at = timezone.now()
        self.cycle.save(update_fields=["extraction_confirmed_at"])
        other = InvigilationAssignment.objects.create(
            cycle=self.cycle,
            exam_duty=self.demo_cleanup_assignment_1.exam_duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw="Mr. Publishable Staff",
            staff_profile=self.wrong_profile,
            match_status=InvigilationAssignment.MATCH_MATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        ok, message = publish_cycle(user=self.head, cycle=self.cycle, staff_warning_count=0)
        self.assertTrue(ok, message)
        self.demo_fragment_assignment.refresh_from_db()
        self.assertEqual(self.demo_fragment_assignment.status, InvigilationAssignment.STATUS_CANCELLED)
        other.refresh_from_db()
        self.assertEqual(other.status, InvigilationAssignment.STATUS_ACTIVE)

    def test_run_pre_confirm_cleanup_dry_run_makes_no_changes(self):
        before_match = InvigilationStaffNameMatch.objects.get(pk=self.demo_cleanup_match.pk).status
        report = run_pre_confirm_cleanup(cycle=self.cycle, actor=self.head, dry_run=True)
        self.demo_cleanup_match.refresh_from_db()
        self.assertEqual(self.demo_cleanup_match.status, before_match)
        self.demo_fragment_assignment.refresh_from_db()
        self.assertEqual(self.demo_fragment_assignment.status, InvigilationAssignment.STATUS_DRAFT)
        self.assertEqual(report.demo_cleanup.assignments_updated, 2)
        self.assertEqual(report.demo_fragment.assignments_cancelled, 1)
