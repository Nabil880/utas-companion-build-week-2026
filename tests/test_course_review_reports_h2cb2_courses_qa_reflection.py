"""H2C-B2 confirmed attendance reflection in Courses QA and review queues."""

from django.urls import reverse

from apps.course_workspace.attendance_self_assessment_services import update_attendance_self_assessment
from apps.course_workspace.course_file_audit_readiness import summarize_course_file_audit_readiness
from apps.course_workspace.qa_review_services import queue_course_review_verification, save_attendance_verification

from tests.test_course_review_reports_h2cb2_attendance_verification import AttendanceVerificationBase


class AttendanceQaReflectionTests(AttendanceVerificationBase):
    def _row(self, key):
        return next(
            row for row in summarize_course_file_audit_readiness(self.offering, self.staff.staff_profile)
            if row.item_key == key
        )

    def test_unconfirmed_falls_back_to_staff_self_assessment(self):
        self.assertEqual(self._row("cf04").system_status, "NOT_OK")
        self.assertIn("Staff self-assessment: No", self._row("cf04").source_label)

    def test_confirmed_values_supersede_status_and_preserve_staff_source(self):
        data = self.values(qa_value_cf04="YES", qa_value_cf05="NO", qa_value_cf08="NA")
        save_attendance_verification(self.qa_head, entry_id=self.entry.pk, data=data, confirm=True)
        self.assertEqual(self._row("cf04").system_status, "AVAILABLE")
        self.assertEqual(self._row("cf05").system_status, "NOT_OK")
        self.assertEqual(self._row("cf08").system_status, "NOT_APPLICABLE")
        self.assertIn("QA verification: Yes", self._row("cf04").source_label)
        self.assertIn("Staff self-assessment: No", self._row("cf04").source_label)
        self.assessment.refresh_from_db()
        self.assertEqual(self.assessment.cf04_attendance_record, "NO")

    def test_staff_page_shows_qa_source_and_helper(self):
        save_attendance_verification(self.qa_head, entry_id=self.entry.pk, data=self.values(), confirm=True)
        self.client.force_login(self.staff)
        response = self.client.get(reverse("course_workspace:semester_qa_compliance"))
        self.assertContains(response, "QA verification: Yes")
        self.assertContains(response, "Staff self-assessment: No")
        self.assertContains(response, "Some attendance items include QA-confirmed verification")

    def test_score_uses_confirmed_values_then_falls_back_when_removed(self):
        before = sum(1 for key in ("cf04", "cf05", "cf06", "cf07", "cf08") if self._row(key).system_status in {"AVAILABLE", "NOT_APPLICABLE"})
        data = self.values()
        save_attendance_verification(self.qa_head, entry_id=self.entry.pk, data=data, confirm=True)
        after = sum(1 for key in ("cf04", "cf05", "cf06", "cf07", "cf08") if self._row(key).system_status in {"AVAILABLE", "NOT_APPLICABLE"})
        self.assertGreater(after, before)
        self.entry.status = "REMOVED"
        self.entry.save(update_fields=["status"])
        self.assertEqual(self._row("cf04").system_status, "NOT_OK")

    def test_confirmed_listing_queue_and_requeue_reuse_entry(self):
        save_attendance_verification(self.qa_head, entry_id=self.entry.pk, data=self.values(), confirm=True)
        self.client.force_login(self.qa_head)
        reports = self.client.get(reverse("course_workspace:course_review_reports"))
        queue = self.client.get(reverse("course_workspace:course_review_reports_verify_queue"))
        self.assertContains(reports, "Attendance confirmed")
        self.assertContains(reports, "Open verification")
        self.assertContains(queue, self.qa_head.get_username())
        same, created = queue_course_review_verification(
            self.qa_head, course_offering_id=self.offering.pk, staff_profile_id=self.staff.staff_profile.pk
        )
        self.assertFalse(created)
        self.assertEqual(same.pk, self.entry.pk)

    def test_draft_does_not_change_staff_page_status(self):
        save_attendance_verification(self.qa_head, entry_id=self.entry.pk, data=self.values(), confirm=False)
        self.assertEqual(self._row("cf04").system_status, "NOT_OK")
