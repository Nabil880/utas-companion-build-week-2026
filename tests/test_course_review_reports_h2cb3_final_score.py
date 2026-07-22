"""H2C-B3 separate final QA score and confirmation."""

from apps.course_workspace.models import CourseReviewVerificationEntry
from apps.course_workspace.qa_review_services import (
    AUDIT_COURSE_REVIEW_VERIFICATION_FINAL_CONFIRMED,
    calculate_final_qa_score_for_verification,
    save_full_evidence_verification,
)
from apps.workflows.models import AuditLog

from tests.test_course_review_reports_h2cb2_attendance_verification import (
    AttendanceVerificationBase,
)
from tests.test_course_review_reports_h2cb3_full_review import full_values


class FinalQaScoreTests(AttendanceVerificationBase):
    def _confirm(self, **overrides):
        return save_full_evidence_verification(
            self.qa_head,
            entry_id=self.entry.pk,
            data=full_values(**overrides),
            confirm_final=True,
        )

    def test_all_checked_is_100_and_exceed(self):
        self._confirm()
        self.entry.refresh_from_db()
        self.assertEqual(float(self.entry.final_score), 100.0)
        self.assertEqual(
            self.entry.final_result,
            CourseReviewVerificationEntry.FinalResult.EXCEED_EXPECTATIONS,
        )
        self.assertEqual(self.entry.final_confirmed_by, self.qa_head)
        self.assertIsNotNone(self.entry.final_confirmed_at)
        self.assertEqual(self.entry.verification_items.count(), 15)
        self.assertTrue(
            all(item.confirmed_value_snapshot == "YES" for item in self.entry.verification_items.all())
        )

    def test_major_no_removes_15_and_gives_meet(self):
        self._confirm(qa_value_cf01="NO")
        self.entry.refresh_from_db()
        self.assertEqual(float(self.entry.final_score), 85.0)
        self.assertEqual(self.entry.get_final_result_display(), "Meet Expectations")

    def test_minor_and_major_no_use_qa_values_not_current_evidence(self):
        self._confirm(qa_value_cf01="NO", qa_value_cf03="NO")
        self.entry.refresh_from_db()
        self.assertEqual(float(self.entry.final_score), 82.5)
        self.assertEqual(self.entry.get_final_result_display(), "Meet Expectations")
        self.assertEqual(calculate_final_qa_score_for_verification(self.entry).score, 82.5)

    def test_below_band(self):
        self._confirm(qa_value_cf01="NO", qa_value_cf02="NO")
        self.entry.refresh_from_db()
        self.assertEqual(float(self.entry.final_score), 70.0)
        self.assertEqual(self.entry.get_final_result_display(), "Below Expectations")

    def test_valid_na_receives_full_credit_for_instructor(self):
        self.entry.role_snapshot = "INSTRUCTOR"
        self.entry.save(update_fields=["role_snapshot"])
        self._confirm(
            qa_value_cf08="NA", qa_value_cf09="NA", qa_value_cf10="NA",
            qa_value_cf11="NA", qa_value_cf12="NA",
        )
        self.entry.refresh_from_db()
        self.assertEqual(float(self.entry.final_score), 100.0)

    def test_reconfirm_updates_result_and_audits_without_duplicates(self):
        self._confirm()
        self.entry.refresh_from_db()
        first_at = self.entry.final_confirmed_at
        self._confirm(qa_value_cf01="NO", qa_value_cf02="NO")
        self.entry.refresh_from_db()
        self.assertEqual(float(self.entry.final_score), 70.0)
        self.assertGreaterEqual(self.entry.final_confirmed_at, first_at)
        self.assertEqual(self.entry.verification_items.count(), 15)
        self.assertEqual(
            AuditLog.objects.filter(
                action=AUDIT_COURSE_REVIEW_VERIFICATION_FINAL_CONFIRMED
            ).count(),
            2,
        )
