"""Course Audit legacy branch backfill command (CA-2B)."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.branch_backfill import (
    REASON_CDP_BRANCH_BLANK,
    REASON_NO_CDP_DOCUMENT,
    apply_course_audit_branch_backfill,
    build_course_audit_branch_backfill_report,
)
from apps.course_audit.models import CourseAuditRequest
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class CourseAuditBranchBackfillCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role = Role.objects.create(key="LECTURER_CABF", name="Lecturer")
        cls.course = Course.objects.create(
            code="CABF3100",
            title="Backfill Course",
            active=True,
        )
        cls.owner = User.objects.create_user(
            username="cabf_owner",
            email="cabf.owner@example.com",
            password="pass-cabf",
        )
        StaffProfile.objects.create(
            user=cls.owner,
            name="Owner",
            email=cls.owner.email,
            role=cls.role,
            branch="Shinas",
            unit="EECE",
        )
        cls.cdp_muscat = CDPDocument.objects.create(
            owner=cls.owner,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            branch=UtasBranch.MUSCAT,
            data={},
        )
        cls.cdp_blank = CDPDocument.objects.create(
            owner=cls.owner,
            course_code="CABF3199",
            course_title="Blank CDP Branch",
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            branch="",
            data={},
        )

    def _make_request(self, *, branch="", cdp_document=None, course=None):
        course = course or self.course
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": course.code},
            created_by=self.owner,
        )
        return CourseAuditRequest.objects.create(
            workflow=wf,
            course=course,
            cdp_document=cdp_document,
            branch=branch,
            created_by=self.owner,
            status="DRAFT",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
        )

    def test_dry_run_updates_nothing(self):
        req = self._make_request(cdp_document=self.cdp_muscat)
        out = StringIO()
        call_command("report_course_audit_branch_backfill", stdout=out)
        req.refresh_from_db()
        self.assertEqual(req.branch, "")
        self.assertIn("DRY RUN", out.getvalue())
        self.assertIn("Backfill candidates", out.getvalue())

    def test_apply_fills_branch_from_linked_cdp(self):
        req = self._make_request(cdp_document=self.cdp_muscat)
        out = StringIO()
        call_command("report_course_audit_branch_backfill", "--apply", stdout=out)
        req.refresh_from_db()
        self.assertEqual(req.branch, UtasBranch.MUSCAT)
        self.assertIn("Updated rows: 1", out.getvalue())

    def test_rows_with_existing_branch_unchanged(self):
        req = self._make_request(branch=UtasBranch.SOHAR, cdp_document=self.cdp_muscat)
        report = build_course_audit_branch_backfill_report()
        self.assertEqual(report.already_populated_count, 1)
        self.assertEqual(report.candidates, [])
        apply_course_audit_branch_backfill(report)
        req.refresh_from_db()
        self.assertEqual(req.branch, UtasBranch.SOHAR)

    def test_rows_with_null_cdp_document_unchanged(self):
        req = self._make_request(cdp_document=None)
        report = build_course_audit_branch_backfill_report()
        self.assertEqual(len(report.unresolved), 1)
        self.assertEqual(report.unresolved[0], (req.pk, REASON_NO_CDP_DOCUMENT))
        updated = apply_course_audit_branch_backfill(report)
        self.assertEqual(updated, 0)
        req.refresh_from_db()
        self.assertEqual(req.branch, "")

    def test_rows_with_blank_cdp_branch_unresolved(self):
        req = self._make_request(cdp_document=self.cdp_blank)
        report = build_course_audit_branch_backfill_report()
        self.assertEqual(len(report.unresolved), 1)
        self.assertEqual(report.unresolved[0][1], REASON_CDP_BRANCH_BLANK)
        out = StringIO()
        call_command("report_course_audit_branch_backfill", stdout=out)
        req.refresh_from_db()
        self.assertEqual(req.branch, "")
        self.assertIn("Unresolved", out.getvalue())

    def test_command_output_includes_counts(self):
        self._make_request(cdp_document=self.cdp_muscat)
        self._make_request(branch=UtasBranch.NIZWA, cdp_document=self.cdp_muscat)
        self._make_request(cdp_document=None)
        out = StringIO()
        call_command("report_course_audit_branch_backfill", stdout=out)
        text = out.getvalue()
        self.assertIn("Total CourseAuditRequest rows: 3", text)
        self.assertIn("Rows with blank branch: 2", text)
        self.assertIn("Rows already populated: 1", text)
        self.assertIn("Backfill candidates (linked CDP has branch): 1", text)

    def test_no_staff_profile_or_course_branch_fallback(self):
        """CDP branch is used even when creator StaffProfile.branch differs."""
        req = self._make_request(cdp_document=self.cdp_muscat)
        self.assertEqual(self.owner.staff_profile.branch, "Shinas")
        report = build_course_audit_branch_backfill_report()
        self.assertEqual(len(report.candidates), 1)
        _req_id, branch, _cdp_id = report.candidates[0]
        self.assertEqual(branch, UtasBranch.MUSCAT)
        apply_course_audit_branch_backfill(report)
        req.refresh_from_db()
        self.assertEqual(req.branch, UtasBranch.MUSCAT)
