"""BS-2C: AuditLog scope backfill command and helpers."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.exam_moderation.models import ExamModerationRequest
from apps.final_results.models import FinalResultsOffering
from apps.workflows.audit_log import resolve_audit_scope
from apps.workflows.audit_scope_backfill import (
    REASON_CONFLICT,
    apply_audit_log_scope_backfill,
    build_audit_log_scope_backfill_report,
    classify_audit_log_scope_backfill,
)
from apps.workflows.models import AuditLog, WorkflowInstance

User = get_user_model()


class AuditLogScopeBackfillCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_user(
            username="bs2c_actor",
            email="bs2c.actor@example.com",
            password="pass-bs2c",
        )
        StaffProfile.objects.create(
            user=cls.actor,
            name="Actor Muscat",
            email=cls.actor.email,
            branch=UtasBranch.MUSCAT,
        )
        cls.course_m = Course.objects.create(
            code="BS2C4400",
            title="Backfill course",
            active=True,
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            department="Engineering",
            specialization="Computer Engineering",
        )
        cls.course_s = Course.objects.create(
            code="BS2C4401",
            title="Other branch course",
            active=True,
            branch=UtasBranch.SOHAR,
            unit="Engineering Computing",
            department="Engineering",
            specialization="Computer Engineering",
        )

    def _legacy_log(self, entity_type, entity_id, **kwargs):
        return AuditLog.objects.create(
            actor=self.actor,
            action=kwargs.pop("action", "LEGACY"),
            entity_type=entity_type,
            entity_id=str(entity_id),
            **kwargs,
        )

    def test_dry_run_updates_nothing(self):
        cdp = CDPDocument.objects.create(
            owner=self.actor,
            course_code=self.course_m.code,
            course_title=self.course_m.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={},
        )
        log = self._legacy_log("CDPDocument", cdp.pk)
        report = build_audit_log_scope_backfill_report()
        self.assertGreaterEqual(len(report.candidates), 1)
        log.refresh_from_db()
        self.assertEqual(log.scope_branch, "")

    def test_apply_populates_legacy_cdp_audit_row(self):
        cdp = CDPDocument.objects.create(
            owner=self.actor,
            course_code=self.course_m.code,
            course_title=self.course_m.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={},
        )
        log = self._legacy_log("CDPDocument", cdp.pk)
        report = build_audit_log_scope_backfill_report(entity_type="CDPDocument")
        apply_audit_log_scope_backfill(report)
        log.refresh_from_db()
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(log.scope_course_code, self.course_m.code)
        self.assertEqual(log.scope_unit, "Engineering Computing")

    def test_apply_populates_legacy_cga_offering_audit_row(self):
        offering = FinalResultsOffering.objects.create(
            course=self.course_m,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            created_by=self.actor,
        )
        log = self._legacy_log("FinalResultsOffering", offering.pk)
        report = build_audit_log_scope_backfill_report(entity_type="FinalResultsOffering")
        apply_audit_log_scope_backfill(report)
        log.refresh_from_db()
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(log.scope_course_code, self.course_m.code)
        self.assertEqual(log.scope_specialization, "Computer Engineering")

    def test_apply_populates_legacy_exam_moderation_audit_row(self):
        req = ExamModerationRequest.objects.create(
            created_by=self.actor,
            owner=self.actor,
            source_type="COURSE_DB",
            source_course=self.course_m,
            semester="Spring",
            academic_year="2025-26",
            unit="Engineering Computing",
            course_code=self.course_m.code,
            course_title=self.course_m.title,
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            branch=UtasBranch.MUSCAT,
            status="DRAFT",
        )
        log = self._legacy_log("ExamModerationRequest", req.pk)
        report = build_audit_log_scope_backfill_report(entity_type="ExamModerationRequest")
        apply_audit_log_scope_backfill(report)
        log.refresh_from_db()
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(log.scope_course_code, self.course_m.code)

    def test_apply_populates_legacy_course_audit_audit_row(self):
        cdp = CDPDocument.objects.create(
            owner=self.actor,
            course_code=self.course_m.code,
            course_title=self.course_m.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={},
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course_m.code},
            created_by=self.actor,
        )
        audit_req = CourseAuditRequest.objects.create(
            workflow=workflow,
            course=self.course_m,
            cdp_document=cdp,
            branch=UtasBranch.MUSCAT,
            created_by=self.actor,
            status="IN_PROGRESS",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
        )
        log = self._legacy_log("CourseAuditRequest", audit_req.pk)
        report = build_audit_log_scope_backfill_report(entity_type="CourseAuditRequest")
        apply_audit_log_scope_backfill(report)
        log.refresh_from_db()
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(log.scope_course_code, self.course_m.code)

    def test_missing_entity_row_remains_unchanged(self):
        log = self._legacy_log("CDPDocument", 999999)
        reason, _, updates = classify_audit_log_scope_backfill(log)
        self.assertEqual(reason, "unresolved")
        self.assertEqual(updates, {})
        report = build_audit_log_scope_backfill_report()
        apply_audit_log_scope_backfill(report)
        log.refresh_from_db()
        self.assertEqual(log.scope_branch, "")

    def test_conflicting_existing_scope_row_is_skipped(self):
        cdp = CDPDocument.objects.create(
            owner=self.actor,
            course_code=self.course_m.code,
            course_title=self.course_m.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={},
        )
        log = self._legacy_log(
            "CDPDocument",
            cdp.pk,
            scope_branch=UtasBranch.NIZWA,
        )
        reason, _, _ = classify_audit_log_scope_backfill(log)
        self.assertEqual(reason, REASON_CONFLICT)
        report = build_audit_log_scope_backfill_report(entity_type="CDPDocument")
        self.assertEqual(len(report.conflicts), 1)
        apply_audit_log_scope_backfill(report)
        log.refresh_from_db()
        self.assertEqual(log.scope_branch, UtasBranch.NIZWA)

    def test_json_after_branch_fallback_when_entity_unavailable(self):
        log = self._legacy_log(
            "UnknownEntity",
            1,
            after={"branch": "Muscat", "note": "legacy"},
        )
        resolved = resolve_audit_scope(
            log.entity_type,
            log.entity_id,
            before=log.before,
            after=log.after,
            profile_fallback=False,
        )
        self.assertEqual(resolved.branch, UtasBranch.MUSCAT)
        reason, _, updates = classify_audit_log_scope_backfill(log)
        self.assertEqual(reason, "candidate")
        self.assertIn("scope_branch", updates)

    def test_actor_profile_branch_is_not_used_for_offering_backfill(self):
        offering = FinalResultsOffering.objects.create(
            course=self.course_m,
            semester="Spring",
            academic_year="2025-26",
            branch="",
            created_by=self.actor,
        )
        resolved = resolve_audit_scope(
            "FinalResultsOffering",
            offering.pk,
            profile_fallback=False,
        )
        self.assertEqual(resolved.branch, "")

    def test_course_branch_not_used_when_cdp_delivery_branch_blank(self):
        cdp = CDPDocument.objects.create(
            owner=self.actor,
            course_code=self.course_s.code,
            course_title=self.course_s.title,
            semester="Spring",
            academic_year="2025-26",
            branch="",
            status="DRAFT",
            data={},
        )
        resolved = resolve_audit_scope("CDPDocument", cdp.pk, profile_fallback=False)
        self.assertEqual(resolved.branch, "")
        self.assertEqual(resolved.course_code, self.course_s.code)
        self.assertEqual(resolved.unit, "")
        self.assertEqual(resolved.department, "")

    def test_entity_type_filter_limits_scan(self):
        cdp = CDPDocument.objects.create(
            owner=self.actor,
            course_code=self.course_m.code,
            course_title=self.course_m.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={},
        )
        self._legacy_log("CDPDocument", cdp.pk)
        self._legacy_log("UnknownEntity", 1)
        report = build_audit_log_scope_backfill_report(entity_type="CDPDocument")
        self.assertTrue(all(c.entity_type == "CDPDocument" for c in report.candidates))

    def test_limit_restricts_scan(self):
        for i in range(3):
            cdp = CDPDocument.objects.create(
                owner=self.actor,
                course_code=self.course_m.code,
                course_title=self.course_m.title,
                semester=f"Spring-{i}",
                academic_year="2025-26",
                branch=UtasBranch.MUSCAT,
                status="APPROVED",
                data={},
            )
            self._legacy_log("CDPDocument", cdp.pk, action=f"A{i}")
        report = build_audit_log_scope_backfill_report(limit=2)
        self.assertEqual(report.total_scanned, 2)

    def test_management_command_dry_run_message(self):
        out = StringIO()
        call_command("report_audit_log_scope_backfill", stdout=out)
        self.assertIn("DRY RUN", out.getvalue())
