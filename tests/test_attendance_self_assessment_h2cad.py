"""COURSE-WORKSPACE-H2C-A-D — Attendance staff self-assessment (cf04–cf08)."""

from django.test import Client
from django.urls import reverse

from apps.course_workspace.attendance_self_assessment_services import (
    AttendanceSelfAssessmentError,
    get_attendance_readiness_for_offering,
    get_attendance_self_assessment,
    get_or_create_attendance_self_assessment,
    update_attendance_self_assessment,
    user_can_edit_attendance_self_assessment,
    user_can_view_attendance_self_assessment,
)
from apps.course_workspace.course_file_audit_constants import (
    AUDIT_ATTENDANCE_SELF_ASSESSMENT_CREATED,
    AUDIT_ATTENDANCE_SELF_ASSESSMENT_UPDATED,
    ROW_DEF_BY_KEY,
    STAFF_HIDDEN_ITEM_KEYS,
)
from apps.course_workspace.course_file_audit_readiness import (
    summarize_course_file_audit_readiness,
)
from apps.course_workspace.models import CourseAttendanceSelfAssessment
from apps.workflows.models import AuditLog

from tests.test_elearning_verification_h2cac import ElearningBase


class AttendanceBase(ElearningBase):
    def _make(self, actor=None):
        assessment, _ = get_or_create_attendance_self_assessment(
            actor or self.superuser, self.offering, self.coord.staff_profile
        )
        return assessment

    def _readiness(self, key):
        rows = summarize_course_file_audit_readiness(
            self.offering, audited_staff_profile=self.coord.staff_profile
        )
        return next(r for r in rows if r.item_key == key)


class ModelServiceTests(AttendanceBase):
    def test_can_create(self):
        a = self._make()
        self.assertEqual(a.course_offering, self.offering)
        self.assertEqual(a.staff_profile, self.coord.staff_profile)

    def test_duplicate_reused(self):
        a1 = self._make()
        a2, created = get_or_create_attendance_self_assessment(
            self.superuser, self.offering, self.coord.staff_profile
        )
        self.assertEqual(a1.pk, a2.pk)
        self.assertFalse(created)
        self.assertEqual(
            CourseAttendanceSelfAssessment.objects.filter(
                course_offering=self.offering, staff_profile=self.coord.staff_profile
            ).count(),
            1,
        )

    def test_scope_snapshot(self):
        a = self._make()
        self.assertEqual(a.branch, self.offering.branch)
        self.assertEqual(a.unit, self.offering.unit)
        self.assertEqual(a.course, self.course)
        self.assertEqual(a.term, self.term)

    def test_creation_writes_audit(self):
        a = self._make()
        self.assertTrue(
            AuditLog.objects.filter(
                action=AUDIT_ATTENDANCE_SELF_ASSESSMENT_CREATED,
                entity_type="CourseAttendanceSelfAssessment",
                entity_id=a.pk,
            ).exists()
        )

    def test_owner_can_edit(self):
        a = self._make()
        self.assertTrue(user_can_edit_attendance_self_assessment(self.coord, a))

    def test_unrelated_cannot_edit(self):
        a = self._make()
        self.assertFalse(user_can_edit_attendance_self_assessment(self.unrelated, a))

    def test_cross_branch_cannot_edit(self):
        a = self._make()
        self.assertFalse(user_can_edit_attendance_self_assessment(self.cross_branch, a))

    def test_pc_can_view_not_edit(self):
        a = self._make()
        self.assertTrue(user_can_view_attendance_self_assessment(self.pc, a))
        self.assertFalse(user_can_edit_attendance_self_assessment(self.pc, a))

    def test_hou_can_view_not_edit(self):
        a = self._make()
        self.assertTrue(user_can_view_attendance_self_assessment(self.hou, a))
        self.assertFalse(user_can_edit_attendance_self_assessment(self.hou, a))

    def test_superuser_can_edit(self):
        a = self._make()
        self.assertTrue(user_can_edit_attendance_self_assessment(self.superuser, a))


class ChoiceTests(AttendanceBase):
    def _update(self, actor, **values):
        a = get_attendance_self_assessment(self.offering, self.coord.staff_profile) or self._make()
        return update_attendance_self_assessment(actor, a, values)

    def test_cf04_accepts_yes_no_blank(self):
        for v in ("YES", "NO", "BLANK"):
            a = self._update(self.coord, cf04_attendance_record=v)
            self.assertEqual(a.cf04_attendance_record, v)

    def test_cf05_accepts_yes_no_blank(self):
        a = self._update(self.coord, cf05_classroom_attendance="YES")
        self.assertEqual(a.cf05_classroom_attendance, "YES")

    def test_cf06_accepts_yes_no_blank(self):
        a = self._update(self.coord, cf06_cims_uploaded_regularly="NO")
        self.assertEqual(a.cf06_cims_uploaded_regularly, "NO")

    def test_cf07_accepts_yes_no_blank(self):
        a = self._update(self.coord, cf07_cims_sample_available="YES")
        self.assertEqual(a.cf07_cims_sample_available, "YES")

    def test_cf08_accepts_na(self):
        a = self._update(self.coord, cf08_warning_letters="NA")
        self.assertEqual(a.cf08_warning_letters, "NA")

    def test_cf04_rejects_na(self):
        with self.assertRaises(AttendanceSelfAssessmentError):
            self._update(self.coord, cf04_attendance_record="NA")

    def test_invalid_choice_rejected(self):
        with self.assertRaises(AttendanceSelfAssessmentError):
            self._update(self.coord, cf04_attendance_record="MAYBE")


class ReadinessTests(AttendanceBase):
    def test_blank_is_pending(self):
        self._make()
        self.assertEqual(self._readiness("cf04").system_status, "PENDING")

    def test_yes_available_with_source(self):
        a = self._make()
        update_attendance_self_assessment(self.coord, a, {"cf04_attendance_record": "YES"})
        row = self._readiness("cf04")
        self.assertEqual(row.system_status, "AVAILABLE")
        self.assertIn("Staff self-assessment", row.source_label)

    def test_no_maps_not_ok(self):
        a = self._make()
        update_attendance_self_assessment(self.coord, a, {"cf05_classroom_attendance": "NO"})
        self.assertEqual(self._readiness("cf05").system_status, "NOT_OK")

    def test_cf08_na_maps_not_applicable(self):
        a = self._make()
        update_attendance_self_assessment(self.coord, a, {"cf08_warning_letters": "NA"})
        self.assertEqual(self._readiness("cf08").system_status, "NOT_APPLICABLE")

    def test_wording_not_qa_verification(self):
        a = self._make()
        update_attendance_self_assessment(self.coord, a, {"cf04_attendance_record": "YES"})
        row = self._readiness("cf04")
        self.assertIn("self-assessment", row.source_label.lower())
        self.assertNotIn("QA verified", row.source_label)

    def test_readiness_via_service_helper(self):
        self._make()
        data = get_attendance_readiness_for_offering(self.offering, self.coord.staff_profile)
        self.assertEqual(set(data.keys()), {"cf04", "cf05", "cf06", "cf07", "cf08"})


class QaDisplayTests(AttendanceBase):
    def setUp(self):
        self.qa_url = reverse("course_workspace:semester_qa_compliance")

    def _login(self, username):
        c = Client()
        self.assertTrue(c.login(username=username, password="pass"))
        return c

    def test_action_column_present(self):
        resp = self._login("fu_coord").get(self.qa_url)
        self.assertContains(resp, ">Action<")

    def test_owner_sees_dropdowns(self):
        resp = self._login("fu_coord").get(self.qa_url)
        self.assertContains(resp, 'name="cf04_attendance_record"')
        self.assertContains(resp, 'name="cf08_warning_letters"')

    def test_cf08_has_na_option(self):
        resp = self._login("fu_coord").get(self.qa_url)
        self.assertContains(resp, 'value="NA"')

    def test_assigned_lecturer_sees_own_attendance_dropdowns(self):
        # H2C-A-E: assigned lecturers self-assess for themselves (not the coordinator).
        resp = self._login("ev_staff2").get(self.qa_url)
        self.assertContains(resp, 'name="cf04_attendance_record"')

    def test_pc_without_assignment_no_attendance_dropdown(self):
        # Courses QA lists assignment-scoped cards; PC without assignment sees no dropdowns.
        resp = self._login("fu_pc").get(self.qa_url)
        self.assertNotContains(resp, 'name="cf04_attendance_record"')

    def test_save_updates_statuses(self):
        c = self._login("fu_coord")
        save_url = reverse(
            "course_workspace:attendance_self_assessment_save", args=[self.offering.pk]
        )
        resp = c.post(
            save_url,
            {
                "cf04_attendance_record": "YES",
                "cf05_classroom_attendance": "YES",
                "cf06_cims_uploaded_regularly": "YES",
                "cf07_cims_sample_available": "YES",
                "cf08_warning_letters": "NA",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self._readiness("cf04").system_status, "AVAILABLE")
        self.assertEqual(self._readiness("cf08").system_status, "NOT_APPLICABLE")

    def test_save_writes_update_audit(self):
        c = self._login("fu_coord")
        save_url = reverse(
            "course_workspace:attendance_self_assessment_save", args=[self.offering.pk]
        )
        c.post(save_url, {"cf04_attendance_record": "YES"})
        self.assertTrue(
            AuditLog.objects.filter(
                action=AUDIT_ATTENDANCE_SELF_ASSESSMENT_UPDATED,
                entity_type="CourseAttendanceSelfAssessment",
            ).exists()
        )

    def test_opening_qa_page_no_audit(self):
        c = self._login("fu_coord")
        before = AuditLog.objects.count()
        c.get(self.qa_url)
        self.assertEqual(AuditLog.objects.count(), before)


class Cf16DeprecationTests(AttendanceBase):
    def test_cf16_still_in_internal_constants(self):
        self.assertIn("cf16", ROW_DEF_BY_KEY)
        self.assertIn("cf16", STAFF_HIDDEN_ITEM_KEYS)

    def test_cf16_still_in_readiness(self):
        rows = summarize_course_file_audit_readiness(
            self.offering, audited_staff_profile=self.coord.staff_profile
        )
        self.assertTrue(any(r.item_key == "cf16" for r in rows))

    def test_item8_hidden_staff_facing(self):
        c = Client()
        self.assertTrue(c.login(username="fu_coord", password="pass"))
        resp = c.get(reverse("course_workspace:semester_qa_compliance"))
        self.assertNotContains(
            resp, "Satisfactory Organization &amp; Presentation of Course File"
        )
