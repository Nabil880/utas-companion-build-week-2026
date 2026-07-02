from __future__ import annotations

from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.exams_invigilation.models import (
    ExamDuty,
    ExamSession,
    InvigilationAssignment,
    InvigilationCycle,
    PdfExtractionIssue,
    PdfExtractionRun,
)
from apps.exams_invigilation.services import cycle_services, publish_services
from apps.workflows.models import AuditLog
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user

User = get_user_model()


class InvigilationPublishTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head_user("invig_publish_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.invigilator = User.objects.create_user(
            username="invigilator_publish",
            email="invigilator_publish@example.com",
            password="testpass123",
        )
        cls.invigilator_profile = StaffProfile.objects.create(
            user=cls.invigilator,
            name="Published Invigilator",
            email="invigilator_publish@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Publish Test Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.ac_head,
            status=InvigilationCycle.STATUS_NEEDS_REVIEW,
        )
        cls.extraction_run = PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
            row_count=1,
            blocking_issue_count=1,
        )
        PdfExtractionIssue.objects.create(
            extraction_run=cls.extraction_run,
            severity=PdfExtractionIssue.SEVERITY_BLOCKING,
            issue_code="MISSING_TIME",
            message="Missing exam time.",
            row_index=0,
        )
        session = ExamSession.objects.create(
            cycle=cls.cycle,
            exam_day="Monday",
            exam_date=date(2026, 6, 15),
            start_time=time(9, 0),
            sort_key="2026-06-15T09:00",
        )
        duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO3120",
            course_title="Networks",
            room_number="B204",
            exam_index="1",
            source_row_index=0,
        )
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw="Published Invigilator",
            staff_profile=cls.invigilator_profile,
            match_status=InvigilationAssignment.MATCH_MATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )

    def test_publish_blocked_with_blocking_issues(self):
        self.cycle.extraction_confirmed_at = self.cycle.created_at
        self.cycle.save(update_fields=["extraction_confirmed_at"])
        ok, message = publish_services.publish_cycle(user=self.ac_head, cycle=self.cycle)
        self.assertFalse(ok)
        self.assertIn("blocking", message.casefold())
        self.cycle.refresh_from_db()
        self.assertNotEqual(self.cycle.status, InvigilationCycle.STATUS_PUBLISHED)

    def test_publish_blocked_when_chart_not_found_issue_present(self):
        PdfExtractionIssue.objects.create(
            extraction_run=self.extraction_run,
            severity=PdfExtractionIssue.SEVERITY_BLOCKING,
            issue_code="CHART_NOT_FOUND",
            message="Consolidated chart missing.",
        )
        self.extraction_run.blocking_issue_count = 1
        self.extraction_run.save(update_fields=["blocking_issue_count"])
        self.extraction_run.issues.filter(issue_code="MISSING_TIME").delete()
        ok, message = publish_services.publish_cycle(user=self.ac_head, cycle=self.cycle)
        self.assertFalse(ok)
        self.assertIn("blocking", message.casefold())


    def test_publish_gate_ignores_unmatched_staff_warnings(self):
        PdfExtractionIssue.objects.create(
            extraction_run=self.extraction_run,
            severity=PdfExtractionIssue.SEVERITY_WARNING,
            issue_code="UNMATCHED_STAFF",
            message="No staff profile match.",
        )
        self.extraction_run.blocking_issue_count = 0
        self.extraction_run.save(update_fields=["blocking_issue_count"])
        self.extraction_run.issues.filter(issue_code="MISSING_TIME").delete()
        ok, _ = cycle_services.confirm_extraction(user=self.ac_head, cycle=self.cycle)
        self.assertTrue(ok)
        ok, message = publish_services.publish_cycle(user=self.ac_head, cycle=self.cycle)
        self.assertTrue(ok, message)

    def test_publish_activates_assignments_after_confirmation(self):
        self.extraction_run.blocking_issue_count = 0
        self.extraction_run.save(update_fields=["blocking_issue_count"])
        self.extraction_run.issues.all().delete()
        ok, message = cycle_services.confirm_extraction(user=self.ac_head, cycle=self.cycle)
        self.assertTrue(ok, message)
        ok, message = publish_services.publish_cycle(user=self.ac_head, cycle=self.cycle)
        self.assertTrue(ok, message)
        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.status, InvigilationCycle.STATUS_PUBLISHED)
        assignment = InvigilationAssignment.objects.get(cycle=self.cycle)
        self.assertEqual(assignment.status, InvigilationAssignment.STATUS_ACTIVE)
        audit = AuditLog.objects.filter(
            action="INVIGILATION_CYCLE_PUBLISHED",
            entity_type="InvigilationCycle",
            entity_id=str(self.cycle.pk),
        )
        self.assertEqual(audit.count(), 1)
