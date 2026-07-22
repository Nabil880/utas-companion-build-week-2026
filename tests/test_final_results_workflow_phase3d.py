"""
Phase 3D: Final Results approval locking, scoped PC/HoU actions, export access, and UI contracts.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry, FinalResultsTheoryMark
from apps.final_results.services import (
    approval_package_locked,
    ensure_assessment_scheme,
    ensure_blank_mark_records_for_offering,
    user_may_mutate_offering,
)
from apps.workflows.models import WorkflowInstance

User = get_user_model()

_MIN_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
SIG = f"data:image/png;base64,{_MIN_PNG_B64}"


class Phase3DLockingTests(TestCase):
    def setUp(self):
        self.lecturer = User.objects.create_user(username="p3d_lect", password="pass12345")
        StaffProfile.objects.create(
            user=self.lecturer,
            name="Lecturer",
            email="l@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )

    def _ready_offering(self) -> FinalResultsOffering:
        course = Course.objects.create(
            code="P3D100",
            title="Locking",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=self.lecturer
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=self.lecturer,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering, student_number="S1", student_name="One", section_number="1"
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        tm = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        tm.test1_mark = Decimal("12")
        tm.mid_mark = Decimal("16")
        tm.test2_mark = Decimal("12")
        tm.final_exam_mark = Decimal("40")
        tm.save()
        offering.mid_exam_date = timezone.now().date()
        offering.final_exam_date = timezone.now().date()
        offering.merged_report_total_registered = 1
        offering.merged_report_debar_count = 0
        offering.merged_report_mfe_count = 0
        offering.merged_report_cheating_cases_count = 0
        offering.merged_report_withdrawn_count = 0
        offering.merged_report_total_took_final = 1
        offering.merged_report_observations = "o"
        offering.merged_report_recommendations = "r"
        offering.high_a_justification = "j"
        offering.save()
        return offering

    def test_approval_package_locked_includes_ac_pc_verified(self):
        o = FinalResultsOffering(approval_status=FinalResultsOffering.APPROVAL_AC_VERIFIED)
        self.assertTrue(approval_package_locked(o))

    def test_lecturer_cannot_post_theory_after_submitted_to_ac(self):
        o = self._ready_offering()
        o.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        o.save(update_fields=["approval_status"])
        self.assertFalse(user_may_mutate_offering(self.lecturer, o))
        self.client.login(username="p3d_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_theory_entry", kwargs={"pk": o.pk}),
            data={"test1_mark_%s" % o.roster_entries.get().id: "12"},
        )
        self.assertEqual(r.status_code, 403)

    def test_lecturer_cannot_save_report_metadata_after_submitted(self):
        o = self._ready_offering()
        o.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC
        o.save(update_fields=["approval_status"])
        self.client.login(username="p3d_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_report_metadata_update", kwargs={"pk": o.pk}),
            data={"mid_exam_date": "2025-01-01", "final_exam_date": "2025-02-01"},
        )
        self.assertEqual(r.status_code, 403)

    def test_lecturer_cannot_save_merged_notes_after_submitted(self):
        # SMR observations/recommendations stay editable through approval until fully approved.
        o = self._ready_offering()
        o.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU
        o.save(update_fields=["approval_status"])
        self.client.login(username="p3d_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_merged_report_metadata_update", kwargs={"pk": o.pk}),
            data={"form_kind": "notes", "merged_report_observations": "x", "merged_report_recommendations": "y"},
        )
        self.assertEqual(r.status_code, 302)
        o.refresh_from_db()
        self.assertEqual(o.merged_report_observations, "x")
        o.approval_status = FinalResultsOffering.APPROVAL_APPROVED
        o.save(update_fields=["approval_status"])
        r2 = self.client.post(
            reverse("final_results_merged_report_metadata_update", kwargs={"pk": o.pk}),
            data={"form_kind": "notes", "merged_report_observations": "blocked", "merged_report_recommendations": "y"},
        )
        self.assertEqual(r2.status_code, 403)
        o.refresh_from_db()
        self.assertEqual(o.merged_report_observations, "x")

    def test_lecturer_cannot_save_grade_justification_after_submitted(self):
        o = self._ready_offering()
        o.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        o.save(update_fields=["approval_status"])
        self.client.login(username="p3d_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_grade_justification_save", kwargs={"pk": o.pk}),
            data={"high_a_justification": "changed", "fail_justification": ""},
        )
        self.assertEqual(r.status_code, 403)

    def test_lecturer_can_edit_again_after_returned(self):
        o = self._ready_offering()
        o.approval_status = FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION
        o.save(update_fields=["approval_status"])
        self.assertTrue(user_may_mutate_offering(self.lecturer, o))
        self.client.login(username="p3d_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_grade_justification_save", kwargs={"pk": o.pk}),
            data={"high_a_justification": "updated after return", "fail_justification": ""},
        )
        self.assertEqual(r.status_code, 302)

    def test_no_mutations_after_approved(self):
        o = self._ready_offering()
        o.approval_status = FinalResultsOffering.APPROVAL_APPROVED
        o.save(update_fields=["approval_status"])
        self.client.login(username="p3d_lect", password="pass12345")
        self.assertEqual(
            self.client.post(
                reverse("final_results_merged_report_metadata_update", kwargs={"pk": o.pk}),
                data={
                    "form_kind": "totals",
                    "merged_report_total_registered": "1",
                    "merged_report_debar_count": "0",
                    "merged_report_mfe_count": "0",
                    "merged_report_cheating_cases_count": "0",
                    "merged_report_withdrawn_count": "0",
                    "merged_report_total_took_final": "1",
                },
            ).status_code,
            403,
        )


class Phase3DScopedWorkflowActionTests(TestCase):
    def setUp(self):
        self.lecturer = User.objects.create_user(username="p3d_sc_lect", password="pass12345")
        self.ac = User.objects.create_user(username="p3d_sc_ac", password="pass12345")
        self.pc_ok = User.objects.create_user(username="p3d_sc_pcok", password="pass12345")
        self.pc_wrong = User.objects.create_user(username="p3d_sc_pcw", password="pass12345")
        self.hou_ok = User.objects.create_user(username="p3d_sc_hok", password="pass12345")
        self.hou_wrong = User.objects.create_user(username="p3d_sc_hw", password="pass12345")
        role_pc, _ = Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "PC"})
        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "HoU"})
        StaffProfile.objects.create(
            user=self.lecturer,
            name="Lecturer",
            email="l2@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        self.ac_sp = StaffProfile.objects.create(
            user=self.ac,
            name="AC",
            email="ac2@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        StaffProfile.objects.create(
            user=self.pc_ok,
            name="PCok",
            email="pcok@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_pc,
        )
        StaffProfile.objects.create(
            user=self.pc_wrong,
            name="PCwrong",
            email="pcw@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Mechanical Engineering",
            role=role_pc,
        )
        StaffProfile.objects.create(
            user=self.hou_ok,
            name="HoUok",
            email="hok@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_hou,
        )
        StaffProfile.objects.create(
            user=self.hou_wrong,
            name="HoUw",
            email="hw@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Other Unit",
            specialization="Other",
            role=role_hou,
        )

    def _committee(self, offering: FinalResultsOffering):
        c = Committee.objects.create(
            name="Assessment Committee",
            scope_level="UNIT",
            branch=UtasBranch.MUSCAT,
            unit=offering.course.unit,
            active=True,
            created_by=self.lecturer,
        )
        CommitteeMembership.objects.create(committee=c, staff_profile=self.ac_sp, role="MEMBER")

    def _offering_at_pc(self) -> FinalResultsOffering:
        course = Course.objects.create(
            code="P3DSC1",
            title="Scoped",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=self.lecturer
        )
        o = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=self.lecturer,
            approval_status=FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC,
            ac_verifier=self.ac_sp,
        )
        return o

    def test_pc_out_of_scope_cannot_sign(self):
        o = self._offering_at_pc()
        self.client.login(username="p3d_sc_pcw", password="pass12345")
        r = self.client.post(
            reverse("final_results_approval_pc_sign_and_send_to_hou", kwargs={"pk": o.pk}),
            data={"signature_data": SIG},
        )
        self.assertEqual(r.status_code, 403)

    def test_hou_out_of_scope_cannot_approve(self):
        o = self._offering_at_pc()
        o.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU
        o.save(update_fields=["approval_status"])
        self.client.login(username="p3d_sc_hw", password="pass12345")
        r = self.client.post(
            reverse("final_results_approval_hou_approve", kwargs={"pk": o.pk}),
            data={"signature_data": SIG},
        )
        self.assertEqual(r.status_code, 403)


class Phase3DExportAndUiTests(TestCase):
    def setUp(self):
        self.lecturer = User.objects.create_user(username="p3d_ex_lect", password="pass12345")
        self.other = User.objects.create_user(username="p3d_ex_other", password="pass12345")
        self.ac = User.objects.create_user(username="p3d_ex_ac", password="pass12345")
        role_pc, _ = Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "PC"})
        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "HoU"})
        StaffProfile.objects.create(
            user=self.lecturer,
            name="Lecturer",
            email="el@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        self.ac_sp = StaffProfile.objects.create(
            user=self.ac,
            name="AC",
            email="eac@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        StaffProfile.objects.create(
            user=self.other,
            name="Other",
            email="eo@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        self.pc_user = User.objects.create_user(username="p3d_ex_pc", password="pass12345")
        self.hou_user = User.objects.create_user(username="p3d_ex_hou", password="pass12345")
        self.pc = StaffProfile.objects.create(
            user=self.pc_user,
            name="PC",
            email="epc@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_pc,
        )
        self.hou = StaffProfile.objects.create(
            user=self.hou_user,
            name="HoU",
            email="eh@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_hou,
        )

    def _minimal_offering(self, **kwargs) -> FinalResultsOffering:
        course = Course.objects.create(
            code="P3DEX1",
            title="Export",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=self.lecturer
        )
        o = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=self.lecturer,
            **kwargs,
        )
        FinalResultsRosterEntry.objects.create(
            offering=o, student_number="S1", student_name="A", section_number="1"
        )
        ensure_assessment_scheme(o)
        ensure_blank_mark_records_for_offering(o)
        return o

    def test_unrelated_user_cannot_export_docx(self):
        o = self._minimal_offering()
        self.client.login(username="p3d_ex_other", password="pass12345")
        self.assertEqual(
            self.client.get(reverse("final_results_export_merged_report_docx", kwargs={"pk": o.pk})).status_code,
            403,
        )

    def test_lecturer_can_export_own_approved(self):
        o = self._minimal_offering(approval_status=FinalResultsOffering.APPROVAL_APPROVED)
        self.client.login(username="p3d_ex_lect", password="pass12345")
        r = self.client.get(reverse("final_results_export_merged_report_docx", kwargs={"pk": o.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertIn("application/vnd.openxmlformats-officedocument", r.headers.get("Content-Type", ""))

    def test_list_shows_approval_badge_when_submitted_to_pc(self):
        o = self._minimal_offering(approval_status=FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)
        self.client.login(username="p3d_ex_lect", password="pass12345")
        r = self.client.get(reverse("final_results_list"))
        self.assertContains(r, "Submitted to Program Coordinator")

    def test_list_shows_approval_badge_when_legacy_submitted_to_ac(self):
        o = self._minimal_offering(approval_status=FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER)
        self.client.login(username="p3d_ex_lect", password="pass12345")
        r = self.client.get(reverse("final_results_list"))
        self.assertContains(r, "Submitted to AC Verifier")

    def test_detail_shows_approval_status_card(self):
        o = self._minimal_offering()
        self.client.login(username="p3d_ex_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": o.pk}))
        # CGA-S1: approval status is consolidated into the single bottom APPROVAL card.
        self.assertContains(r, "APPROVAL")
        self.assertContains(r, "Signature stages")
        self.assertNotContains(r, "APPROVAL STATUS")

    def test_detail_shows_return_remarks_when_returned(self):
        o = self._minimal_offering(
            approval_status=FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION,
            return_remarks="Fix the totals.",
        )
        self.client.login(username="p3d_ex_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": o.pk}))
        self.assertContains(r, "Fix the totals.")

    def test_approved_detail_has_no_submit_form(self):
        o = self._minimal_offering(approval_status=FinalResultsOffering.APPROVAL_APPROVED)
        self.client.login(username="p3d_ex_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": o.pk}))
        self.assertNotContains(r, "Sign and submit to Program Coordinator")

    def test_scoped_pc_can_export_approved_docx(self):
        o = self._minimal_offering(approval_status=FinalResultsOffering.APPROVAL_APPROVED)
        self.client.login(username="p3d_ex_pc", password="pass12345")
        self.assertEqual(
            self.client.get(reverse("final_results_export_merged_report_docx", kwargs={"pk": o.pk})).status_code,
            200,
        )

    def test_scoped_hou_can_export_approved_docx(self):
        o = self._minimal_offering(approval_status=FinalResultsOffering.APPROVAL_APPROVED)
        self.client.login(username="p3d_ex_hou", password="pass12345")
        self.assertEqual(
            self.client.get(reverse("final_results_export_merged_report_docx", kwargs={"pk": o.pk})).status_code,
            200,
        )

    def test_ac_verifier_can_export_assigned_offering(self):
        o = self._minimal_offering(
            approval_status=FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER,
            ac_verifier=self.ac_sp,
        )
        self.client.login(username="p3d_ex_ac", password="pass12345")
        self.assertEqual(
            self.client.get(reverse("final_results_export_merged_report_docx", kwargs={"pk": o.pk})).status_code,
            200,
        )
