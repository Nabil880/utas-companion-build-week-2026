"""Dashboard Audit Log display helper (build_audit_log_display)."""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.advising.models import AdvisingAction, AdvisingStudentProfile
from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.dashboard.audit_display import build_audit_log_display
from apps.department_resources.models import DepartmentResourceDocument, DepartmentResourceSection
from apps.exam_moderation.models import ExamModerationRequest
from apps.final_results.models import FinalResultsOffering
from apps.workflows.models import AuditLog, Task, WorkflowInstance

User = get_user_model()


def _log(actor, action, entity_type, entity_id, **kwargs):
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        **kwargs,
    )


class AuditLogDisplayContextTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_user(
            username="disp_actor", email="da@e.com", password="pw"
        )
        cls.role_lect, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )

    def test_cdp_document_module_label(self):
        doc = CDPDocument.objects.create(
            course_code="CE-DISP-1",
            course_title="Display course",
            semester="1",
            academic_year="2025-26",
            owner=self.actor,
        )
        log = _log(self.actor, "CDP_UPDATED", "CDPDocument", doc.pk)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "CDP Builder")
        self.assertIn("CE-DISP-1", d["record_label"])

    def test_exam_paper_secure_audit_labels(self):
        log = _log(self.actor, "EXAM_PAPER_ACCESS_GRANTED", "SecureExamPaper", 99)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Exam Moderation")
        self.assertIn("access granted", d["activity_label"].lower())

    def test_auth_security_audit_labels(self):
        log = _log(self.actor, "LOGIN_LOCKED", "AuthSecurity", 0)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Authentication security")
        self.assertIn("locked", d["activity_label"].lower())

    def test_exam_package_secret_audit_labels(self):
        log = _log(self.actor, "EXAM_PACKAGE_UNLOCK_GRANTED", "ExamModerationPackageSecret", 7)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Exam Moderation")
        self.assertIn("unlock granted", d["activity_label"].lower())

    def test_exam_final_export_audit_labels(self):
        log = _log(self.actor, "EXAM_FINAL_EXPORT_DOWNLOADED", "ExamModerationRequest", 9)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Exam Moderation")
        self.assertIn("final export downloaded", d["activity_label"].lower())

    def test_exam_paper_key_handoff_audit_labels(self):
        log = _log(self.actor, "EXAM_PAPER_KEY_HANDOFF_PICKED_UP", "SecureExamPaperKeyHandoff", 12)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Exam Moderation")
        self.assertIn("legacy", d["activity_label"].lower())
        self.assertIn("picked up", d["activity_label"].lower())

    def test_exam_moderation_request_module_label(self):
        c = Course.objects.create(
            code="EGCO9999",
            title="X",
            active=True,
        )
        em = ExamModerationRequest.objects.create(
            created_by=self.actor,
            owner=self.actor,
            source_type="MANUAL",
            source_course=c,
            semester="1",
            academic_year="2025-26",
            unit="U",
            course_code="EGCO9999",
            course_title="Exam",
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=50,
        )
        log = _log(self.actor, "EXAM_MODERATION_CREATED", "ExamModerationRequest", em.pk)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Exam Moderation")
        self.assertIn("EGCO9999", d["record_label"])

    def test_certificate_request_module_label(self):
        from apps.certificates.models import CertificateRequest

        req = CertificateRequest.objects.create(
            created_by=self.actor,
            unit_snapshot="U",
            department_snapshot="D",
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Talk",
        )
        log = _log(
            self.actor,
            "CERTIFICATE_REQUEST_SUBMITTED",
            "CertificateRequest",
            req.pk,
            after={"reference_number": "CERT-UNIT-1"},
        )
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Certificates & Recognition")
        self.assertEqual(d["activity_label"], "Certificate request submitted")

    def test_final_results_offering_module_label(self):
        course = Course.objects.create(
            code="FR-DISP-1",
            title="FR",
            active=True,
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.actor,
        )
        off = FinalResultsOffering.objects.create(
            course=course,
            semester="1",
            academic_year="2025-26",
            workflow=wf,
            created_by=self.actor,
        )
        log = _log(self.actor, "FINAL_RESULTS_OFFERING_CREATED", "FinalResultsOffering", off.pk)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Course Grade Analysis")
        self.assertIn("FR-DISP-1", d["record_label"])

    def test_advising_action_module_label(self):
        StaffProfile.objects.create(
            user=self.actor,
            name="A",
            email=self.actor.email,
            role=self.role_lect,
            department="D",
            unit="U",
        )
        stu = AdvisingStudentProfile.objects.create(
            advisor=self.actor,
            student_id="STU-DISP-1",
            student_name="Pat",
        )
        act = AdvisingAction.objects.create(
            student=stu,
            owner=self.actor,
            created_by=self.actor,
            action_type=AdvisingAction.TYPE_GENERAL,
            status=AdvisingAction.STATUS_OPEN,
            title="Follow-up",
        )
        log = _log(self.actor, "ADVISING_ACTION_CREATED", "AdvisingAction", act.pk)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Advising")
        self.assertIn("STU-DISP-1", d["record_label"])

    def test_department_resource_document_module_label(self):
        sec = DepartmentResourceSection.objects.create(title="Policies", created_by=self.actor)
        doc = DepartmentResourceDocument.objects.create(
            section=sec,
            title="Safety PDF",
            file="department_resources/2099/01/x.pdf",
            uploaded_by=self.actor,
        )
        log = _log(self.actor, "DEPT_RESOURCE_DOCUMENT_UPLOADED", "DepartmentResourceDocument", doc.pk)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Department Resources")
        self.assertEqual(d["record_label"], "Safety PDF")

    def test_operations_task_module_label(self):
        from apps.academic_operations import models as am

        t = am.OperationsTask.objects.create(
            title="Ops display",
            description="",
            scope_type=am.OperationsTask.SCOPE_DEPARTMENT,
            target_department="Engineering & Technology",
            created_by=self.actor,
        )
        log = _log(self.actor, "ACADEMIC_OPS_TASK_CREATED", "OperationsTask", t.pk)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Academic operations")
        self.assertIn("Ops display", d["record_label"])

    def test_task_on_cdp_workflow_shows_cdp_builder_module(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={"course_code": "CDP-WF-1"},
            created_by=self.actor,
        )
        task = Task.objects.create(
            workflow=wf,
            task_type="CDP_APPROVAL_SIGN",
            title="PC sign-off",
            status="TODO",
            assigned_to=self.actor,
        )
        log = _log(self.actor, "TASK_COMPLETED", "Task", task.pk)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "CDP Builder")
        self.assertEqual(d["activity_label"], "Approval task completed")

    def test_artifact_on_cdp_workflow_shows_cdp_builder(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={},
            created_by=self.actor,
        )
        art = Artifact.objects.create(
            artifact_type="CDP_APPROVED_JSON",
            workflow=wf,
            uploaded_by=self.actor,
            file="artifacts/cdp/x.json",
            original_name="approved.json",
        )
        log = _log(
            self.actor,
            "ARTIFACT_UPLOADED",
            "Artifact",
            art.pk,
            after={"artifact_type": "CDP_APPROVED_JSON"},
        )
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "CDP Builder")
        self.assertIn("approved.json", d["record_label"])

    def test_unknown_entity_does_not_crash(self):
        log = _log(self.actor, "MY_CUSTOM_UNKNOWN_ACTION", "UnknownEntityType", 99999)
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Other")
        self.assertEqual(d["activity_label"], "My Custom Unknown Action")
        self.assertIn("UnknownEntityType", d["record_label"])
        self.assertIn("MY_CUSTOM_UNKNOWN_ACTION", d["technical_reference"])

    def test_historical_certificate_preview_download_row_renders(self):
        """Legacy central rows remain readable; display helper is tolerant."""
        from apps.certificates.models import CertificateRequest

        req = CertificateRequest.objects.create(
            created_by=self.actor,
            unit_snapshot="U",
            department_snapshot="D",
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Talk",
        )
        log = _log(
            self.actor,
            "CERTIFICATE_DOCX_PREVIEW_DOWNLOADED",
            "CertificateRequest",
            req.pk,
            after={"preview_docx": "x.docx"},
        )
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Certificates & Recognition")
        self.assertIn("Certificate", d["activity_label"])
        self.assertIn("CERTIFICATE_DOCX_PREVIEW_DOWNLOADED", d["technical_reference"])

    def test_historical_certificate_preview_generated_row_renders(self):
        """Legacy central preview-generated rows remain readable; display helper is tolerant."""
        from apps.certificates.models import CertificateRequest

        req = CertificateRequest.objects.create(
            created_by=self.actor,
            unit_snapshot="U",
            department_snapshot="D",
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Talk",
        )
        log = _log(
            self.actor,
            "CERTIFICATE_DOCX_PREVIEW_GENERATED",
            "CertificateRequest",
            req.pk,
            after={"preview_docx": "y.docx"},
        )
        d = build_audit_log_display(log)
        self.assertEqual(d["module_label"], "Certificates & Recognition")
        self.assertIn("Certificate", d["activity_label"])
        self.assertIn("CERTIFICATE_DOCX_PREVIEW_GENERATED", d["technical_reference"])

    def test_observatory_bulk_scan_audit_display_labels(self):
        log_q = _log(
            self.actor,
            "OBSERVATORY_BULK_SCAN_QUEUED",
            "ObservatoryBulkScan",
            "BRANCH:Branch · Muscat",
            after={"active_scope_label": "Branch · Muscat"},
        )
        d_q = build_audit_log_display(log_q)
        self.assertEqual(d_q["module_label"], "The Observatory")
        self.assertEqual(d_q["activity_label"], "Observatory bulk AI brief scans queued")
        self.assertIn("Muscat", d_q["record_label"])

        log_n = _log(
            self.actor,
            "OBSERVATORY_BULK_SCAN_NOOP",
            "ObservatoryBulkScan",
            "UNIT:Unit · CE",
            after={"active_scope_label": "Unit · CE"},
        )
        self.assertEqual(
            build_audit_log_display(log_n)["activity_label"],
            "Observatory bulk AI brief scan checked",
        )

        log_b = _log(
            self.actor,
            "OBSERVATORY_BULK_SCAN_BLOCKED",
            "ObservatoryBulkScan",
            "DEPARTMENT:Department · Eng",
            after={"active_scope_label": "Department · Eng"},
        )
        self.assertEqual(
            build_audit_log_display(log_b)["activity_label"],
            "Observatory bulk AI brief scan blocked",
        )
