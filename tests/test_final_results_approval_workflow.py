from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry, FinalResultsTheoryMark
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import WorkflowInstance

User = get_user_model()

# 1×1 transparent PNG as data URL for approval POSTs (canvas export would be image/png;base64,…)
_MIN_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
APPROVAL_SIGNATURE_DATA_URL = f"data:image/png;base64,{_MIN_PNG_B64}"


class FinalResultsApprovalWorkflowTests(TestCase):
    def setUp(self):
        self.lecturer = User.objects.create_user(username="frwf_lect", password="pass12345")
        self.ac_user = User.objects.create_user(username="frwf_ac", password="pass12345")
        self.pc_user = User.objects.create_user(username="frwf_pc", password="pass12345")
        self.hou_user = User.objects.create_user(username="frwf_hou", password="pass12345")
        self.other_unit_user = User.objects.create_user(username="frwf_other", password="pass12345")

        role_pc, _ = Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"})
        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})

        StaffProfile.objects.create(
            user=self.lecturer,
            name="Lecturer",
            email="lectwf@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        self.ac_profile = StaffProfile.objects.create(
            user=self.ac_user,
            name="AC Verifier",
            email="acwf@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        StaffProfile.objects.create(
            user=self.pc_user,
            name="PC",
            email="pcwf@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_pc,
        )
        StaffProfile.objects.create(
            user=self.hou_user,
            name="HoU",
            email="houwf@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_hou,
        )
        self.other_profile = StaffProfile.objects.create(
            user=self.other_unit_user,
            name="Other Unit Member",
            email="otherwf@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Other Unit",
            specialization="Other",
        )

    def _offering_ready(self) -> FinalResultsOffering:
        course = Course.objects.create(
            code="FRWF100",
            title="Final Results Workflow",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        wf = WorkflowInstance.objects.create(workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=self.lecturer)
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=self.lecturer,
        )
        FinalResultsRosterEntry.objects.create(offering=offering, student_number="99S92001", student_name="Student One", section_number="1")
        FinalResultsRosterEntry.objects.create(offering=offering, student_number="12S21109", student_name="Student Two", section_number="1")
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)

        # readiness gate: exam dates + totals + all required marks (notes optional on page)
        offering.mid_exam_date = timezone.now().date()
        offering.final_exam_date = timezone.now().date()
        offering.merged_report_total_registered = 2
        offering.merged_report_debar_count = 0
        offering.merged_report_mfe_count = 0
        offering.merged_report_cheating_cases_count = 0
        offering.merged_report_withdrawn_count = 0
        offering.merged_report_total_took_final = 2
        offering.merged_report_observations = "Obs"
        offering.merged_report_recommendations = "Recs"
        offering.save()

        # ~80% course total (Type 4 weights 15+20+15+50): keeps A-rate and fail-rate below 20% justification thresholds.
        for re in offering.roster_entries.all():
            tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
            tm.test1_mark = Decimal("12")
            tm.mid_mark = Decimal("16")
            tm.test2_mark = Decimal("12")
            tm.final_exam_mark = Decimal("40")
            tm.save()
        return offering

    def _assessment_committee_same_unit(self, *, offering: FinalResultsOffering):
        committee = Committee.objects.create(
            name="Assessment Committee",
            scope_level="UNIT",
            branch=UtasBranch.MUSCAT,
            unit=offering.course.unit,
            active=True,
            created_by=self.lecturer,
        )
        CommitteeMembership.objects.create(committee=committee, staff_profile=self.ac_profile, role="MEMBER")
        return committee

    def _assessment_committee_other_unit(self):
        committee = Committee.objects.create(
            name="Assessment Committee",
            scope_level="UNIT",
            branch=UtasBranch.MUSCAT,
            unit="Other Unit",
            active=True,
            created_by=self.other_unit_user,
        )
        CommitteeMembership.objects.create(committee=committee, staff_profile=self.other_profile, role="MEMBER")
        return committee

    def _submit_for_approval(self, offering, *, pc_user=None):
        pc_user = pc_user or self.pc_user
        return self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            data={
                "signature_data": APPROVAL_SIGNATURE_DATA_URL,
                "pc_reviewer_user_id": str(pc_user.id),
            },
        )

    def test_submit_form_has_no_ac_verifier_dropdown(self):
        offering = self._offering_ready()
        self._assessment_committee_same_unit(offering=offering)
        self.client.login(username="frwf_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Assessment Committee verifier (same unit)")
        self.assertNotContains(r, 'name="ac_verifier_id"')
        self.assertContains(r, "Sign and submit to Program Coordinator")

    def test_submit_succeeds_without_ac_committee(self):
        offering = self._offering_ready()
        self.client.login(username="frwf_lect", password="pass12345")
        r = self._submit_for_approval(offering)
        self.assertEqual(r.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)
        self.assertIsNone(offering.ac_verifier_id)
        self.assertEqual(offering.pc_assigned_to_id, self.pc_user.id)

    def test_coordinator_submit_writes_submitted_to_pc_audit(self):
        from apps.workflows.models import AuditLog

        offering = self._offering_ready()
        self.client.login(username="frwf_lect", password="pass12345")
        self._submit_for_approval(offering)
        rows = AuditLog.objects.filter(
            entity_type="FinalResultsOffering",
            entity_id=str(offering.pk),
            action="FINAL_RESULTS_APPROVAL_SUBMITTED_TO_PC",
        )
        self.assertEqual(rows.count(), 1)
        row = rows.get()
        self.assertEqual(row.actor_id, self.lecturer.id)
        self.assertEqual(row.after.get("selected_user_id"), self.pc_user.id)
        self.assertEqual(row.after.get("selected_role"), "PROGRAM_COORDINATOR")

    def test_full_approval_flow_and_locking(self):
        offering = self._offering_ready()

        # Coordinator submits directly to Program Coordinator
        self.client.login(username="frwf_lect", password="pass12345")
        r = self._submit_for_approval(offering)
        self.assertEqual(r.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)
        self.assertIsNone(offering.ac_verifier_id)
        self.assertEqual(offering.pc_assigned_to_id, self.pc_user.id)
        self.assertIsNotNone(offering.lecturer_signed_at)
        self.assertEqual(offering.lecturer_signed_by_id, self.lecturer.id)
        self.assertIsNotNone(offering.submitted_to_pc_at)

        # Locked: lecturer cannot edit marks now
        self.assertEqual(self.client.get(reverse("final_results_theory_entry", kwargs={"pk": offering.pk})).status_code, 403)

        # PC return requires remarks
        self.client.login(username="frwf_pc", password="pass12345")
        r_no = self.client.post(reverse("final_results_approval_pc_return", kwargs={"pk": offering.pk}), data={"return_remarks": ""}, follow=True)
        self.assertContains(r_no, "Return remarks are required.")

        r_ret = self.client.post(
            reverse("final_results_approval_pc_return", kwargs={"pk": offering.pk}),
            data={"return_remarks": "Fix totals"},
        )
        self.assertEqual(r_ret.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION)
        self.assertEqual(offering.return_remarks, "Fix totals")

        # Back to editable for lecturer
        self.client.login(username="frwf_lect", password="pass12345")
        self.assertEqual(self.client.get(reverse("final_results_theory_entry", kwargs={"pk": offering.pk})).status_code, 200)

        # Resubmit
        self._submit_for_approval(offering)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)

        # PC sign sends to HoU
        self.client.login(username="frwf_pc", password="pass12345")
        self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU)
        self.assertIsNotNone(offering.pc_signed_at)

        # HoU approve
        self.client.login(username="frwf_hou", password="pass12345")
        self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_APPROVED)
        self.assertIsNotNone(offering.approved_at)

        # Approved locked
        self.client.login(username="frwf_lect", password="pass12345")
        self.assertEqual(self.client.get(reverse("final_results_theory_entry", kwargs={"pk": offering.pk})).status_code, 403)

        # Preview shows approval signature stages (no AC stage for new direct-to-PC flow)
        self.client.login(username="frwf_pc", password="pass12345")
        r2 = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(r2, "Signature stages")
        self.assertContains(r2, "Course Coordinator")
        self.assertNotContains(r2, "Assessment Committee Verifier")
        self.assertContains(r2, "Program Coordinator")
        self.assertContains(r2, "Head of Unit")
        self.assertNotContains(r2, "Observations &amp; Recommendations: Incomplete")
        r_docx = self.client.get(reverse("final_results_export_merged_report_docx", kwargs={"pk": offering.pk}))
        self.assertEqual(r_docx.status_code, 200)

    def test_submit_succeeds_without_observations_or_recommendations(self):
        offering = self._offering_ready()
        offering.merged_report_observations = ""
        offering.merged_report_recommendations = ""
        offering.save(update_fields=["merged_report_observations", "merged_report_recommendations"])
        self.client.login(username="frwf_lect", password="pass12345")
        response = self._submit_for_approval(offering)
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)

    def test_ac_verifier_does_not_see_direct_pc_submission_on_dashboard(self):
        offering = self._offering_ready()
        self.client.login(username="frwf_lect", password="pass12345")
        self._submit_for_approval(offering)
        listing = self.client.get(reverse("final_results_list"))
        self.assertContains(listing, "Submitted to Program Coordinator")
        self.client.login(username="frwf_ac", password="pass12345")
        dash = self.client.get(reverse("dashboard_home"))
        self.assertEqual(dash.status_code, 200)
        self.assertNotContains(dash, "Verify Course Grade Analysis (AC verifier)")

    def test_dashboard_lists_pc_task_after_coordinator_submit(self):
        offering = self._offering_ready()
        self.client.login(username="frwf_lect", password="pass12345")
        self._submit_for_approval(offering)
        self.client.login(username="frwf_pc", password="pass12345")
        dash = self.client.get(reverse("dashboard_home"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, "Sign Course Grade Analysis (Program Coordinator)")
        self.assertContains(dash, reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))

    def test_legacy_ac_verifier_path_remains_actionable(self):
        offering = self._offering_ready()
        self._assessment_committee_same_unit(offering=offering)
        now = timezone.now()
        offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        offering.ac_verifier = self.ac_profile
        offering.lecturer_signed_by = self.lecturer
        offering.lecturer_signed_at = now
        offering.submitted_to_ac_at = now
        offering.save()

        self.client.login(username="frwf_ac", password="pass12345")
        dash = self.client.get(reverse("dashboard_home"))
        self.assertContains(dash, "Verify Course Grade Analysis (AC verifier)")

        r_ret = self.client.post(
            reverse("final_results_approval_ac_return", kwargs={"pk": offering.pk}),
            data={"return_remarks": "Legacy return"},
        )
        self.assertEqual(r_ret.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION)

        offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        offering.ac_verifier = self.ac_profile
        offering.submitted_to_ac_at = now
        offering.save(update_fields=["approval_status", "ac_verifier", "submitted_to_ac_at"])

        self.client.post(
            reverse("final_results_approval_ac_sign_and_send_to_pc", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)
        self.assertIsNotNone(offering.ac_verified_at)
        self.assertIsNone(offering.pc_assigned_to_id)

    def test_dashboard_lists_ac_verifier_task_for_legacy_submission(self):
        offering = self._offering_ready()
        self._assessment_committee_same_unit(offering=offering)
        now = timezone.now()
        offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        offering.ac_verifier = self.ac_profile
        offering.submitted_to_ac_at = now
        offering.save(update_fields=["approval_status", "ac_verifier", "submitted_to_ac_at"])
        self.client.login(username="frwf_ac", password="pass12345")
        dash = self.client.get(reverse("dashboard_home"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, "Verify Course Grade Analysis (AC verifier)")
        self.assertContains(dash, reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))

    def test_dashboard_lists_pc_and_hou_tasks_in_sequence(self):
        offering = self._offering_ready()
        self.client.login(username="frwf_lect", password="pass12345")
        self._submit_for_approval(offering)
        self.client.login(username="frwf_pc", password="pass12345")
        pc_dash = self.client.get(reverse("dashboard_home"))
        self.assertContains(pc_dash, "Sign Course Grade Analysis (Program Coordinator)")
        self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.client.login(username="frwf_hou", password="pass12345")
        hou_dash = self.client.get(reverse("dashboard_home"))
        self.assertContains(hou_dash, "Approve Course Grade Analysis (Head of Unit)")

    def test_non_selected_verifier_does_not_see_legacy_ac_dashboard_item(self):
        offering = self._offering_ready()
        self._assessment_committee_same_unit(offering=offering)
        now = timezone.now()
        offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        offering.ac_verifier = self.ac_profile
        offering.submitted_to_ac_at = now
        offering.save(update_fields=["approval_status", "ac_verifier", "submitted_to_ac_at"])
        self.client.login(username="frwf_other", password="pass12345")
        dash = self.client.get(reverse("dashboard_home"))
        self.assertEqual(dash.status_code, 200)
        self.assertNotContains(dash, "Verify Course Grade Analysis (AC verifier)")

    def test_hou_approve_writes_single_central_audit_log_scoped_to_course(self):
        """HoU approval records one FinalResultsOffering AuditLog; scoped users see it; outsiders do not."""
        from apps.dashboard.audit_scope import get_audit_logs_for_user
        from apps.workflows.models import AuditLog

        offering = self._offering_ready()
        self.client.login(username="frwf_lect", password="pass12345")
        self._submit_for_approval(offering)
        self.client.login(username="frwf_pc", password="pass12345")
        self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.client.login(username="frwf_hou", password="pass12345")
        self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_APPROVED)

        hou_rows = AuditLog.objects.filter(
            entity_type="FinalResultsOffering",
            entity_id=str(offering.pk),
            action="FINAL_RESULTS_APPROVAL_HOU_APPROVED",
        )
        self.assertEqual(hou_rows.count(), 1)
        self.assertEqual(hou_rows.get().actor_id, self.hou_user.id)

        pc_logs = get_audit_logs_for_user(self.pc_user, limit=100)
        self.assertTrue(
            any(
                log.action == "FINAL_RESULTS_APPROVAL_HOU_APPROVED"
                and log.entity_type == "FinalResultsOffering"
                and log.entity_id == str(offering.pk)
                for log in pc_logs
            )
        )
        other_logs = get_audit_logs_for_user(self.other_unit_user, limit=100)
        self.assertFalse(
            any(
                log.action == "FINAL_RESULTS_APPROVAL_HOU_APPROVED"
                and log.entity_id == str(offering.pk)
                for log in other_logs
            )
        )


@override_settings(MEDIA_ROOT="/tmp/utas_test_fr_hou_saved_sig")
class CGAHoUSavedSignatureTests(TestCase):
    """SIG-H2-1B: HoU saved approval signature on CGA HoU approve."""

    DISTINCT_SAVED_PNG = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x02"
        b"\x08\x06\x00\x00\x00\x72\xb6\r\xf0\x00\x00\x00\x0cIDATx\x9cc``\x00"
        b"\x00\x00\x04\x00\x01\x5c\xcd\xff\x69\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    def setUp(self):
        self.lecturer = User.objects.create_user(username="frwf_lect", password="pass12345")
        self.ac_user = User.objects.create_user(username="frwf_ac", password="pass12345")
        self.pc_user = User.objects.create_user(username="frwf_pc", password="pass12345")
        self.hou_user = User.objects.create_user(username="frwf_hou", password="pass12345")
        role_pc, _ = Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"})
        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        StaffProfile.objects.create(
            user=self.lecturer,
            name="Lecturer",
            email="lectwf_hou_sig@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        self.ac_profile = StaffProfile.objects.create(
            user=self.ac_user,
            name="AC Verifier",
            email="acwf_hou_sig@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        StaffProfile.objects.create(
            user=self.pc_user,
            name="PC",
            email="pcwf_hou_sig@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_pc,
        )
        StaffProfile.objects.create(
            user=self.hou_user,
            name="HoU",
            email="houwf_hou_sig@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_hou,
        )

    def _offering_ready(self) -> FinalResultsOffering:
        course = Course.objects.create(
            code=f"FRHOU{FinalResultsOffering.objects.count()}",
            title="HoU Saved Sig Course",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.lecturer,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=self.lecturer,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering, student_number="99S92001", student_name="Student One", section_number="1"
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering, student_number="12S21109", student_name="Student Two", section_number="1"
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        offering.mid_exam_date = timezone.now().date()
        offering.final_exam_date = timezone.now().date()
        offering.merged_report_total_registered = 2
        offering.merged_report_debar_count = 0
        offering.merged_report_mfe_count = 0
        offering.merged_report_cheating_cases_count = 0
        offering.merged_report_withdrawn_count = 0
        offering.merged_report_total_took_final = 2
        offering.merged_report_observations = "Obs"
        offering.merged_report_recommendations = "Recs"
        offering.save()
        for re in offering.roster_entries.all():
            tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
            tm.test1_mark = Decimal("12")
            tm.mid_mark = Decimal("16")
            tm.test2_mark = Decimal("12")
            tm.final_exam_mark = Decimal("40")
            tm.save()
        return offering

    def _submit_for_approval(self, offering, *, pc_user=None):
        pc_user = pc_user or self.pc_user
        return self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            data={
                "signature_data": APPROVAL_SIGNATURE_DATA_URL,
                "pc_reviewer_user_id": str(pc_user.id),
            },
        )

    def _assessment_committee_same_unit(self, *, offering: FinalResultsOffering):
        committee = Committee.objects.create(
            name="Assessment Committee",
            scope_level="UNIT",
            branch=UtasBranch.MUSCAT,
            unit=offering.course.unit,
            active=True,
            created_by=self.lecturer,
        )
        CommitteeMembership.objects.create(committee=committee, staff_profile=self.ac_profile, role="MEMBER")
        return committee

    def _advance_to_hou_review(self, offering: FinalResultsOffering) -> None:
        self.client.login(username="frwf_lect", password="pass12345")
        self._submit_for_approval(offering)
        self.client.login(username="frwf_pc", password="pass12345")
        self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU)

    def _save_hou_distinct_signature(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from apps.accounts.models import UserSavedSignature
        from apps.accounts.saved_signature import create_or_replace_saved_signature

        create_or_replace_saved_signature(
            self.hou_user,
            uploaded_file=SimpleUploadedFile(
                "hou_saved.png", self.DISTINCT_SAVED_PNG, content_type="image/png"
            ),
            source_type=UserSavedSignature.SOURCE_UPLOADED,
        )

    def test_hou_with_saved_signature_approves_without_canvas(self):
        offering = self._offering_ready()
        self._advance_to_hou_review(offering)
        self._save_hou_distinct_signature()
        self.client.login(username="frwf_hou", password="pass12345")
        resp = self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}),
        )
        self.assertEqual(resp.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_APPROVED)
        offering.hou_signature_image.open("rb")
        try:
            self.assertEqual(offering.hou_signature_image.read(), self.DISTINCT_SAVED_PNG)
        finally:
            offering.hou_signature_image.close()

    def test_hou_saved_signature_used_audit_written(self):
        from apps.workflows.models import AuditLog

        offering = self._offering_ready()
        self._advance_to_hou_review(offering)
        self._save_hou_distinct_signature()
        self.client.login(username="frwf_hou", password="pass12345")
        self.client.post(reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}))
        used = AuditLog.objects.filter(action="USER_SIGNATURE_USED_FOR_APPROVAL").first()
        self.assertIsNotNone(used)
        self.assertEqual(used.after.get("module"), "final_results")
        self.assertEqual(used.after.get("approval_role"), "HOU")
        self.assertEqual(used.after.get("entity_id"), str(offering.pk))

    def test_hou_without_saved_signature_shows_canvas_controls(self):
        offering = self._offering_ready()
        self._advance_to_hou_review(offering)
        self.client.login(username="frwf_hou", password="pass12345")
        resp = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(resp, "Draw or upload your signature to complete final approval")
        self.assertContains(resp, "Manage saved signature")
        self.assertContains(resp, "fr-sig-dlg-hou-")

    def test_hou_without_saved_signature_shows_saved_signature_confirmation(self):
        offering = self._offering_ready()
        self._advance_to_hou_review(offering)
        self._save_hou_distinct_signature()
        self.client.login(username="frwf_hou", password="pass12345")
        resp = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(resp, "Your saved approval signature will be used for this approval.")
        self.assertNotContains(resp, "fr-sig-dlg-hou-")

    def test_first_hou_canvas_approval_bootstraps_saved_signature(self):
        from apps.accounts.models import UserSavedSignature
        from apps.workflows.models import AuditLog

        offering = self._offering_ready()
        self._advance_to_hou_review(offering)
        self.client.login(username="frwf_hou", password="pass12345")
        resp = self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
            follow=True,
        )
        self.assertContains(resp, "saved for future HoU approvals")
        self.assertTrue(
            UserSavedSignature.objects.filter(user=self.hou_user, is_active=True).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action="USER_SIGNATURE_CREATED").exists()
        )

    def test_existing_saved_signature_not_overwritten_by_approval_post(self):
        from apps.accounts.saved_signature import get_active_saved_signature

        offering = self._offering_ready()
        self._advance_to_hou_review(offering)
        self._save_hou_distinct_signature()
        before_id = get_active_saved_signature(self.hou_user).pk
        self.client.login(username="frwf_hou", password="pass12345")
        self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        after = get_active_saved_signature(self.hou_user)
        self.assertEqual(after.pk, before_id)
        offering.refresh_from_db()
        offering.hou_signature_image.open("rb")
        try:
            self.assertEqual(offering.hou_signature_image.read(), self.DISTINCT_SAVED_PNG)
        finally:
            offering.hou_signature_image.close()

    def test_offering_signature_immutable_after_saved_signature_replaced(self):
        offering = self._offering_ready()
        self._advance_to_hou_review(offering)
        self._save_hou_distinct_signature()
        self.client.login(username="frwf_hou", password="pass12345")
        self.client.post(reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}))
        offering.refresh_from_db()
        offering.hou_signature_image.open("rb")
        try:
            approved_bytes = offering.hou_signature_image.read()
        finally:
            offering.hou_signature_image.close()

        from apps.accounts.models import UserSavedSignature
        from apps.accounts.saved_signature import create_or_replace_saved_signature
        from django.core.files.uploadedfile import SimpleUploadedFile

        other_png = self.DISTINCT_SAVED_PNG + b"replaced"
        create_or_replace_saved_signature(
            self.hou_user,
            uploaded_file=SimpleUploadedFile("new.png", other_png, content_type="image/png"),
            source_type=UserSavedSignature.SOURCE_UPLOADED,
        )
        offering.refresh_from_db()
        offering.hou_signature_image.open("rb")
        try:
            self.assertEqual(offering.hou_signature_image.read(), approved_bytes)
        finally:
            offering.hou_signature_image.close()

    def test_pc_approval_still_requires_signature_flow(self):
        offering = self._offering_ready()
        self.client.login(username="frwf_lect", password="pass12345")
        self._submit_for_approval(offering)
        self.client.login(username="frwf_pc", password="pass12345")
        resp = self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
        )
        self.assertEqual(resp.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)
        self.assertFalse(offering.pc_signature_image)

    def test_coordinator_submit_still_requires_signature(self):
        offering = self._offering_ready()
        self.client.login(username="frwf_lect", password="pass12345")
        resp = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
        )
        self.assertEqual(resp.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_legacy_ac_verifier_still_requires_signature(self):
        offering = self._offering_ready()
        self._assessment_committee_same_unit(offering=offering)
        now = timezone.now()
        offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        offering.ac_verifier = self.ac_profile
        offering.lecturer_signed_by = self.lecturer
        offering.lecturer_signed_at = now
        offering.submitted_to_ac_at = now
        offering.save()
        self.client.login(username="frwf_ac", password="pass12345")
        resp = self.client.post(
            reverse("final_results_approval_ac_sign_and_send_to_pc", kwargs={"pk": offering.pk}),
        )
        self.assertEqual(resp.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER)
        self.assertFalse(offering.ac_verifier_signature_image)


class FinalResultsPcBranchDelegationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.pc_role = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )[0]
        cls.deputy_role = Role.objects.get_or_create(
            key="DEPUTY_PC", defaults={"name": "Deputy Program Coordinator"}
        )[0]
        cls.lecturer_role = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )[0]

        cls.coordinator = User.objects.create_user(
            username="frpc_coord", email="frpc.coord@example.com", password="pass-frpc"
        )
        cls.muscat_pc = User.objects.create_user(
            username="frpc_muscat_pc", email="frpc.muscat.pc@example.com", password="pass-frpc"
        )
        cls.other_muscat_pc = User.objects.create_user(
            username="frpc_other_pc", email="frpc.other.pc@example.com", password="pass-frpc"
        )
        cls.sohar_pc = User.objects.create_user(
            username="frpc_sohar_pc", email="frpc.sohar.pc@example.com", password="pass-frpc"
        )
        cls.muscat_deputy = User.objects.create_user(
            username="frpc_muscat_deputy", email="frpc.muscat.deputy@example.com", password="pass-frpc"
        )
        cls.sohar_deputy = User.objects.create_user(
            username="frpc_sohar_deputy", email="frpc.sohar.deputy@example.com", password="pass-frpc"
        )
        cls.unassigned_deputy = User.objects.create_user(
            username="frpc_unassigned_deputy",
            email="frpc.unassigned.deputy@example.com",
            password="pass-frpc",
        )

        spec = "Computer Engineering"
        unit = "EECE"
        for user, role, branch in (
            (cls.coordinator, cls.lecturer_role, UtasBranch.MUSCAT),
            (cls.muscat_pc, cls.pc_role, UtasBranch.MUSCAT),
            (cls.other_muscat_pc, cls.pc_role, UtasBranch.MUSCAT),
            (cls.sohar_pc, cls.pc_role, UtasBranch.SOHAR),
            (cls.muscat_deputy, cls.deputy_role, UtasBranch.MUSCAT),
            (cls.sohar_deputy, cls.deputy_role, UtasBranch.SOHAR),
            (cls.unassigned_deputy, cls.deputy_role, UtasBranch.MUSCAT),
        ):
            StaffProfile.objects.create(
                user=user,
                name=user.username,
                email=user.email,
                role=role,
                branch=branch,
                unit=unit,
                specialization=spec,
            )

        cls.course = Course.objects.create(
            code="FRPC101",
            title="FR PC Scope",
            unit=unit,
            specialization=spec,
            branch=UtasBranch.MUSCAT,
            active=True,
            course_type=4,
        )

    def _login(self, user):
        self.client.login(username=user.username, password="pass-frpc")

    def _ready_offering(self, *, created_by=None):
        created_by = created_by or self.coordinator
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=created_by,
        )
        offering = FinalResultsOffering.objects.create(
            course=self.course,
            semester="S1",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            workflow=wf,
            created_by=created_by,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="FRPC001",
            student_name="Student",
            section_number="1",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        offering.mid_exam_date = timezone.now().date()
        offering.final_exam_date = timezone.now().date()
        offering.merged_report_total_registered = 1
        offering.merged_report_debar_count = 0
        offering.merged_report_mfe_count = 0
        offering.merged_report_cheating_cases_count = 0
        offering.merged_report_withdrawn_count = 0
        offering.merged_report_total_took_final = 1
        offering.merged_report_observations = "Obs"
        offering.merged_report_recommendations = "Recs"
        offering.save()
        tm = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        tm.test1_mark = Decimal("12")
        tm.mid_mark = Decimal("16")
        tm.test2_mark = Decimal("12")
        tm.final_exam_mark = Decimal("40")
        tm.save()
        return offering

    def _submit(self, offering, *, pc_user=None):
        pc_user = pc_user or self.muscat_pc
        return self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            data={
                "signature_data": APPROVAL_SIGNATURE_DATA_URL,
                "pc_reviewer_user_id": str(pc_user.id),
            },
        )

    def _submitted_with_pc(self, *, assigned_pc=None):
        assigned_pc = assigned_pc or self.muscat_pc
        offering = self._ready_offering()
        offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC
        offering.submitted_to_pc_at = timezone.now()
        offering.pc_assigned_to = assigned_pc
        offering.save(
            update_fields=["approval_status", "submitted_to_pc_at", "pc_assigned_to", "updated_at"]
        )
        return offering

    def test_coordinator_pc_dropdown_excludes_cross_branch_pc(self):
        import re

        offering = self._ready_offering()
        self._login(self.coordinator)
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        match = re.search(
            r'<select[^>]*id="id_pc_reviewer_user_' + str(offering.pk) + r'"[^>]*>(.*?)</select>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        options = match.group(1)
        self.assertIn(self.muscat_pc.username, options)
        self.assertNotIn(self.sohar_pc.username, options)

    def test_submit_rejects_cross_branch_pc_post(self):
        offering = self._ready_offering()
        self._login(self.coordinator)
        response = self._submit(offering, pc_user=self.sohar_pc)
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_submit_rejects_non_pc_user_post(self):
        offering = self._ready_offering()
        self._login(self.coordinator)
        response = self._submit(offering, pc_user=self.unassigned_deputy)
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_submit_accepts_scoped_pc_and_sets_pc_assigned_to(self):
        offering = self._ready_offering()
        self._login(self.coordinator)
        response = self._submit(offering, pc_user=self.muscat_pc)
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)
        self.assertEqual(offering.pc_assigned_to_id, self.muscat_pc.id)

    def test_submit_audit_includes_selected_user_payload(self):
        from apps.workflows.models import AuditLog

        offering = self._ready_offering()
        self._login(self.coordinator)
        self._submit(offering, pc_user=self.muscat_pc)
        log = AuditLog.objects.filter(
            entity_type="FinalResultsOffering",
            entity_id=str(offering.pk),
            action="FINAL_RESULTS_APPROVAL_SUBMITTED_TO_PC",
        ).get()
        self.assertEqual(log.after.get("selected_user_id"), self.muscat_pc.id)
        self.assertEqual(log.after.get("selected_role"), "PROGRAM_COORDINATOR")

    def test_pc_dashboard_shows_assigned_offering(self):
        offering = self._submitted_with_pc()
        self._login(self.muscat_pc)
        dash = self.client.get(reverse("dashboard_home"))
        self.assertContains(dash, reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))

    def test_unassigned_deputy_pc_not_on_dashboard(self):
        offering = self._submitted_with_pc()
        self._login(self.unassigned_deputy)
        dash = self.client.get(reverse("dashboard_home"))
        self.assertNotContains(dash, reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))

    def test_unassigned_deputy_pc_cannot_pc_sign(self):
        offering = self._submitted_with_pc()
        self._login(self.unassigned_deputy)
        response = self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.assertEqual(response.status_code, 403)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)

    def test_assigned_pc_sees_delegation_control(self):
        offering = self._submitted_with_pc()
        self._login(self.muscat_pc)
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(response, "Delegate this Program Coordinator review")
        self.assertContains(response, "Assign Deputy PC")

    def test_assigned_pc_can_delegate_same_branch_deputy(self):
        offering = self._submitted_with_pc()
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("final_results_assign_deputy_pc", kwargs={"pk": offering.pk}),
            {"deputy_pc_user": self.muscat_deputy.id},
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.pc_assigned_to_id, self.muscat_deputy.id)

    def test_assigned_pc_cannot_delegate_cross_branch_deputy(self):
        offering = self._submitted_with_pc()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("final_results_assign_deputy_pc", kwargs={"pk": offering.pk}),
            {"deputy_pc_user": self.sohar_deputy.id},
        )
        offering.refresh_from_db()
        self.assertEqual(offering.pc_assigned_to_id, self.muscat_pc.id)

    def test_assigned_pc_cannot_delegate_lecturer(self):
        offering = self._submitted_with_pc()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("final_results_assign_deputy_pc", kwargs={"pk": offering.pk}),
            {"deputy_pc_user": self.coordinator.id},
        )
        offering.refresh_from_db()
        self.assertEqual(offering.pc_assigned_to_id, self.muscat_pc.id)

    def test_delegation_writes_audit_log(self):
        from apps.workflows.models import AuditLog

        offering = self._submitted_with_pc()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("final_results_assign_deputy_pc", kwargs={"pk": offering.pk}),
            {"deputy_pc_user": self.muscat_deputy.id},
        )
        log = AuditLog.objects.filter(
            entity_type="FinalResultsOffering",
            entity_id=str(offering.pk),
            action="FINAL_RESULTS_PC_APPROVER_REASSIGNED",
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.after.get("selected_user_id"), self.muscat_deputy.id)
        self.assertEqual(log.after.get("selected_role"), "DEPUTY_PC")

    def test_delegated_deputy_pc_can_sign_and_send_to_hou(self):
        offering = self._submitted_with_pc()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("final_results_assign_deputy_pc", kwargs={"pk": offering.pk}),
            {"deputy_pc_user": self.muscat_deputy.id},
        )
        self.client.logout()
        self._login(self.muscat_deputy)
        response = self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU)
        self.assertEqual(offering.pc_signed_by_id, self.muscat_deputy.id)

    def test_delegated_deputy_pc_can_return(self):
        offering = self._submitted_with_pc()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("final_results_assign_deputy_pc", kwargs={"pk": offering.pk}),
            {"deputy_pc_user": self.muscat_deputy.id},
        )
        self.client.logout()
        self._login(self.muscat_deputy)
        response = self.client.post(
            reverse("final_results_approval_pc_return", kwargs={"pk": offering.pk}),
            data={"return_remarks": "Please revise totals."},
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION)

    def test_other_pc_cannot_act_after_deputy_assignment(self):
        offering = self._submitted_with_pc()
        self._login(self.muscat_pc)
        self.client.post(
            reverse("final_results_assign_deputy_pc", kwargs={"pk": offering.pk}),
            {"deputy_pc_user": self.muscat_deputy.id},
        )
        self.client.logout()
        self._login(self.other_muscat_pc)
        response = self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.assertEqual(response.status_code, 403)

    def test_legacy_null_pc_assigned_to_allows_scoped_pc(self):
        offering = self._ready_offering()
        offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC
        offering.submitted_to_pc_at = timezone.now()
        offering.pc_assigned_to = None
        offering.save(
            update_fields=["approval_status", "submitted_to_pc_at", "pc_assigned_to", "updated_at"]
        )
        self._login(self.muscat_pc)
        response = self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU)


class FinalResultsPcInitiatorDeputyRoutingTests(FinalResultsPcBranchDelegationTests):
    """PC-INIT-H1A: Deputy PC routing when scoped PC is CGA coordinator submitter."""

    def _pc_reviewer_options(self, offering, user):
        import re

        self._login(user)
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        match = re.search(
            r'<select[^>]*id="id_pc_reviewer_user_' + str(offering.pk) + r'"[^>]*>(.*?)</select>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        return match.group(1)

    def test_normal_coordinator_still_sees_scoped_pc_candidates(self):
        offering = self._ready_offering()
        options = self._pc_reviewer_options(offering, self.coordinator)
        self.assertIn(self.muscat_pc.username, options)
        self.assertNotIn(self.sohar_pc.username, options)

    def test_pc_coordinator_submitter_does_not_see_self(self):
        offering = self._ready_offering(created_by=self.muscat_pc)
        options = self._pc_reviewer_options(offering, self.muscat_pc)
        self.assertNotIn(self.muscat_pc.username, options)
        self.assertIn(self.muscat_deputy.username, options)

    def test_pc_coordinator_submitter_does_not_see_other_program_coordinators(self):
        offering = self._ready_offering(created_by=self.muscat_pc)
        options = self._pc_reviewer_options(offering, self.muscat_pc)
        self.assertNotIn(self.other_muscat_pc.username, options)

    def test_pc_coordinator_submitter_shows_deputy_helper_text(self):
        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(response, "Because you are the Program Coordinator for this course grade analysis")

    def test_pc_coordinator_can_submit_with_scoped_deputy(self):
        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        response = self._submit(offering, pc_user=self.muscat_deputy)
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)
        self.assertEqual(offering.pc_assigned_to_id, self.muscat_deputy.id)

    def test_deputy_dashboard_shows_offering_after_pc_submitter_submit(self):
        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        self._submit(offering, pc_user=self.muscat_deputy)
        self._login(self.muscat_deputy)
        dash = self.client.get(reverse("dashboard_home"))
        self.assertContains(dash, reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))

    def test_assigned_deputy_can_complete_pc_sign_stage(self):
        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        self._submit(offering, pc_user=self.muscat_deputy)
        self._login(self.muscat_deputy)
        response = self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU)
        self.assertEqual(offering.pc_signed_by_id, self.muscat_deputy.id)

    def test_pc_coordinator_cannot_post_self(self):
        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        self._submit(offering, pc_user=self.muscat_pc)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_pc_coordinator_cannot_post_other_program_coordinator(self):
        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        self._submit(offering, pc_user=self.other_muscat_pc)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_pc_coordinator_cannot_post_cross_branch_deputy(self):
        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        self._submit(offering, pc_user=self.sohar_deputy)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_pc_coordinator_cannot_post_wrong_unit_deputy(self):
        wrong_unit_deputy = User.objects.create_user(
            username="frpc_wrong_unit_deputy",
            email="frpc.wrong.unit.deputy@example.com",
            password="pass-frpc",
        )
        StaffProfile.objects.create(
            user=wrong_unit_deputy,
            name=wrong_unit_deputy.username,
            email=wrong_unit_deputy.email,
            role=self.deputy_role,
            branch=UtasBranch.MUSCAT,
            unit="Other Unit",
            specialization="Computer Engineering",
        )
        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        self._submit(offering, pc_user=wrong_unit_deputy)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_pc_coordinator_cannot_post_wrong_specialization_deputy(self):
        wrong_spec_deputy = User.objects.create_user(
            username="frpc_wrong_spec_deputy",
            email="frpc.wrong.spec.deputy@example.com",
            password="pass-frpc",
        )
        StaffProfile.objects.create(
            user=wrong_spec_deputy,
            name=wrong_spec_deputy.username,
            email=wrong_spec_deputy.email,
            role=self.deputy_role,
            branch=UtasBranch.MUSCAT,
            unit="EECE",
            specialization="Software Engineering",
        )
        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        self._submit(offering, pc_user=wrong_spec_deputy)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_pc_coordinator_without_deputy_blocks_submit_with_setup_message(self):
        solo_pc = User.objects.create_user(
            username="frpc_solo_pc",
            email="frpc.solo.pc@example.com",
            password="pass-frpc",
        )
        StaffProfile.objects.create(
            user=solo_pc,
            name=solo_pc.username,
            email=solo_pc.email,
            role=self.pc_role,
            branch=UtasBranch.MUSCAT,
            unit="EECE",
            specialization="Mechanical Engineering",
        )
        solo_course = Course.objects.create(
            code="FRPCSOLO",
            title="Solo PC CGA",
            unit="EECE",
            specialization="Mechanical Engineering",
            branch=UtasBranch.MUSCAT,
            active=True,
            course_type=4,
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=solo_pc,
        )
        offering = FinalResultsOffering.objects.create(
            course=solo_course,
            semester="S1",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            workflow=wf,
            created_by=solo_pc,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="FRPCSOLO001",
            student_name="Student",
            section_number="1",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        offering.mid_exam_date = timezone.now().date()
        offering.final_exam_date = timezone.now().date()
        offering.merged_report_total_registered = 1
        offering.merged_report_debar_count = 0
        offering.merged_report_mfe_count = 0
        offering.merged_report_cheating_cases_count = 0
        offering.merged_report_withdrawn_count = 0
        offering.merged_report_total_took_final = 1
        offering.merged_report_observations = "Obs"
        offering.merged_report_recommendations = "Recs"
        offering.save()
        tm = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        tm.test1_mark = Decimal("12")
        tm.mid_mark = Decimal("16")
        tm.test2_mark = Decimal("12")
        tm.final_exam_mark = Decimal("40")
        tm.save()

        self._login(solo_pc)
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(response, "No Deputy Program Coordinator is available for this specialization")
        self._submit(offering, pc_user=self.muscat_deputy)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_pc_coordinator_submit_audit_records_deputy_role(self):
        from apps.workflows.models import AuditLog

        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        self._submit(offering, pc_user=self.muscat_deputy)
        log = AuditLog.objects.filter(
            entity_type="FinalResultsOffering",
            entity_id=str(offering.pk),
            action="FINAL_RESULTS_APPROVAL_SUBMITTED_TO_PC",
        ).get()
        self.assertEqual(log.after.get("selected_user_id"), self.muscat_deputy.id)
        self.assertEqual(log.after.get("selected_role"), "DEPUTY_PC")
        self.assertEqual(log.after.get("pc_assigned_to_id"), self.muscat_deputy.id)

    def test_pc_submitter_assigned_deputy_hides_delegation_ui(self):
        offering = self._ready_offering(created_by=self.muscat_pc)
        self._login(self.muscat_pc)
        self._submit(offering, pc_user=self.muscat_deputy)
        self._login(self.muscat_deputy)
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertNotContains(response, "Assign Deputy PC")


class FinalResultsFinalApproverIntegrationTests(TestCase):
    """SELF-H1B: HoU-as-coordinator alternate final approver integration."""

    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        cls.role_hod, _ = Role.objects.get_or_create(
            key="HOD", defaults={"name": "Head of Department"}
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.lecturer = User.objects.create_user(username="fa_cga_lect", password="pass12345")
        cls.hou_coordinator = User.objects.create_user(username="fa_cga_hou", password="pass12345")
        cls.other_hou = User.objects.create_user(username="fa_cga_other_hou", password="pass12345")
        cls.final_approver = User.objects.create_user(username="fa_cga_final", password="pass12345")
        cls.pc_user = User.objects.create_user(username="fa_cga_pc", password="pass12345")
        cls.sohar_staff = User.objects.create_user(username="fa_cga_sohar", password="pass12345")
        cls.wrong_unit_staff = User.objects.create_user(username="fa_cga_wrong_unit", password="pass12345")
        cls.inactive_staff = User.objects.create_user(
            username="fa_cga_inactive",
            password="pass12345",
            is_active=False,
        )

        unit = "Engineering Computing"
        spec = "Software Engineering"
        for user, role, branch, unit_val in [
            (cls.lecturer, cls.role_lecturer, UtasBranch.MUSCAT, unit),
            (cls.hou_coordinator, cls.role_hou, UtasBranch.MUSCAT, unit),
            (cls.other_hou, cls.role_hou, UtasBranch.MUSCAT, unit),
            (cls.final_approver, cls.role_hod, UtasBranch.MUSCAT, unit),
            (cls.pc_user, cls.role_pc, UtasBranch.MUSCAT, unit),
            (cls.sohar_staff, cls.role_lecturer, UtasBranch.SOHAR, unit),
            (cls.wrong_unit_staff, cls.role_lecturer, UtasBranch.MUSCAT, "Other Unit"),
            (cls.inactive_staff, cls.role_lecturer, UtasBranch.MUSCAT, unit),
        ]:
            StaffProfile.objects.create(
                user=user,
                name=user.username,
                email=f"{user.username}@example.com",
                role=role,
                branch=branch,
                unit=unit_val,
                specialization=spec,
            )

        cls.course = Course.objects.create(
            code="FACGA100",
            title="Final Approver CGA",
            course_type=4,
            unit=unit,
            specialization=spec,
            branch=UtasBranch.MUSCAT,
        )

    def _offering_ready(self, *, created_by=None) -> FinalResultsOffering:
        creator = created_by or self.lecturer
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=creator,
        )
        offering = FinalResultsOffering.objects.create(
            course=self.course,
            semester="S1",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            workflow=wf,
            created_by=creator,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="99S92001",
            student_name="Student One",
            section_number="1",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        offering.mid_exam_date = timezone.now().date()
        offering.final_exam_date = timezone.now().date()
        offering.merged_report_total_registered = 1
        offering.merged_report_debar_count = 0
        offering.merged_report_mfe_count = 0
        offering.merged_report_cheating_cases_count = 0
        offering.merged_report_withdrawn_count = 0
        offering.merged_report_total_took_final = 1
        offering.merged_report_observations = "Obs"
        offering.merged_report_recommendations = "Recs"
        offering.save()
        for re in offering.roster_entries.all():
            tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
            tm.test1_mark = Decimal("12")
            tm.mid_mark = Decimal("16")
            tm.test2_mark = Decimal("12")
            tm.final_exam_mark = Decimal("40")
            tm.save()
        return offering

    def _submit(self, offering, user, *, pc_user=None, final_approver_id=None):
        self.client.login(username=user.username, password="pass12345")
        data = {
            "signature_data": APPROVAL_SIGNATURE_DATA_URL,
            "pc_reviewer_user_id": str((pc_user or self.pc_user).id),
        }
        if final_approver_id is not None:
            data["final_approver_user_id"] = str(final_approver_id)
        return self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            data=data,
        )

    def _advance_to_final_stage(self, offering, *, submitter=None, final_approver_id=None):
        submitter = submitter or self.lecturer
        self._submit(
            offering,
            submitter,
            final_approver_id=final_approver_id,
        )
        self.client.login(username=self.pc_user.username, password="pass12345")
        self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU)

    def test_normal_coordinator_submit_unchanged(self):
        offering = self._offering_ready()
        response = self._submit(offering, self.lecturer)
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertIsNone(offering.final_approver_assigned_to_id)
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)

    def test_hou_coordinator_requires_final_approver(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        response = self._submit(offering, self.hou_coordinator)
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_hou_coordinator_submit_with_valid_final_approver(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        response = self._submit(
            offering,
            self.hou_coordinator,
            final_approver_id=self.final_approver.id,
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.final_approver_assigned_to_id, self.final_approver.id)

    def test_hou_coordinator_cannot_select_self_as_final_approver(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._submit(
            offering,
            self.hou_coordinator,
            final_approver_id=self.hou_coordinator.id,
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_hou_coordinator_cannot_select_pc_as_final_approver(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._submit(
            offering,
            self.hou_coordinator,
            final_approver_id=self.pc_user.id,
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_cross_branch_final_approver_rejected(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._submit(
            offering,
            self.hou_coordinator,
            final_approver_id=self.sohar_staff.id,
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_wrong_unit_final_approver_rejected(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._submit(
            offering,
            self.hou_coordinator,
            final_approver_id=self.wrong_unit_staff.id,
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_inactive_final_approver_rejected(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._submit(
            offering,
            self.hou_coordinator,
            final_approver_id=self.inactive_staff.id,
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_assigned_final_approver_can_approve(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._advance_to_final_stage(
            offering,
            submitter=self.hou_coordinator,
            final_approver_id=self.final_approver.id,
        )
        self.client.login(username=self.final_approver.username, password="pass12345")
        response = self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_APPROVED)
        self.assertEqual(offering.hou_approved_by_id, self.final_approver.id)

    def test_hou_submitter_cannot_approve_own_offering(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._advance_to_final_stage(
            offering,
            submitter=self.hou_coordinator,
            final_approver_id=self.final_approver.id,
        )
        self.client.login(username=self.hou_coordinator.username, password="pass12345")
        response = self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.assertEqual(response.status_code, 403)

    def test_other_hou_cannot_approve_when_assignee_set(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._advance_to_final_stage(
            offering,
            submitter=self.hou_coordinator,
            final_approver_id=self.final_approver.id,
        )
        self.client.login(username=self.other_hou.username, password="pass12345")
        response = self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.assertEqual(response.status_code, 403)

    def test_legacy_null_assignee_preserves_hou_approval(self):
        offering = self._offering_ready()
        self._advance_to_final_stage(offering)
        self.client.login(username=self.hou_coordinator.username, password="pass12345")
        response = self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.hou_approved_by_id, self.hou_coordinator.id)

    def test_assigned_final_approver_sees_dashboard_item(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._advance_to_final_stage(
            offering,
            submitter=self.hou_coordinator,
            final_approver_id=self.final_approver.id,
        )
        self.client.login(username=self.final_approver.username, password="pass12345")
        dash = self.client.get(reverse("dashboard_home"))
        self.assertContains(dash, "Approve Course Grade Analysis (Final Approver)")

    def test_other_hou_does_not_see_assigned_dashboard_item(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._advance_to_final_stage(
            offering,
            submitter=self.hou_coordinator,
            final_approver_id=self.final_approver.id,
        )
        self.client.login(username=self.other_hou.username, password="pass12345")
        dash = self.client.get(reverse("dashboard_home"))
        self.assertNotContains(dash, "Approve Course Grade Analysis (Final Approver)")

    def test_legacy_dashboard_hou_queue_unchanged(self):
        offering = self._offering_ready()
        self._advance_to_final_stage(offering)
        self.client.login(username=self.hou_coordinator.username, password="pass12345")
        dash = self.client.get(reverse("dashboard_home"))
        self.assertContains(dash, "Approve Course Grade Analysis (Head of Unit)")

    def test_final_approver_assignment_audit_created(self):
        from apps.workflows.models import AuditLog

        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._submit(
            offering,
            self.hou_coordinator,
            final_approver_id=self.final_approver.id,
        )
        row = AuditLog.objects.filter(
            entity_type="FinalResultsOffering",
            entity_id=str(offering.pk),
            action="FINAL_RESULTS_FINAL_APPROVER_ASSIGNED",
        ).get()
        self.assertEqual(row.after.get("final_approver_assigned_to_id"), self.final_approver.id)
        self.assertEqual(row.after.get("submitter_id"), self.hou_coordinator.id)
        self.assertNotIn("student", str(row.after).lower())

    def test_final_approval_audit_includes_approver(self):
        from apps.workflows.models import AuditLog

        offering = self._offering_ready(created_by=self.hou_coordinator)
        self._advance_to_final_stage(
            offering,
            submitter=self.hou_coordinator,
            final_approver_id=self.final_approver.id,
        )
        self.client.login(username=self.final_approver.username, password="pass12345")
        self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": offering.pk}),
            data={"signature_data": APPROVAL_SIGNATURE_DATA_URL},
        )
        row = AuditLog.objects.filter(
            entity_type="FinalResultsOffering",
            entity_id=str(offering.pk),
            action="FINAL_RESULTS_APPROVAL_HOU_APPROVED",
        ).latest("pk")
        self.assertEqual(row.after.get("approved_by_id"), self.final_approver.id)
        self.assertEqual(
            row.after.get("final_approver_assigned_to_id"),
            self.final_approver.id,
        )

    def test_submit_form_shows_final_approver_for_hou_coordinator(self):
        offering = self._offering_ready(created_by=self.hou_coordinator)
        self.client.login(username=self.hou_coordinator.username, password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(response, "Final Approver")
        self.assertContains(response, "avoid self-approval")

    def test_submit_form_hides_final_approver_for_normal_coordinator(self):
        offering = self._offering_ready()
        self.client.login(username=self.lecturer.username, password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertNotContains(response, "avoid self-approval")
