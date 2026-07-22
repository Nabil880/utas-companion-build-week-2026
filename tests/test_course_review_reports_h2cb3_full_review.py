"""H2C-B3 full cf01-cf15 evidence QA review."""

from django.urls import reverse

from apps.course_workspace.models import CourseReviewVerificationItem
from apps.course_workspace.qa_review_services import (
    AUDIT_COURSE_REVIEW_VERIFICATION_UPDATED,
    CourseReviewError,
    build_verification_detail_context,
    save_full_evidence_verification,
)
from apps.workflows.models import AuditLog

from tests.test_course_review_reports_h2cb2_attendance_verification import (
    AttendanceVerificationBase,
)


def full_values(default="YES", **overrides):
    data = {}
    for number in range(1, 16):
        key = f"cf{number:02d}"
        data[f"qa_value_{key}"] = default
        data[f"qa_remarks_{key}"] = f"Reviewed {key}"
    data.update(overrides)
    return data


class FullReviewItemTests(AttendanceVerificationBase):
    def test_initializes_cf01_to_cf15_without_cf16(self):
        ctx = build_verification_detail_context(self.qa_head, self.entry.pk)
        keys = [row["item"].item_key for row in ctx["evidence_item_rows"]]
        self.assertEqual(keys, [f"cf{number:02d}" for number in range(1, 16)])
        self.assertNotIn("cf16", keys)
        self.assertEqual(self.entry.verification_items.count(), 15)

    def test_preserves_existing_attendance_values_and_remarks(self):
        attendance = build_verification_detail_context(
            self.qa_head, self.entry.pk
        )["attendance_item_rows"]
        item = attendance[0]["item"]
        item.qa_value = "NO"
        item.qa_remarks = "Keep this review"
        item.save(update_fields=["qa_value", "qa_remarks"])
        build_verification_detail_context(self.qa_head, self.entry.pk)
        item.refresh_from_db()
        self.assertEqual(item.qa_value, "NO")
        self.assertEqual(item.qa_remarks, "Keep this review")
        self.assertEqual(self.entry.verification_items.count(), 15)

    def test_current_status_and_source_snapshots_are_populated(self):
        build_verification_detail_context(self.qa_head, self.entry.pk)
        for item in self.entry.verification_items.all():
            self.assertTrue(item.current_status_snapshot)
            self.assertTrue(item.current_source_snapshot)

    def test_model_accepts_yes_no_and_rejects_na_for_applicable_row(self):
        item = CourseReviewVerificationItem(
            verification_entry=self.entry,
            item_key="cf01",
            current_status_snapshot="PENDING",
            qa_value="YES",
        )
        item.full_clean()
        item.qa_value = "NO"
        item.full_clean()
        item.qa_value = "NA"
        with self.assertRaises(Exception):
            item.full_clean()

    def test_role_aware_na_rules(self):
        self.entry.role_snapshot = "INSTRUCTOR"
        self.entry.save(update_fields=["role_snapshot"])
        ctx = build_verification_detail_context(self.qa_head, self.entry.pk)
        by_key = {row["item"].item_key: row for row in ctx["evidence_item_rows"]}
        for key in ("cf09", "cf10", "cf11", "cf12"):
            self.assertTrue(by_key[key]["allow_na"])
            by_key[key]["item"].qa_value = "NA"
            by_key[key]["item"].full_clean()
        self.assertTrue(by_key["cf08"]["allow_na"])
        self.assertFalse(by_key["cf04"]["allow_na"])

    def test_lecturer_course_level_rows_are_not_suggested_na(self):
        self.entry.role_snapshot = "LECTURER"
        self.entry.save(update_fields=["role_snapshot"])
        ctx = build_verification_detail_context(self.qa_head, self.entry.pk)
        by_key = {row["item"].item_key: row for row in ctx["evidence_item_rows"]}
        for key in ("cf10", "cf11", "cf12"):
            self.assertNotEqual(by_key[key]["selected_value"], "NA")


class FullReviewDetailAndDraftTests(AttendanceVerificationBase):
    def test_detail_shows_all_active_rows_controls_and_not_confirmed_card(self):
        self.client.force_login(self.qa_head)
        response = self.client.get(self.detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Staff Timetable")
        self.assertContains(response, "Student Marks")
        self.assertContains(response, 'name="qa_value_cf01"')
        self.assertContains(response, 'name="qa_remarks_cf15"')
        self.assertContains(response, "Not confirmed yet")
        self.assertNotContains(response, 'name="qa_value_cf16"')

    def test_owner_has_read_only_full_table(self):
        self.client.force_login(self.staff)
        response = self.client.get(self.detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Evidence review")
        self.assertNotContains(response, 'name="qa_value_cf01"')

    def test_save_draft_stores_all_values_and_remarks_without_final_result(self):
        save_full_evidence_verification(
            self.qa_head, entry_id=self.entry.pk, data=full_values(), confirm_final=False
        )
        self.entry.refresh_from_db()
        self.assertIsNone(self.entry.final_confirmed_at)
        self.assertIsNone(self.entry.final_score)
        self.assertEqual(self.entry.verification_items.count(), 15)
        self.assertEqual(self.entry.verification_items.get(item_key="cf01").qa_value, "YES")
        self.assertEqual(
            self.entry.verification_items.get(item_key="cf15").qa_remarks,
            "Reviewed cf15",
        )
        self.assertEqual(
            AuditLog.objects.filter(action=AUDIT_COURSE_REVIEW_VERIFICATION_UPDATED).count(),
            1,
        )

    def test_applicable_na_and_final_blank_are_rejected_without_audit(self):
        with self.assertRaises(CourseReviewError):
            save_full_evidence_verification(
                self.qa_head,
                entry_id=self.entry.pk,
                data=full_values(qa_value_cf01="NA"),
            )
        with self.assertRaises(CourseReviewError):
            save_full_evidence_verification(
                self.qa_head,
                entry_id=self.entry.pk,
                data=full_values(qa_value_cf15="BLANK"),
                confirm_final=True,
            )
        self.assertFalse(
            AuditLog.objects.filter(action=AUDIT_COURSE_REVIEW_VERIFICATION_UPDATED).exists()
        )

    def test_opening_detail_creates_no_audit(self):
        before = AuditLog.objects.count()
        build_verification_detail_context(self.qa_head, self.entry.pk)
        self.assertEqual(AuditLog.objects.count(), before)
