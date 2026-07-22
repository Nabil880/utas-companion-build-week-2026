"""H2C-B3 final result reflection in staff and review pages."""

from django.urls import reverse

from apps.course_workspace.qa_review_services import save_full_evidence_verification

from tests.test_course_review_reports_h2cb2_attendance_verification import (
    AttendanceVerificationBase,
)
from tests.test_course_review_reports_h2cb3_full_review import full_values


class CoursesQaFinalResultTests(AttendanceVerificationBase):
    def _staff_page(self):
        self.client.force_login(self.staff)
        return self.client.get(reverse("course_workspace:semester_qa_compliance"))

    def _confirm(self):
        save_full_evidence_verification(
            self.qa_head,
            entry_id=self.entry.pk,
            data=full_values(qa_value_cf04="YES"),
            confirm_final=True,
        )

    def test_final_card_absent_before_confirmation(self):
        response = self._staff_page()
        self.assertContains(response, "Current evidence result")
        self.assertNotContains(response, "<strong>Final QA result</strong>", html=False)

    def test_staff_page_shows_separate_final_card_and_row_notes(self):
        self._confirm()
        response = self._staff_page()
        self.assertContains(response, "Current evidence result")
        self.assertContains(response, "Final QA result")
        self.assertContains(response, "Score: <strong>100</strong> / 100", html=False)
        self.assertContains(response, "Exceed Expectations")
        self.assertContains(response, self.qa_head.get_username())
        self.assertContains(response, "Final QA: Checked")
        self.assertContains(response, "Final QA: Yes")
        self.assertContains(response, "Staff self-assessment: No")
        self.assertNotContains(response, 'name="qa_value_cf01"')

    def test_review_listing_shows_final_status_score_and_open_action(self):
        self._confirm()
        self.client.force_login(self.qa_head)
        response = self.client.get(reverse("course_workspace:course_review_reports"))
        self.assertContains(response, "Final confirmed")
        self.assertContains(response, "100")
        self.assertContains(response, "Exceed Expectations")
        self.assertContains(response, "Open verification")

    def test_queue_keeps_final_entry_and_confirmation_identity(self):
        self._confirm()
        self.client.force_login(self.qa_head)
        response = self.client.get(
            reverse("course_workspace:course_review_reports_verify_queue")
        )
        self.assertContains(response, "Final confirmed")
        self.assertContains(response, "Exceed Expectations")
        self.assertContains(response, self.qa_head.get_username())
