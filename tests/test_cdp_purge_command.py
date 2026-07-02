"""Tests for purge_cdp_documents management command (Phase 5.5)."""

from __future__ import annotations

from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from apps.cdp_builder.cdp_purge import build_cdp_purge_plan, execute_cdp_purge
from apps.cdp_builder.models import (
    CDPAIApprovalReview,
    CDPAIReviewBaseline,
    CDPAIReviewJob,
    CDPDocument,
    CDPSignOff,
    CDPTemplate,
)
from apps.course_audit.models import CourseAuditRequest
from apps.workflows.models import AuditLog, Task, WorkflowInstance

User = get_user_model()


def _make_cdp_stack(*, owner, status="DRAFT", with_workflow=True, with_ai=True):
    wf = None
    if with_workflow:
        wf = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={},
            created_by=owner,
        )
    doc = CDPDocument.objects.create(
        owner=owner,
        course_code="PURGE101",
        course_title="Purge Test CDP",
        semester="Fall",
        academic_year="2025-26",
        status=status,
        data={"course_objectives": [], "clos": []},
        workflow=wf,
    )
    if wf:
        wf.context = {"cdp_document_id": doc.id}
        wf.save(update_fields=["context"])
    signoff = CDPSignOff.objects.create(
        cdp_document=doc,
        signoff_key="PREPARED_BY_1",
        assigned_to=owner,
        status="SIGNED",
    )
    sig_artifact = Artifact.objects.create(
        artifact_type="SIGNATURE",
        uploaded_by=owner,
        file=ContentFile(b"sig", name="sig.png"),
        metadata={"cdp_document_id": doc.id, "signoff_key": "PREPARED_BY_1"},
    )
    signoff.signature_artifact = sig_artifact
    signoff.save(update_fields=["signature_artifact"])
    task = None
    approved_artifact = None
    if wf:
        task = Task.objects.create(
            workflow=wf,
            task_type="CDP_APPROVAL_SIGN",
            title="Approve CDP",
            status="TODO",
            assigned_to=owner,
            payload={"cdp_document_id": doc.id},
        )
        approved_artifact = Artifact.objects.create(
            artifact_type="CDP_APPROVED_JSON",
            workflow=wf,
            uploaded_by=owner,
            file=ContentFile(b"{}", name="approved.json"),
            metadata={"cdp_document_id": doc.id},
        )
    job = None
    baseline = None
    if with_ai:
        job = CDPAIReviewJob.objects.create(
            cdp_document=doc,
            requested_by=owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            input_payload_json={"course_code": "PURGE101"},
            output_json={"schema_version": "cdp_ai_review_v3_bundle", "stages": {}},
            full_review_text="review",
            model_used="gpt-test",
        )
        baseline = CDPAIReviewBaseline.objects.create(
            cdp_document=doc,
            source_job=job,
            baseline_output_json=job.output_json,
            baseline_full_review_text="review",
            model_used="gpt-test",
            created_by=owner,
        )
        CDPAIApprovalReview.objects.create(
            cdp_document=doc,
            run_by=owner,
            quick_verdict="ok",
            full_review="full",
        )
    AuditLog.objects.create(
        actor=owner,
        action="CDP_CREATED",
        entity_type="CDPDocument",
        entity_id=str(doc.id),
    )
    return {
        "doc": doc,
        "workflow": wf,
        "task": task,
        "signoff": signoff,
        "sig_artifact": sig_artifact,
        "approved_artifact": approved_artifact,
        "job": job,
        "baseline": baseline,
    }


class CdpPurgeCommandGuardTests(TestCase):
    def test_refuses_without_explicit_mode(self):
        with self.assertRaises(CommandError) as ctx:
            call_command("purge_cdp_documents", stdout=StringIO())
        self.assertIn("--dry-run", str(ctx.exception))
        self.assertIn("--confirm-delete-all-cdps", str(ctx.exception))

    def test_refuses_both_flags(self):
        with self.assertRaises(CommandError):
            call_command(
                "purge_cdp_documents",
                "--dry-run",
                "--confirm-delete-all-cdps",
                stdout=StringIO(),
            )


class CdpPurgeDryRunTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="purge_own", email="p@e.com", password="pw")
        self.stack = _make_cdp_stack(owner=self.owner)

    def test_dry_run_reports_counts_and_deletes_nothing(self):
        out = StringIO()
        call_command("purge_cdp_documents", "--dry-run", stdout=out)
        text = out.getvalue()
        self.assertIn("DRY RUN", text)
        self.assertIn("CDPDocument total: 1", text)
        self.assertIn("CDPSignOff: 1", text)
        self.assertEqual(CDPDocument.objects.count(), 1)
        self.assertEqual(CDPAIReviewBaseline.objects.count(), 1)

    def test_build_plan_includes_status_breakdown(self):
        plan = build_cdp_purge_plan()
        self.assertEqual(plan.document_total, 1)
        self.assertEqual(plan.documents_by_status.get("DRAFT"), 1)
        self.assertEqual(plan.signoffs, 1)
        self.assertEqual(plan.ai_jobs, 1)
        self.assertEqual(plan.ai_baselines, 1)
        self.assertEqual(plan.approval_ai_reviews, 1)
        self.assertEqual(plan.workflow_instances, 1)
        self.assertEqual(plan.workflow_tasks, 1)
        self.assertGreaterEqual(plan.artifacts, 1)


class CdpPurgeDeleteTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="purge_del", email="d@e.com", password="pw")
        self.other = User.objects.create_user(username="purge_other", email="o@e.com", password="pw")
        self.course = Course.objects.create(code="PURGE200", title="Purge Course", active=True)
        self.template = CDPTemplate.objects.create(course=self.course, title="Template", data={})
        self.stack = _make_cdp_stack(owner=self.owner)
        self.unrelated_wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={"course_code": "X"},
            created_by=self.other,
        )
        Task.objects.create(
            workflow=self.unrelated_wf,
            task_type="EXAM_MODERATION_PC_REVIEW",
            title="Unrelated",
            status="TODO",
            assigned_to=self.other,
        )
        self.audit_wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code},
            created_by=self.owner,
        )
        self.audit_req = CourseAuditRequest.objects.create(
            course=self.course,
            cdp_document=self.stack["doc"],
            created_by=self.owner,
            status="DRAFT",
            workflow=self.audit_wf,
        )

    def test_confirm_deletes_cdp_and_related_records(self):
        out = StringIO()
        call_command("purge_cdp_documents", "--confirm-delete-all-cdps", stdout=out)
        self.assertIn("Transaction completed", out.getvalue())
        self.assertEqual(CDPDocument.objects.count(), 0)
        self.assertEqual(CDPSignOff.objects.count(), 0)
        self.assertEqual(CDPAIReviewJob.objects.count(), 0)
        self.assertEqual(CDPAIReviewBaseline.objects.count(), 0)
        self.assertEqual(CDPAIApprovalReview.objects.count(), 0)
        self.assertEqual(
            WorkflowInstance.objects.filter(workflow_type="CDP_APPROVAL").count(),
            0,
        )
        self.assertEqual(Task.objects.filter(task_type="CDP_APPROVAL_SIGN").count(), 0)

    def test_unrelated_workflow_preserved(self):
        call_command("purge_cdp_documents", "--confirm-delete-all-cdps", stdout=StringIO())
        self.assertTrue(WorkflowInstance.objects.filter(pk=self.unrelated_wf.pk).exists())
        self.assertEqual(
            Task.objects.filter(workflow=self.unrelated_wf, task_type="EXAM_MODERATION_PC_REVIEW").count(),
            1,
        )

    def test_users_courses_templates_preserved(self):
        call_command("purge_cdp_documents", "--confirm-delete-all-cdps", stdout=StringIO())
        self.assertTrue(User.objects.filter(pk=self.owner.pk).exists())
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())
        self.assertTrue(CDPTemplate.objects.filter(pk=self.template.pk).exists())

    def test_course_audit_request_preserved_with_null_cdp_link(self):
        call_command("purge_cdp_documents", "--confirm-delete-all-cdps", stdout=StringIO())
        self.audit_req.refresh_from_db()
        self.assertIsNone(self.audit_req.cdp_document_id)
        self.assertTrue(CourseAuditRequest.objects.filter(pk=self.audit_req.pk).exists())

    def test_execute_purge_rolls_back_on_failure(self):
        plan = build_cdp_purge_plan()
        self.assertEqual(plan.document_total, 1)
        with patch(
            "apps.cdp_builder.cdp_purge.CDPDocument.objects.filter",
            side_effect=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
        ):
            with self.assertRaises(RuntimeError):
                execute_cdp_purge(delete_files=False)
        self.assertEqual(CDPDocument.objects.count(), 1)
        self.assertEqual(CDPAIReviewBaseline.objects.count(), 1)
