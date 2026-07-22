"""COURSE-WORKSPACE-H2C-A-C — Student E-learning Verification (cf13/cf14/cf15)."""

from datetime import timedelta

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.course_workspace.course_delivery_followup_services import set_week1_start_date
from apps.course_workspace.course_file_audit_readiness import (
    summarize_course_file_audit_readiness,
)
from apps.course_workspace.elearning_verification_constants import (
    AUDIT_ELEARNING_VERIFICATION_CREATED,
)
from apps.course_workspace.elearning_verification_services import (
    ElearningVerificationError,
    get_elearning_readiness_for_offering,
    get_or_create_elearning_verification,
    get_verification,
    is_elearning_verification_open_for_week10,
    submit_student_elearning_response,
    summarize_elearning_verification,
    user_can_view_elearning_verification,
)
from apps.course_workspace.models import (
    CourseElearningVerification,
    CourseElearningVerificationResponse,
    CourseStaffAssignment,
)
from apps.course_workspace.services import assign_course_staff
from apps.workflows.models import AuditLog

from tests.test_course_delivery_followup_h2cab import (
    DEPT,
    SPEC,
    UNIT,
    FollowupBase,
    User,
)


class ElearningBase(FollowupBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Head of Unit, same branch + unit.
        cls.hou = User.objects.create_user(
            username="ev_hou", email="ev.hou@example.com", password="pass"
        )
        StaffProfile.objects.create(
            user=cls.hou,
            name="HoU",
            email=cls.hou.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        # A second assigned staff member on the same offering.
        cls.staff2 = User.objects.create_user(
            username="ev_staff2", email="ev.staff2@example.com", password="pass"
        )
        StaffProfile.objects.create(
            user=cls.staff2,
            name="Staff Two",
            email=cls.staff2.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
        )
        assign_course_staff(
            actor=cls.superuser,
            offering=cls.offering,
            staff_profile=cls.staff2.staff_profile,
            role=CourseStaffAssignment.Role.LECTURER,
        )

    # --- helpers ---------------------------------------------------------

    def _open_week10(self):
        set_week1_start_date(
            self.pc, self.offering, timezone.localdate() - timedelta(weeks=9)
        )

    def _before_week10(self):
        set_week1_start_date(self.pc, self.offering, timezone.localdate())

    def _make_verification(self, actor=None):
        verification, _ = get_or_create_elearning_verification(
            actor or self.superuser, self.offering, self.coord.staff_profile
        )
        return verification

    def _add_responses(self, verification, n, *, q1_yes=0, q2_yes=0, q3_yes=0):
        for i in range(n):
            CourseElearningVerificationResponse.objects.create(
                verification=verification,
                student_id=f"S{i:03d}",
                section_number=1,
                q1_uses_platform=i < q1_yes,
                q2_materials_available=i < q2_yes,
                q3_marks_shared=i < q3_yes,
            )

    def _row(self, key, audited=None):
        rows = summarize_course_file_audit_readiness(
            self.offering, audited_staff_profile=audited or self.coord.staff_profile
        )
        return next(r for r in rows if r.item_key == key)


class ModelCreationTests(ElearningBase):
    def test_can_create_verification(self):
        verification = self._make_verification()
        self.assertEqual(verification.course_offering, self.offering)
        self.assertEqual(verification.staff_profile, self.coord.staff_profile)

    def test_token_unique(self):
        v1 = self._make_verification()
        v2, _ = get_or_create_elearning_verification(
            self.superuser, self.offering, self.staff2.staff_profile
        )
        self.assertTrue(v1.token)
        self.assertTrue(v2.token)
        self.assertNotEqual(v1.token, v2.token)

    def test_duplicate_reused_not_recreated(self):
        v1 = self._make_verification()
        v2, created = get_or_create_elearning_verification(
            self.superuser, self.offering, self.coord.staff_profile
        )
        self.assertEqual(v1.pk, v2.pk)
        self.assertFalse(created)
        self.assertEqual(
            CourseElearningVerification.objects.filter(
                course_offering=self.offering, staff_profile=self.coord.staff_profile
            ).count(),
            1,
        )

    def test_creation_writes_audit(self):
        verification = self._make_verification()
        self.assertTrue(
            AuditLog.objects.filter(
                action=AUDIT_ELEARNING_VERIFICATION_CREATED,
                entity_type="CourseElearningVerification",
                entity_id=verification.pk,
            ).exists()
        )


class Week10GatingTests(ElearningBase):
    def test_requires_week1_setup_when_missing(self):
        state = is_elearning_verification_open_for_week10(self.offering)
        self.assertFalse(state.is_open)
        self.assertEqual(state.reason, "Requires Week 1 setup")

    def test_before_week10_shows_opens_on(self):
        self._before_week10()
        state = is_elearning_verification_open_for_week10(self.offering)
        self.assertFalse(state.is_open)
        self.assertIn("Opens on", state.reason)

    def test_after_week10_open(self):
        self._open_week10()
        state = is_elearning_verification_open_for_week10(self.offering)
        self.assertTrue(state.is_open)

    def test_cannot_submit_before_week10(self):
        self._before_week10()
        verification = self._make_verification()
        with self.assertRaises(ElearningVerificationError):
            submit_student_elearning_response(
                verification.token, "S1", 1, {"q1": True, "q2": True, "q3": True}
            )

    def test_can_submit_after_week10(self):
        self._open_week10()
        verification = self._make_verification()
        resp = submit_student_elearning_response(
            verification.token, "S1", 1, {"q1": True, "q2": True, "q3": True}
        )
        self.assertEqual(resp.student_id, "S1")


class StudentFormTests(ElearningBase):
    def setUp(self):
        self.client = Client()
        self._open_week10()
        self.verification = self._make_verification()
        self.form_url = reverse(
            "course_workspace:elearning_verification_student_form",
            args=[self.verification.token],
        )

    def test_form_displays_course_and_staff(self):
        resp = self.client.get(self.form_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.course.code)
        self.assertContains(resp, self.coord.staff_profile.name)

    def test_student_id_required(self):
        with self.assertRaises(ElearningVerificationError):
            submit_student_elearning_response(
                self.verification.token, "", 1, {"q1": True, "q2": True, "q3": True}
            )

    def test_section_required(self):
        with self.assertRaises(ElearningVerificationError):
            submit_student_elearning_response(
                self.verification.token, "S1", "", {"q1": True, "q2": True, "q3": True}
            )

    def test_all_answers_required(self):
        with self.assertRaises(ElearningVerificationError):
            submit_student_elearning_response(
                self.verification.token, "S1", 1, {"q1": True, "q2": None, "q3": True}
            )

    def test_valid_response_saved(self):
        submit_student_elearning_response(
            self.verification.token, "S1", 2, {"q1": True, "q2": False, "q3": True}
        )
        r = CourseElearningVerificationResponse.objects.get(
            verification=self.verification, student_id="S1"
        )
        self.assertEqual(r.section_number, 2)
        self.assertTrue(r.q1_uses_platform)
        self.assertFalse(r.q2_materials_available)

    def test_duplicate_student_updates(self):
        submit_student_elearning_response(
            self.verification.token, "S1", 1, {"q1": True, "q2": True, "q3": True}
        )
        submit_student_elearning_response(
            self.verification.token, "S1", 3, {"q1": False, "q2": False, "q3": False}
        )
        qs = CourseElearningVerificationResponse.objects.filter(
            verification=self.verification, student_id="S1"
        )
        self.assertEqual(qs.count(), 1)
        self.assertEqual(qs.first().section_number, 3)
        self.assertFalse(qs.first().q1_uses_platform)

    def test_unique_student_count(self):
        submit_student_elearning_response(
            self.verification.token, "S1", 1, {"q1": True, "q2": True, "q3": True}
        )
        submit_student_elearning_response(
            self.verification.token, "S1", 1, {"q1": True, "q2": True, "q3": True}
        )
        summary = summarize_elearning_verification(self.verification)
        self.assertEqual(summary["unique_response_count"], 1)

    def test_thanks_page_no_summary(self):
        submit_student_elearning_response(
            self.verification.token, "S1", 1, {"q1": True, "q2": True, "q3": True}
        )
        thanks_url = reverse(
            "course_workspace:elearning_verification_student_thanks",
            args=[self.verification.token],
        )
        resp = self.client.get(thanks_url)
        self.assertContains(resp, "Thank you")
        self.assertNotContains(resp, "% Yes")
        self.assertNotContains(resp, "responses")

    def test_post_via_client_redirects_to_thanks(self):
        resp = self.client.post(
            self.form_url,
            {
                "student_id": "S9",
                "section_number": "1",
                "q1": "yes",
                "q2": "no",
                "q3": "yes",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            CourseElearningVerificationResponse.objects.filter(
                verification=self.verification, student_id="S9"
            ).exists()
        )


class PrivacyTests(ElearningBase):
    def setUp(self):
        self.client = Client()
        self._open_week10()
        self.verification = self._make_verification()
        self._add_responses(self.verification, 5, q1_yes=5, q2_yes=5, q3_yes=5)
        self.assertTrue(self.client.login(username="fu_coord", password="pass"))
        self.detail_url = reverse(
            "course_workspace:elearning_verification_detail", args=[self.offering.pk]
        )

    def test_staff_page_no_raw_student_ids(self):
        resp = self.client.get(self.detail_url)
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "S000")
        self.assertNotContains(resp, "S001")

    def test_staff_page_shows_aggregate(self):
        resp = self.client.get(self.detail_url)
        self.assertContains(resp, "5 responses")
        self.assertContains(resp, "Available")


class ThresholdTests(ElearningBase):
    def test_fewer_than_five_pending(self):
        self._open_week10()
        verification = self._make_verification()
        self._add_responses(verification, 3, q1_yes=3, q2_yes=3, q3_yes=3)
        self.assertEqual(self._row("cf13").display_status, "Pending")
        self.assertEqual(self._row("cf14").display_status, "Pending")
        self.assertEqual(self._row("cf15").display_status, "Pending")

    def test_five_with_high_yes_available(self):
        self._open_week10()
        verification = self._make_verification()
        self._add_responses(verification, 5, q1_yes=4, q2_yes=4, q3_yes=4)
        self.assertEqual(self._row("cf13").display_status, "Available")

    def test_five_with_low_yes_not_ok(self):
        self._open_week10()
        verification = self._make_verification()
        self._add_responses(verification, 5, q1_yes=3, q2_yes=3, q3_yes=3)
        self.assertEqual(self._row("cf13").system_status, "NOT_OK")

    def test_questions_independent(self):
        self._open_week10()
        verification = self._make_verification()
        self._add_responses(verification, 5, q1_yes=5, q2_yes=3, q3_yes=0)
        self.assertEqual(self._row("cf13").system_status, "AVAILABLE")
        self.assertEqual(self._row("cf14").system_status, "NOT_OK")
        self.assertEqual(self._row("cf15").system_status, "NOT_OK")

    def test_q2_maps_cf14(self):
        self._open_week10()
        verification = self._make_verification()
        self._add_responses(verification, 5, q1_yes=0, q2_yes=5, q3_yes=0)
        self.assertEqual(self._row("cf14").system_status, "AVAILABLE")
        self.assertEqual(self._row("cf13").system_status, "NOT_OK")

    def test_q3_maps_cf15(self):
        self._open_week10()
        verification = self._make_verification()
        self._add_responses(verification, 5, q1_yes=0, q2_yes=0, q3_yes=5)
        self.assertEqual(self._row("cf15").system_status, "AVAILABLE")

    def test_source_label_includes_percentage(self):
        self._open_week10()
        verification = self._make_verification()
        self._add_responses(verification, 5, q1_yes=4, q2_yes=4, q3_yes=4)
        self.assertIn("80% Yes", self._row("cf13").source_label)

    def test_source_label_includes_count_when_low(self):
        self._open_week10()
        verification = self._make_verification()
        self._add_responses(verification, 3, q1_yes=3, q2_yes=3, q3_yes=3)
        self.assertIn("3/5 responses", self._row("cf13").source_label)


class QaIntegrationTests(ElearningBase):
    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username="fu_coord", password="pass"))
        self.qa_url = reverse("course_workspace:semester_qa_compliance")

    def test_cf13_source_student_verification(self):
        self.assertIn("Student verification", self._row("cf13").source_label)

    def test_cf14_source_student_verification(self):
        self.assertIn("Student verification", self._row("cf14").source_label)

    def test_cf15_source_student_verification(self):
        self.assertIn("Student verification", self._row("cf15").source_label)

    def test_action_links_to_verification_when_open(self):
        self._open_week10()
        resp = self.client.get(self.qa_url)
        url = reverse(
            "course_workspace:elearning_verification_detail", args=[self.offering.pk]
        )
        self.assertContains(resp, url)
        self.assertContains(resp, "Open verification")

    def test_action_requires_week1_when_missing(self):
        resp = self.client.get(self.qa_url)
        self.assertContains(resp, "Requires Week 1 setup")

    def test_system_rows_still_display(self):
        resp = self.client.get(self.qa_url)
        self.assertContains(resp, "System evidence")


class DashboardTaskTests(ElearningBase):
    def setUp(self):
        self.client = Client()
        self.assertTrue(self.client.login(username="fu_coord", password="pass"))
        self.home_url = reverse("dashboard_home")

    def test_task_shown_when_week10_open_and_incomplete(self):
        self._open_week10()
        self._make_verification()
        resp = self.client.get(self.home_url)
        self.assertContains(resp, "Open student e-learning verification")

    def test_task_links_to_verification(self):
        self._open_week10()
        self._make_verification()
        resp = self.client.get(self.home_url)
        url = reverse(
            "course_workspace:elearning_verification_detail", args=[self.offering.pk]
        )
        self.assertContains(resp, url)

    def test_task_hidden_when_all_available(self):
        self._open_week10()
        verification = self._make_verification()
        self._add_responses(verification, 5, q1_yes=5, q2_yes=5, q3_yes=5)
        resp = self.client.get(self.home_url)
        self.assertNotContains(resp, "Open student e-learning verification")

    def test_no_task_before_week10(self):
        self._before_week10()
        self._make_verification()
        resp = self.client.get(self.home_url)
        self.assertNotContains(resp, "Open student e-learning verification")

    def test_no_task_when_schedule_missing(self):
        resp = self.client.get(self.home_url)
        self.assertNotContains(resp, "Open student e-learning verification")


class PermissionTests(ElearningBase):
    def setUp(self):
        self.verification = self._make_verification()

    def test_owner_can_view(self):
        self.assertTrue(
            user_can_view_elearning_verification(self.coord, self.verification)
        )

    def test_pc_same_branch_unit_can_view(self):
        self.assertTrue(
            user_can_view_elearning_verification(self.pc, self.verification)
        )

    def test_hou_same_branch_unit_can_view(self):
        self.assertTrue(
            user_can_view_elearning_verification(self.hou, self.verification)
        )

    def test_cross_branch_cannot_view(self):
        self.assertFalse(
            user_can_view_elearning_verification(self.cross_branch, self.verification)
        )

    def test_unrelated_staff_cannot_view(self):
        self.assertFalse(
            user_can_view_elearning_verification(self.unrelated, self.verification)
        )

    def test_public_token_url_works_without_login(self):
        client = Client()
        url = reverse(
            "course_workspace:elearning_verification_student_form",
            args=[self.verification.token],
        )
        resp = client.get(url)
        self.assertEqual(resp.status_code, 200)

    def test_invalid_token_returns_404(self):
        client = Client()
        url = reverse(
            "course_workspace:elearning_verification_student_form",
            args=["not-a-real-token"],
        )
        resp = client.get(url)
        self.assertEqual(resp.status_code, 404)


class AuditNoiseTests(ElearningBase):
    def setUp(self):
        self.client = Client()
        self._open_week10()
        self.verification = self._make_verification()

    def _audit_count(self):
        return AuditLog.objects.count()

    def test_opening_staff_page_no_audit(self):
        self.assertTrue(self.client.login(username="fu_coord", password="pass"))
        before = self._audit_count()
        self.client.get(
            reverse(
                "course_workspace:elearning_verification_detail", args=[self.offering.pk]
            )
        )
        self.assertEqual(self._audit_count(), before)

    def test_opening_student_form_no_audit(self):
        before = self._audit_count()
        Client().get(
            reverse(
                "course_workspace:elearning_verification_student_form",
                args=[self.verification.token],
            )
        )
        self.assertEqual(self._audit_count(), before)

    def test_student_submission_no_central_audit(self):
        before = self._audit_count()
        submit_student_elearning_response(
            self.verification.token, "S1", 1, {"q1": True, "q2": True, "q3": True}
        )
        self.assertEqual(self._audit_count(), before)

    def test_readiness_calc_no_audit(self):
        before = self._audit_count()
        get_elearning_readiness_for_offering(self.offering, self.coord.staff_profile)
        self.assertEqual(self._audit_count(), before)


class RegressionTests(ElearningBase):
    def test_qa_page_renders(self):
        client = Client()
        self.assertTrue(client.login(username="fu_coord", password="pass"))
        resp = client.get(reverse("course_workspace:semester_qa_compliance"))
        self.assertEqual(resp.status_code, 200)

    def test_dashboard_home_renders(self):
        client = Client()
        self.assertTrue(client.login(username="fu_coord", password="pass"))
        resp = client.get(reverse("dashboard_home"))
        self.assertEqual(resp.status_code, 200)

    def test_existing_system_rows_unchanged(self):
        # cf01 remains a system-backed row (Staff Timetable adapter).
        row = self._row("cf01")
        self.assertEqual(row.official_number, "1")
