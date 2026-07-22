from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.final_results.grade_justification import (
    compute_grade_justification_metrics,
    grade_justification_submission_blockers,
)
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry, FinalResultsTheoryMark
from apps.final_results.reporting import offering_saved_grades_complete_for_approval as saved_complete
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import WorkflowInstance

User = get_user_model()

_MIN_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
APPROVAL_SIGNATURE_DATA_URL = f"data:image/png;base64,{_MIN_PNG_B64}"


class Phase3CThresholdCalculationTests(TestCase):
    def test_not_evaluated_before_saved_grades_complete(self):
        lecturer = User.objects.create_user(username="gj_thr1", password="pass12345")
        course = Course.objects.create(
            code="GJTHR1",
            title="T",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
            pass_grade="C",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=lecturer
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=lecturer,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering, student_number="S1", student_name="A", section_number="1"
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering, student_number="S2", student_name="B", section_number="1"
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        # Only one student fully entered — incomplete for approval bar.
        re0 = offering.roster_entries.order_by("id").first()
        tm = FinalResultsTheoryMark.objects.get(roster_entry=re0)
        tm.test1_mark = Decimal("12")
        tm.mid_mark = Decimal("16")
        tm.test2_mark = Decimal("12")
        tm.final_exam_mark = Decimal("40")
        tm.save()
        self.assertFalse(saved_complete(offering))
        m = compute_grade_justification_metrics(offering)
        self.assertFalse(m["evaluated"])

    def test_a_grade_percent_counts_exact_a_only(self):
        lecturer = User.objects.create_user(username="gj_thr2", password="pass12345")
        course = Course.objects.create(
            code="GJTHR2",
            title="T",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
            pass_grade="C",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=lecturer
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=lecturer,
        )
        for sid, name in (("S1", "High"), ("S2", "Mid")):
            FinalResultsRosterEntry.objects.create(
                offering=offering, student_number=sid, student_name=name, section_number="1"
            )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        entries = list(offering.roster_entries.order_by("student_number"))
        # 100% -> A
        for re in entries[:1]:
            tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
            tm.test1_mark = Decimal("15")
            tm.mid_mark = Decimal("20")
            tm.test2_mark = Decimal("15")
            tm.final_exam_mark = Decimal("50")
            tm.save()
        # ~80% -> B
        re = entries[1]
        tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
        tm.test1_mark = Decimal("12")
        tm.mid_mark = Decimal("16")
        tm.test2_mark = Decimal("12")
        tm.final_exam_mark = Decimal("40")
        tm.save()
        self.assertTrue(saved_complete(offering))
        m = compute_grade_justification_metrics(offering)
        self.assertTrue(m["evaluated"])
        self.assertEqual(m["high_a_count"], 1)
        self.assertEqual(m["included_count"], 2)
        self.assertEqual(m["high_a_percentage"], Decimal("50.00"))
        self.assertTrue(m["high_a_threshold_exceeded"])

    def test_fail_percent_uses_course_pass_grade(self):
        lecturer = User.objects.create_user(username="gj_thr3", password="pass12345")
        course = Course.objects.create(
            code="GJTHR3",
            title="T",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
            pass_grade="B",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=lecturer
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=lecturer,
        )
        for sid in ("S1", "S2"):
            FinalResultsRosterEntry.objects.create(
                offering=offering, student_number=sid, student_name=sid, section_number="1"
            )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        # ~80% -> B; pass B means B is pass, B- and below fail — 80% is B, not fail.
        for re in offering.roster_entries.all():
            tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
            tm.test1_mark = Decimal("12")
            tm.mid_mark = Decimal("16")
            tm.test2_mark = Decimal("12")
            tm.final_exam_mark = Decimal("40")
            tm.save()
        m = compute_grade_justification_metrics(offering)
        self.assertTrue(m["evaluated"])
        self.assertEqual(m["fail_count"], 0)
        self.assertFalse(m["fail_threshold_exceeded"])

    def test_submission_blockers_lists_both_messages_when_both_thresholds(self):
        lecturer = User.objects.create_user(username="gj_thr5", password="pass12345")
        course = Course.objects.create(
            code="GJTHR5",
            title="T",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
            pass_grade="C",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=lecturer
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=lecturer,
        )
        for sid in ("S1", "S2"):
            FinalResultsRosterEntry.objects.create(
                offering=offering, student_number=sid, student_name=sid, section_number="1"
            )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        entries = list(offering.roster_entries.order_by("student_number"))
        for re in entries[:1]:
            tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
            tm.test1_mark = Decimal("15")
            tm.mid_mark = Decimal("20")
            tm.test2_mark = Decimal("15")
            tm.final_exam_mark = Decimal("50")
            tm.save()
        re = entries[1]
        tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
        tm.test1_mark = Decimal("0")
        tm.mid_mark = Decimal("0")
        tm.test2_mark = Decimal("0")
        tm.final_exam_mark = Decimal("0")
        tm.save()
        msgs = grade_justification_submission_blockers(offering)
        self.assertEqual(len(msgs), 2)
        self.assertTrue(any("A-grade" in m for m in msgs))
        self.assertTrue(any("fail" in m.lower() for m in msgs))

    def test_zero_mark_is_real_mark_not_empty(self):
        lecturer = User.objects.create_user(username="gj_thr4", password="pass12345")
        course = Course.objects.create(
            code="GJTHR4",
            title="T",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
            pass_grade="C",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=lecturer
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=lecturer,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering, student_number="S1", student_name="Z", section_number="1"
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        re = offering.roster_entries.get()
        tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
        tm.test1_mark = Decimal("0")
        tm.mid_mark = Decimal("0")
        tm.test2_mark = Decimal("0")
        tm.final_exam_mark = Decimal("0")
        tm.save()
        m = compute_grade_justification_metrics(offering)
        self.assertTrue(m["evaluated"])
        self.assertEqual(m["fail_count"], 1)


class Phase3CSaveSubmissionReviewerTests(TestCase):
    def setUp(self):
        self.lecturer = User.objects.create_user(username="gj_sv_lect", password="pass12345")
        self.ac_user = User.objects.create_user(username="gj_sv_ac", password="pass12345")
        self.pc_user = User.objects.create_user(username="gj_sv_pc", password="pass12345")
        role_pc, _ = Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "PC"})
        StaffProfile.objects.create(
            user=self.lecturer,
            name="Lecturer",
            email="l@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        self.ac_profile = StaffProfile.objects.create(
            user=self.ac_user,
            name="AC",
            email="ac@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        StaffProfile.objects.create(
            user=self.pc_user,
            name="PC",
            email="pc@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_pc,
        )

    def _offering_high_a(self) -> FinalResultsOffering:
        course = Course.objects.create(
            code="GJSV99",
            title="High A",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
            pass_grade="C",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=self.lecturer
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            workflow=wf,
            created_by=self.lecturer,
        )
        for sid in ("S1", "S2"):
            FinalResultsRosterEntry.objects.create(
                offering=offering, student_number=sid, student_name=sid, section_number="1"
            )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        entries = list(offering.roster_entries.order_by("student_number"))
        for re in entries[:1]:
            tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
            tm.test1_mark = Decimal("15")
            tm.mid_mark = Decimal("20")
            tm.test2_mark = Decimal("15")
            tm.final_exam_mark = Decimal("50")
            tm.save()
        re = entries[1]
        tm = FinalResultsTheoryMark.objects.get(roster_entry=re)
        tm.test1_mark = Decimal("12")
        tm.mid_mark = Decimal("16")
        tm.test2_mark = Decimal("12")
        tm.final_exam_mark = Decimal("40")
        tm.save()
        offering.mid_exam_date = timezone.now().date()
        offering.final_exam_date = timezone.now().date()
        offering.merged_report_total_registered = 2
        offering.merged_report_debar_count = 0
        offering.merged_report_mfe_count = 0
        offering.merged_report_cheating_cases_count = 0
        offering.merged_report_withdrawn_count = 0
        offering.merged_report_total_took_final = 2
        offering.merged_report_observations = "o"
        offering.merged_report_recommendations = "r"
        offering.save()
        return offering

    def _committee(self, offering: FinalResultsOffering):
        c = Committee.objects.create(
            name="Assessment Committee",
            scope_level="UNIT",
            branch=UtasBranch.MUSCAT,
            unit=offering.course.unit,
            active=True,
            created_by=self.lecturer,
        )
        CommitteeMembership.objects.create(committee=c, staff_profile=self.ac_profile, role="MEMBER")

    def test_lecturer_sees_justification_section_when_roster(self):
        offering = self._offering_high_a()
        self.client.login(username="gj_sv_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "GRADE DISTRIBUTION JUSTIFICATION")

    def test_save_justification_in_draft(self):
        offering = self._offering_high_a()
        self.client.login(username="gj_sv_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_grade_justification_save", kwargs={"pk": offering.pk}),
            data={"high_a_justification": "Because excellent cohort.", "fail_justification": ""},
        )
        self.assertEqual(r.status_code, 302)
        offering.refresh_from_db()
        self.assertIn("excellent", offering.high_a_justification)
        self.assertEqual(offering.grade_justification_updated_by_id, self.lecturer.id)

    def test_pc_cannot_save_justifications(self):
        offering = self._offering_high_a()
        self.client.login(username="gj_sv_pc", password="pass12345")
        r = self.client.post(
            reverse("final_results_grade_justification_save", kwargs={"pk": offering.pk}),
            data={"high_a_justification": "nope", "fail_justification": ""},
        )
        self.assertEqual(r.status_code, 403)

    def test_submission_blocked_without_justification_when_high_a(self):
        offering = self._offering_high_a()
        self._committee(offering)
        self.client.login(username="gj_sv_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            data={"ac_verifier_id": str(self.ac_profile.id), "signature_data": APPROVAL_SIGNATURE_DATA_URL},
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "A-grade percentage exceeds 20%")
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_submission_allowed_when_justification_provided(self):
        offering = self._offering_high_a()
        self._committee(offering)
        offering.high_a_justification = "Strong group."
        offering.save(update_fields=["high_a_justification"])
        self.client.login(username="gj_sv_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            data={
                "pc_reviewer_user_id": str(self.pc_user.id),
                "signature_data": APPROVAL_SIGNATURE_DATA_URL,
            },
        )
        self.assertEqual(r.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)
        self.assertEqual(offering.pc_assigned_to_id, self.pc_user.id)

    def test_lecturer_can_save_when_returned_for_correction(self):
        offering = self._offering_high_a()
        self._committee(offering)
        offering.approval_status = FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION
        offering.save(update_fields=["approval_status"])
        self.client.login(username="gj_sv_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_grade_justification_save", kwargs={"pk": offering.pk}),
            data={"high_a_justification": "Returned notes.", "fail_justification": ""},
        )
        self.assertEqual(r.status_code, 302)
        offering.refresh_from_db()
        self.assertIn("Returned", offering.high_a_justification)

    def test_submission_still_blocked_by_readiness_when_incomplete(self):
        offering = self._offering_high_a()
        self._committee(offering)
        offering.high_a_justification = "x"
        offering.mid_exam_date = None
        offering.final_exam_date = None
        offering.save(update_fields=["high_a_justification", "mid_exam_date", "final_exam_date"])
        self.client.login(username="gj_sv_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            data={
                "pc_reviewer_user_id": str(self.pc_user.id),
                "signature_data": APPROVAL_SIGNATURE_DATA_URL,
            },
            follow=True,
        )
        self.assertContains(r, "Cannot submit: missing readiness items")
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)

    def test_ac_verifier_sees_justifications_read_only(self):
        offering = self._offering_high_a()
        self._committee(offering)
        offering.high_a_justification = "Explained."
        offering.save(update_fields=["high_a_justification"])
        offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        offering.ac_verifier_id = self.ac_profile.id
        offering.save(update_fields=["approval_status", "ac_verifier"])
        self.client.login(username="gj_sv_ac", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Explained.")
        self.assertContains(r, "read-only")
        self.assertNotContains(r, "Save grade justifications")


class Phase3CSummaryScopeTests(TestCase):
    def setUp(self):
        self.pc = User.objects.create_user(username="gj_sum_pc", password="pass12345")
        self.other_pc = User.objects.create_user(username="gj_sum_opc", password="pass12345")
        role_pc, _ = Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "PC"})
        StaffProfile.objects.create(
            user=self.pc,
            name="PC1",
            email="p1@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_pc,
        )
        StaffProfile.objects.create(
            user=self.other_pc,
            name="PC2",
            email="p2@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Mechanical Engineering",
            role=role_pc,
        )
        self.lecturer = User.objects.create_user(username="gj_sum_lect", password="pass12345")
        StaffProfile.objects.create(
            user=self.lecturer,
            name="L",
            email="l@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )

    def _offering_on_spec(self, code: str, spec: str):
        course = Course.objects.create(
            code=code,
            title="T",
            course_type=4,
            unit="Engineering Computing",
            specialization=spec,
            pass_grade="C",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=self.lecturer
        )
        return FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=wf,
            created_by=self.lecturer,
        )

    def test_pc_sees_only_scoped_rows(self):
        o_match = self._offering_on_spec("GJSPEC1", "Software Engineering")
        o_other = self._offering_on_spec("GJSPEC2", "Mechanical Engineering")
        o_match.high_a_justification = "note"
        o_match.save(update_fields=["high_a_justification"])
        o_other.high_a_justification = "other"
        o_other.save(update_fields=["high_a_justification"])
        self.client.login(username="gj_sum_pc", password="pass12345")
        r = self.client.get(reverse("final_results_grade_justification_summary"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "GJSPEC1")
        self.assertNotContains(r, "GJSPEC2")

    def test_unrelated_lecturer_blocked_from_summary(self):
        self._offering_on_spec("GJBLK1", "Software Engineering")
        self.client.login(username="gj_sum_lect", password="pass12345")
        r = self.client.get(reverse("final_results_grade_justification_summary"))
        self.assertEqual(r.status_code, 403)
