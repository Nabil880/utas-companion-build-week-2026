"""Course Audit AI queue permissions."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase

from apps.course_audit.models import CourseAuditRequest
from apps.course_audit.permissions import user_may_queue_course_audit_ai

User = get_user_model()


class CourseAuditAiQueuePermissionTests(SimpleTestCase):
    def _req(self, *, status: str, pc_id: int = 1):
        return CourseAuditRequest(status=status, pc_assigned_to_id=pc_id)

    @patch("apps.course_audit.permissions.user_is_deputy_pc", return_value=False)
    @patch("apps.course_audit.permissions.user_effective_role_in", return_value=True)
    def test_pc_may_queue_at_sent_to_pc(self, _role, _deputy):
        user = User(id=1, is_superuser=False)
        req = self._req(status="SENT_TO_PC", pc_id=1)
        self.assertTrue(user_may_queue_course_audit_ai(user, req))

    @patch("apps.course_audit.permissions.user_is_deputy_pc", return_value=False)
    @patch("apps.course_audit.permissions.user_effective_role_in", return_value=True)
    def test_pc_may_not_rerun_after_ai_audited(self, _role, _deputy):
        user = User(id=1, is_superuser=False)
        req = self._req(status="AI_AUDITED", pc_id=1)
        self.assertFalse(user_may_queue_course_audit_ai(user, req))

    def test_superuser_may_rerun_after_ai_audited(self):
        user = User(id=99, is_superuser=True)
        req = self._req(status="AI_AUDITED", pc_id=99)
        self.assertTrue(user_may_queue_course_audit_ai(user, req))
