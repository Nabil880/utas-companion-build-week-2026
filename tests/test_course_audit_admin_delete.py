"""Superuser administrative removal of Course Audit requests."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.admin_delete import administratively_delete_course_audit_request
from apps.course_audit.models import CourseAuditRequest
from apps.dashboard.audit_display import build_audit_log_display
from apps.workflows.models import AuditLog, Task, WorkflowInstance

User = get_user_model()


class CourseAuditAdminDeleteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.lecturer_role = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.creator = User.objects.create_user(
            username="ca_del_creator",
            email="creator-del@example.com",
            password="pass-course-audit-del",
            first_name="Course",
            last_name="Coordinator",
        )
        cls.superuser = User.objects.create_superuser(
            username="ca_del_super",
            email="super-del@example.com",
            password="pass-course-audit-del",
        )
        cls.other = User.objects.create_user(
            username="ca_del_other",
            email="other-del@example.com",
            password="pass-course-audit-del",
        )
        StaffProfile.objects.create(
            user=cls.creator,
            name="Course Coordinator",
            email=cls.creator.email,
            role=cls.lecturer_role,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.other,
            name="Other Staff",
            email=cls.other.email,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        cls.course = Course.objects.create(
            code="EGCO3120",
            title="DATABASE MANAGEMENT SYSTEMS",
            unit="EECE",
            active=True,
        )
        cls.cdp = CDPDocument.objects.create(
            owner=cls.creator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            # Branch required after CA-1/CA-2: Course Audit create blocks branchless approved CDPs.
            branch="MUSCAT",
            data={"faculty": [{"name": "Course Coordinator", "email": cls.creator.email}]},
        )

    def _login(self, user):
        password = "pass-course-audit-del"
        self.client.login(username=user.username, password=password)

    def _make_request(self, *, status="DRAFT"):
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code, "cdp_document_id": self.cdp.id},
            created_by=self.creator,
        )
        return CourseAuditRequest.objects.create(
            workflow=workflow,
            course=self.course,
            cdp_document=self.cdp,
            created_by=self.creator,
            status=status,
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
        )

    def test_superuser_sees_admin_delete_action(self):
        req = self._make_request()
        self._login(self.superuser)
        response = self.client.get(reverse("course_audit_detail", args=[req.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Administrative removal")
        self.assertContains(response, 'name="action" value="admin_delete"', html=False)

    def test_normal_user_does_not_see_admin_delete_action(self):
        req = self._make_request()
        self._login(self.creator)
        response = self.client.get(reverse("course_audit_detail", args=[req.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Administrative removal")

    def test_non_superuser_post_admin_delete_returns_403(self):
        req = self._make_request()
        self._login(self.creator)
        response = self.client.post(
            reverse("course_audit_detail", args=[req.pk]),
            {"action": "admin_delete", "deletion_reason": "Should not work"},
        )
        self.assertEqual(response.status_code, 403)
        req.refresh_from_db()
        self.assertFalse(req.is_deleted)

    def test_superuser_post_marks_deleted_and_stores_metadata(self):
        req = self._make_request()
        self._login(self.superuser)
        response = self.client.post(
            reverse("course_audit_detail", args=[req.pk]),
            {"action": "admin_delete", "deletion_reason": "Started in error"},
        )
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertTrue(req.is_deleted)
        self.assertIsNotNone(req.deleted_at)
        self.assertEqual(req.deleted_by_id, self.superuser.pk)
        self.assertEqual(req.deletion_reason, "Started in error")

    def test_deleted_audit_hidden_from_list(self):
        req = self._make_request()
        administratively_delete_course_audit_request(
            req=req,
            actor=self.superuser,
            reason="Test hide from list",
        )
        self._login(self.superuser)
        response = self.client.get(reverse("course_audit_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.course.code)

    def test_deleted_audit_allows_new_audit_for_same_cdp(self):
        req = self._make_request()
        administratively_delete_course_audit_request(
            req=req,
            actor=self.superuser,
            reason="Allow recreate",
        )
        self._login(self.creator)
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp.pk},
        )
        self.assertEqual(response.status_code, 302)
        active = CourseAuditRequest.objects.filter(
            cdp_document=self.cdp,
            created_by=self.creator,
            is_deleted=False,
        )
        self.assertEqual(active.count(), 1)

    def test_admin_delete_writes_central_audit_log(self):
        req = self._make_request()
        prior_count = AuditLog.objects.filter(entity_type="CourseAuditRequest", entity_id=str(req.pk)).count()
        administratively_delete_course_audit_request(
            req=req,
            actor=self.superuser,
            reason="Audit log test",
        )
        log = AuditLog.objects.filter(
            action="COURSE_AUDIT_ADMIN_DELETED",
            entity_type="CourseAuditRequest",
            entity_id=str(req.pk),
        ).latest("created_at")
        self.assertEqual(log.actor_id, self.superuser.pk)
        self.assertEqual(log.before.get("course_code"), self.course.code)
        self.assertTrue(log.after.get("is_deleted"))
        self.assertEqual(
            AuditLog.objects.filter(entity_type="CourseAuditRequest", entity_id=str(req.pk)).count(),
            prior_count + 1,
        )

    def test_previous_audit_log_rows_preserved(self):
        req = self._make_request()
        AuditLog.objects.create(
            actor=self.creator,
            action="COURSE_AUDIT_CREATED",
            entity_type="CourseAuditRequest",
            entity_id=str(req.pk),
            after={"course": self.course.code},
        )
        before_ids = set(
            AuditLog.objects.filter(entity_type="CourseAuditRequest", entity_id=str(req.pk)).values_list(
                "pk", flat=True
            )
        )
        administratively_delete_course_audit_request(
            req=req,
            actor=self.superuser,
            reason="Preserve prior logs",
        )
        after_ids = set(
            AuditLog.objects.filter(entity_type="CourseAuditRequest", entity_id=str(req.pk)).values_list(
                "pk", flat=True
            )
        )
        self.assertTrue(before_ids.issubset(after_ids))
        self.assertIn(
            "COURSE_AUDIT_CREATED",
            AuditLog.objects.filter(pk__in=before_ids).values_list("action", flat=True),
        )

    def test_audit_display_renders_admin_deleted_clearly(self):
        req = self._make_request()
        administratively_delete_course_audit_request(
            req=req,
            actor=self.superuser,
            reason="Display label test",
        )
        log = AuditLog.objects.filter(action="COURSE_AUDIT_ADMIN_DELETED", entity_id=str(req.pk)).latest(
            "created_at"
        )
        display = build_audit_log_display(log)
        self.assertEqual(display["module_label"], "Course Audit")
        self.assertEqual(display["activity_label"], "Course audit administratively deleted")
        self.assertIn(self.course.code, display["record_label"])
        self.assertIn("DATABASE MANAGEMENT", display["record_label"])

    def test_open_workflow_tasks_closed_on_admin_delete(self):
        req = self._make_request()
        task = Task.objects.create(
            workflow=req.workflow,
            task_type="COURSE_AUDIT_PC_REVIEW_SIGN",
            title=f"Course Audit PC review: {self.course.code}",
            status="TODO",
            assigned_to=self.creator,
            payload={"course_audit_request_id": req.id},
        )
        administratively_delete_course_audit_request(
            req=req,
            actor=self.superuser,
            reason="Close tasks",
        )
        task.refresh_from_db()
        self.assertEqual(task.status, "DONE")
        self.assertIsNotNone(task.completed_at)

    def test_deleted_audit_detail_not_available_to_normal_user(self):
        req = self._make_request()
        administratively_delete_course_audit_request(
            req=req,
            actor=self.superuser,
            reason="Hide detail",
        )
        self._login(self.creator)
        response = self.client.get(reverse("course_audit_detail", args=[req.pk]))
        self.assertEqual(response.status_code, 404)

    def test_superuser_sees_deleted_message_page(self):
        req = self._make_request()
        administratively_delete_course_audit_request(
            req=req,
            actor=self.superuser,
            reason="Superuser deleted view",
        )
        self._login(self.superuser)
        response = self.client.get(reverse("course_audit_detail", args=[req.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Course audit removed")
