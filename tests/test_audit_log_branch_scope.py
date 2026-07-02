"""BS-2A: AuditLog scope field population for branch-hardened modules."""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.cdp_builder.views import _audit as cdp_audit
from apps.course_audit.models import CourseAuditRequest
from apps.course_audit.services import _audit as course_audit_audit
from apps.exam_moderation.models import ExamModerationRequest
from apps.exam_moderation.views import _audit as exam_audit
from apps.final_results.models import FinalResultsOffering
from apps.final_results.services import audit_final_results_offering
from apps.workflows.audit_log import create_audit_log, resolve_audit_scope
from apps.workflows.models import AuditLog, Task, WorkflowInstance

User = get_user_model()


class AuditLogBranchScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_user(
            username="bs2a_actor",
            email="bs2a.actor@example.com",
            password="pass-bs2a",
        )
        cls.course = Course.objects.create(
            code="BS2A4400",
            title="Branch Scope Audit Course",
            active=True,
            branch=UtasBranch.SOHAR,
            unit="Engineering Computing",
            department="Engineering",
            specialization="Computer Engineering",
        )
        cls.cdp = CDPDocument.objects.create(
            owner=cls.actor,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={},
        )
        cls.offering = FinalResultsOffering.objects.create(
            course=cls.course,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            created_by=cls.actor,
        )
        cls.exam_request = ExamModerationRequest.objects.create(
            created_by=cls.actor,
            owner=cls.actor,
            source_type="COURSE_DB",
            source_course=cls.course,
            semester="Spring",
            academic_year="2025-26",
            unit="Engineering Computing",
            course_code=cls.course.code,
            course_title=cls.course.title,
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            branch=UtasBranch.MUSCAT,
            status="DRAFT",
        )
        cls.cdp_workflow = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={"course_code": cls.course.code},
            created_by=cls.actor,
        )
        cls.cdp.workflow = cls.cdp_workflow
        cls.cdp.save(update_fields=["workflow"])

        cls.ca_workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": cls.course.code, "cdp_document_id": cls.cdp.pk},
            created_by=cls.actor,
        )
        cls.course_audit_request = CourseAuditRequest.objects.create(
            workflow=cls.ca_workflow,
            course=cls.course,
            cdp_document=cls.cdp,
            branch=UtasBranch.MUSCAT,
            created_by=cls.actor,
            status="IN_PROGRESS",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
        )

    def test_cdp_audit_row_gets_scope_branch_from_document(self):
        cdp_audit(self.actor, "CDP_TEST", "CDPDocument", self.cdp.pk)
        row = AuditLog.objects.latest("id")
        self.assertEqual(row.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(row.scope_course_code, self.course.code)

    def test_final_results_offering_audit_row_gets_scope_branch(self):
        audit_final_results_offering(self.actor, "CGA_TEST", self.offering)
        row = AuditLog.objects.latest("id")
        self.assertEqual(row.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(row.scope_course_code, self.course.code)
        self.assertEqual(row.scope_specialization, "Computer Engineering")
        self.assertEqual(row.scope_unit, "Engineering Computing")
        self.assertEqual(row.scope_department, "Engineering")

    def test_exam_moderation_audit_row_gets_scope_branch(self):
        exam_audit(self.actor, "EXAM_TEST", "ExamModerationRequest", self.exam_request.pk)
        row = AuditLog.objects.latest("id")
        self.assertEqual(row.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(row.scope_course_code, self.course.code)
        self.assertEqual(row.scope_specialization, "Computer Engineering")

    def test_course_audit_request_audit_row_uses_delivery_branch_helper(self):
        course_audit_audit(
            self.actor,
            "CA_TEST",
            "CourseAuditRequest",
            self.course_audit_request.pk,
        )
        row = AuditLog.objects.latest("id")
        self.assertEqual(
            row.scope_branch,
            self.course_audit_request.audit_delivery_branch_for_scoping(),
        )
        self.assertEqual(row.scope_course_code, self.course.code)
        self.assertEqual(row.scope_specialization, "Computer Engineering")

    def test_workflow_instance_scope_picks_up_linked_delivery_branch(self):
        scope = resolve_audit_scope("WorkflowInstance", self.cdp_workflow.pk)
        self.assertEqual(scope.branch, UtasBranch.MUSCAT)
        self.assertEqual(scope.course_code, self.course.code)

    def test_task_scope_picks_up_linked_delivery_branch(self):
        task = Task.objects.create(
            workflow=self.cdp_workflow,
            task_type="CDP_REVIEW",
            title="Review CDP",
        )
        scope = resolve_audit_scope("Task", task.pk)
        self.assertEqual(scope.branch, UtasBranch.MUSCAT)
        self.assertEqual(scope.course_code, self.course.code)

    def test_direct_audit_log_create_still_works_with_blank_scope(self):
        row = AuditLog.objects.create(
            actor=self.actor,
            action="LEGACY",
            entity_type="UnknownEntity",
            entity_id="999",
        )
        self.assertEqual(row.scope_branch, "")
        self.assertEqual(row.scope_course_code, "")
        self.assertEqual(row.scope_specialization, "")

    def test_resolver_returns_blank_for_missing_entity(self):
        scope = resolve_audit_scope("CDPDocument", 999999)
        self.assertEqual(scope.branch, "")
        self.assertEqual(scope.course_code, "")

    def test_resolver_returns_blank_for_unsupported_entity_type(self):
        scope = resolve_audit_scope("SomeOtherModule", 1)
        self.assertEqual(scope.branch, "")
        self.assertEqual(scope.course_code, "")

    def test_resolver_returns_blank_for_ambiguous_workflow_without_domain_link(self):
        workflow = WorkflowInstance.objects.create(
            workflow_type="FYP_TEMPLATE",
            status="DRAFT",
            context={},
            created_by=self.actor,
        )
        scope = resolve_audit_scope("WorkflowInstance", workflow.pk)
        self.assertEqual(scope.branch, "")
        self.assertEqual(scope.course_code, "")

    def test_create_audit_log_does_not_guess_course_branch_for_cdp(self):
        blank_branch_cdp = CDPDocument.objects.create(
            owner=self.actor,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Fall",
            academic_year="2025-26",
            branch="",
            status="DRAFT",
            data={},
        )
        row = create_audit_log(
            self.actor,
            "CDP_BLANK_BRANCH",
            "CDPDocument",
            blank_branch_cdp.pk,
        )
        self.assertEqual(row.scope_branch, "")
        self.assertEqual(row.scope_course_code, self.course.code)
        self.assertNotEqual(row.scope_branch, self.course.branch)
