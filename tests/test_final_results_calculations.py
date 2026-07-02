import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from apps.catalog.models import Course
from apps.final_results.calculations import (
    calculate_offering_results,
    summarize_offering_marks_readiness,
)
from apps.final_results.models import (
    FinalResultsImport,
    FinalResultsLabActivityMark,
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsTheoryMark,
)
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import WorkflowInstance

User = get_user_model()


def _build_absent_percentage_pdf(*, student_rows: list[tuple[str, str, str]]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    text = c.beginText(40, 750)
    text.textLine("Course Code: EGCO3110")
    text.textLine("Course Title: Software Engineering")
    text.textLine("Lecturer: Dr. Example")
    text.textLine("Section: 1")
    text.textLine("")
    for sid, name, pct in student_rows:
        text.textLine(f"{sid} {name} {pct}%")
    c.drawText(text)
    c.save()
    return buf.getvalue()


class FinalResultsCalculationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="calcuser", password="pass12345")

    def _offering(self, *, course_type: int, roster_size: int = 1) -> FinalResultsOffering:
        course = Course.objects.create(
            code=f"EGCO{4000 + course_type + FinalResultsOffering.objects.count()}",
            title="Calc Course",
            course_type=course_type,
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.user,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="1",
            academic_year="2025-26",
            workflow=workflow,
            created_by=self.user,
        )
        for idx in range(roster_size):
            FinalResultsRosterEntry.objects.create(
                offering=offering,
                student_number=f"12S21{idx:03d}",
                student_name=f"Student {idx}",
                section_number="1",
            )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        return offering

    def test_theory_subtotal_uses_only_active_components(self):
        offering = self._offering(course_type=2)
        roster_entry = offering.roster_entries.get()
        theory = FinalResultsTheoryMark.objects.get(roster_entry=roster_entry)
        theory.test1_mark = Decimal("8")
        theory.mid_mark = Decimal("99")
        theory.test2_mark = Decimal("77")
        theory.final_exam_mark = Decimal("19")
        theory.save()

        row = calculate_offering_results(offering)[0]
        self.assertEqual(row.theory_subtotal, Decimal("27.00"))

    def test_lab_total_uses_activity_average_and_active_subcomponents(self):
        offering = self._offering(course_type=2)
        roster_entry = offering.roster_entries.get()
        lab_mark = FinalResultsLabMark.objects.get(roster_entry=roster_entry)
        for activity_no in range(1, 11):
            FinalResultsLabActivityMark.objects.filter(
                lab_mark=lab_mark,
                activity_no=activity_no,
            ).update(mark=Decimal(str(activity_no)))
        lab_mark.lab_mid_assessment_mark = Decimal("9")
        lab_mark.lab_final_assessment_mark = Decimal("10")
        lab_mark.save()

        row = calculate_offering_results(offering)[0]
        self.assertEqual(row.lab_total, Decimal("24.50"))

    def test_final_total_is_sum_of_theory_and_lab_when_ready(self):
        offering = self._offering(course_type=1)
        roster_entry = offering.roster_entries.get()
        theory = FinalResultsTheoryMark.objects.get(roster_entry=roster_entry)
        theory.test1_mark = Decimal("9")
        theory.mid_mark = Decimal("18")
        theory.final_exam_mark = Decimal("35")
        theory.save()

        lab_mark = FinalResultsLabMark.objects.get(roster_entry=roster_entry)
        for activity_no in range(1, 11):
            FinalResultsLabActivityMark.objects.filter(
                lab_mark=lab_mark,
                activity_no=activity_no,
            ).update(mark=Decimal("8"))
        lab_mark.lab_final_assessment_mark = Decimal("9")
        lab_mark.save()

        row = calculate_offering_results(offering)[0]
        self.assertTrue(row.is_ready)
        self.assertEqual(row.theory_subtotal, Decimal("62.00"))
        self.assertEqual(row.lab_total, Decimal("17.00"))
        self.assertEqual(row.final_total, Decimal("79.00"))

    def test_final_grade_uses_new_scale_boundaries(self):
        offering = self._offering(course_type=4, roster_size=11)
        targets = [
            ("12S21000", Decimal("95"), "A"),
            ("12S21001", Decimal("90"), "A-"),
            ("12S21002", Decimal("85"), "B+"),
            ("12S21003", Decimal("80"), "B"),
            ("12S21004", Decimal("75"), "B-"),
            ("12S21005", Decimal("70"), "C+"),
            ("12S21006", Decimal("65"), "C"),
            ("12S21007", Decimal("60"), "C-"),
            ("12S21008", Decimal("55"), "D+"),
            ("12S21009", Decimal("50"), "D"),
            ("12S21010", Decimal("49"), "F"),
        ]
        for student_number, total, _grade in targets:
            roster_entry = offering.roster_entries.get(student_number=student_number)
            theory = FinalResultsTheoryMark.objects.get(roster_entry=roster_entry)
            theory.test1_mark = min(total, Decimal("15"))
            remaining = total - theory.test1_mark
            theory.mid_mark = min(remaining, Decimal("20"))
            remaining -= theory.mid_mark
            theory.test2_mark = min(remaining, Decimal("15"))
            remaining -= theory.test2_mark
            theory.final_exam_mark = remaining
            theory.save()

        rows = {row.roster_entry.student_number: row for row in calculate_offering_results(offering)}
        for student_number, _total, grade in targets:
            with self.subTest(student_number=student_number):
                self.assertEqual(rows[student_number].final_grade, grade)

    def test_missing_required_marks_leave_result_incomplete(self):
        offering = self._offering(course_type=2)
        roster_entry = offering.roster_entries.get()
        theory = FinalResultsTheoryMark.objects.get(roster_entry=roster_entry)
        theory.test1_mark = Decimal("8")
        theory.final_exam_mark = Decimal("19")
        theory.save()

        row = calculate_offering_results(offering)[0]
        self.assertFalse(row.is_ready)
        self.assertEqual(row.readiness_label, "Incomplete")
        self.assertIn("Activity 1", row.missing_components)
        self.assertEqual(row.final_total, None)
        self.assertEqual(row.final_grade, "—")

    def test_summarize_offering_marks_readiness_flags_lab_gaps(self):
        offering = self._offering(course_type=2)
        roster_entry = offering.roster_entries.get()
        theory = FinalResultsTheoryMark.objects.get(roster_entry=roster_entry)
        theory.test1_mark = Decimal("8")
        theory.final_exam_mark = Decimal("19")
        theory.save()

        summary = summarize_offering_marks_readiness(offering)
        self.assertFalse(summary.all_ready)
        self.assertTrue(summary.theory_ready)
        self.assertFalse(summary.lab_ready)
        self.assertIn("Activity 1", summary.lab_missing_components)

    def test_summarize_offering_marks_readiness_flags_both_theory_and_lab_gaps(self):
        offering = self._offering(course_type=2)
        summary = summarize_offering_marks_readiness(offering)
        self.assertFalse(summary.all_ready)
        self.assertFalse(summary.theory_ready)
        self.assertFalse(summary.lab_ready)
        self.assertIn("Test 1/Assignment", summary.theory_missing_components)
        self.assertIn("Activity 1", summary.lab_missing_components)

    def test_offering_detail_shows_read_only_computed_results(self):
        offering = self._offering(course_type=4)
        roster_entry = offering.roster_entries.get()
        theory = FinalResultsTheoryMark.objects.get(roster_entry=roster_entry)
        theory.test1_mark = Decimal("15")
        theory.mid_mark = Decimal("20")
        theory.test2_mark = Decimal("15")
        theory.final_exam_mark = Decimal("45")
        theory.save()

        self.client.login(username="calcuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "RESULTS READINESS")
        self.assertContains(response, "95.00")
        self.assertContains(response, "A")
        self.assertContains(response, "Expand / collapse")

    def test_roster_reimport_blocked_after_marks_entered_for_normal_owner(self):
        offering = self._offering(course_type=4)
        roster_entry = offering.roster_entries.get()
        theory = FinalResultsTheoryMark.objects.get(roster_entry=roster_entry)
        theory.test1_mark = Decimal("10")
        theory.save()

        self.client.login(username="calcuser", password="pass12345")
        pdf_bytes = _build_absent_percentage_pdf(student_rows=[("99999999", "New Student", "1")])
        upload = SimpleUploadedFile("new_roster.pdf", pdf_bytes, content_type="application/pdf")
        response = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": upload},
            follow=True,
        )
        self.assertContains(response, "Student list upload is closed because marks have started")
        self.assertEqual(FinalResultsImport.objects.filter(offering=offering).count(), 0)
        self.assertTrue(
            FinalResultsRosterEntry.objects.filter(offering=offering, student_number=roster_entry.student_number).exists()
        )

    def test_lab_activity_headers_follow_bound_scheme_count(self):
        offering = self._offering(course_type=2)
        scheme = offering.assessment_scheme_json
        scheme["components"]["lab"]["items"]["lab_activity"]["activity_count"] = 3
        offering.assessment_scheme_json = scheme
        offering.save(update_fields=["assessment_scheme_json"])

        self.client.login(username="calcuser", password="pass12345")
        response = self.client.get(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Act 1")
        self.assertContains(response, "Act 3")
        self.assertContains(response, 'data-activity-col="4"', html=False)
        self.assertContains(response, 'id_activity_count" value="3"', html=False)

    def test_updated_upload_allowed_when_roster_ready_without_marks(self):
        offering = self._offering(course_type=4)
        offering.status = FinalResultsOffering.STATUS_ROSTER_READY
        offering.save(update_fields=["status"])

        self.client.login(username="calcuser", password="pass12345")
        pdf_bytes = _build_absent_percentage_pdf(student_rows=[("99999999", "New Student", "1")])
        upload = SimpleUploadedFile("updated_roster.pdf", pdf_bytes, content_type="application/pdf")
        response = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": upload},
            follow=True,
        )
        self.assertContains(response, "Review uploaded student list")
        self.assertEqual(FinalResultsImport.objects.filter(offering=offering).count(), 1)

    def test_derived_totals_count_missing_theory_row_as_took_exam(self):
        from apps.final_results.student_exam_status import derive_student_exam_status_totals

        offering = self._offering(course_type=4, roster_size=2)
        roster = list(offering.roster_entries.order_by("id"))
        FinalResultsTheoryMark.objects.filter(roster_entry=roster[1]).delete()
        totals = derive_student_exam_status_totals(offering)
        self.assertEqual(totals["registered_students"], 2)
        self.assertEqual(totals["took_final_exam"], 2)


class FinalResultsSmrInsightsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="insightuser", password="pass12345")

    def _offering(self, *, course_type: int, roster_size: int = 2) -> FinalResultsOffering:
        course = Course.objects.create(
            code=f"EGCO{5000 + course_type + FinalResultsOffering.objects.count()}",
            title="Insight Course",
            course_type=course_type,
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.user,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="1",
            academic_year="2025-26",
            workflow=workflow,
            created_by=self.user,
        )
        for idx in range(roster_size):
            FinalResultsRosterEntry.objects.create(
                offering=offering,
                student_number=f"12S22{idx:03d}",
                student_name=f"Student {idx}",
                section_number="1",
            )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        return offering

    def _fill_all_lab_marks(self, offering):
        scheme = offering.assessment_scheme_json
        activity_count = int(
            scheme["components"]["lab"]["items"]["lab_activity"]["activity_count"]
        )
        for entry in offering.roster_entries.all():
            lab_mark = entry.lab_marks
            for activity_no in range(1, activity_count + 1):
                FinalResultsLabActivityMark.objects.filter(
                    lab_mark=lab_mark,
                    activity_no=activity_no,
                ).update(mark=Decimal("5"))
            lab_mark.lab_mid_assessment_mark = Decimal("8")
            lab_mark.lab_final_assessment_mark = Decimal("9")
            lab_mark.save()

    def test_component_average_excludes_missing_marks_from_average(self):
        from apps.final_results.smr_insights import build_student_marks_report_insights_context

        offering = self._offering(course_type=4, roster_size=2)
        entries = list(offering.roster_entries.order_by("id"))
        theory_one = entries[0].theory_marks
        theory_one.test1_mark = Decimal("10")
        theory_one.mid_mark = Decimal("20")
        theory_one.test2_mark = Decimal("10")
        theory_one.final_exam_mark = Decimal("40")
        theory_one.save()
        theory_two = entries[1].theory_marks
        theory_two.mid_mark = Decimal("20")
        theory_two.test2_mark = Decimal("10")
        theory_two.final_exam_mark = Decimal("40")
        theory_two.save()

        ctx = build_student_marks_report_insights_context(offering)
        chart = ctx["charts"]["component_average_bar_chart"]
        test1_row = next(r for r in chart["rows"] if "Test" in r["label"])
        self.assertEqual(test1_row["included_count"], 1)
        self.assertEqual(test1_row["value_display"], "10.00")

    def test_exam_status_report_labels(self):
        from apps.final_results.models import FinalResultsTheoryMark
        from apps.final_results.student_exam_status import exam_status_report_label

        self.assertEqual(
            exam_status_report_label(FinalResultsTheoryMark.EXAM_STATUS_TOOK_EXAM),
            "Took final exam",
        )
        self.assertEqual(
            exam_status_report_label(FinalResultsTheoryMark.EXAM_STATUS_ABSENT),
            "Missed final",
        )
        self.assertEqual(
            exam_status_report_label(FinalResultsTheoryMark.EXAM_STATUS_DEBARRED),
            "Debarred",
        )
        self.assertEqual(
            exam_status_report_label(FinalResultsTheoryMark.EXAM_STATUS_CHEATING_CASE),
            "Cheating case",
        )
