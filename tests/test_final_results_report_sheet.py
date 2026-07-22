from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import (
    FinalResultsLabActivityMark,
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsTheoryMark,
)
from apps.final_results.calculations import calculate_offering_results, summarize_result_distribution
from apps.final_results.reporting import (
    build_merged_report_context,
    build_student_marks_report_context,
    build_student_marks_report_marks_table,
    report_metadata_values,
)
from apps.final_results.student_exam_status import derive_student_exam_status_totals
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class FinalResultsReportSheetTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="reportuser",
            password="pass12345",
            first_name="Rana",
            last_name="Lecturer",
        )
        self.coordinator = User.objects.create_user(
            username="pcuser",
            password="pass12345",
            first_name="Paula",
            last_name="Coordinator",
        )

    def _offering(self, *, course_type: int) -> FinalResultsOffering:
        course = Course.objects.create(
            code=f"EGCO{6000 + course_type + FinalResultsOffering.objects.count()}",
            title="Report Course",
            course_type=course_type,
            semester_number=69,
            department="Engineering",
            specialization="Software",
            course_level="Advanced Diploma",
            unit="Unit A",
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.user,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="Spring",
            academic_year="2025-26",
            workflow=workflow,
            created_by=self.user,
        )
        CDPDocument.objects.create(
            course_code=course.code,
            course_title=course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            owner=self.coordinator,
            data={},
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="99S92001",
            student_name="Student One",
            section_number="1",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        return offering

    def test_report_metadata_form_saves_only_exam_dates(self):
        offering = self._offering(course_type=4)
        self.client.login(username="reportuser", password="pass12345")
        response = self.client.post(
            reverse("final_results_report_metadata_update", kwargs={"pk": offering.pk}),
            {
                "mid_exam_date": "2026-03-10",
                "final_exam_date": "2026-05-14",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        offering.refresh_from_db()
        self.assertEqual(str(offering.mid_exam_date), "2026-03-10")
        self.assertEqual(str(offering.final_exam_date), "2026-05-14")

    def test_merged_report_notes_form_saves_observations_and_recommendations(self):
        offering = self._offering(course_type=4)
        self.client.login(username="reportuser", password="pass12345")
        response = self.client.post(
            reverse("final_results_merged_report_metadata_update", kwargs={"pk": offering.pk}),
            {
                "form_kind": "notes",
                "merged_report_observations": "Observed a strong recovery after mid-semester.",
                "merged_report_recommendations": "Assessment Committee to verify moderation notes.",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        offering.refresh_from_db()
        self.assertEqual(offering.merged_report_observations, "Observed a strong recovery after mid-semester.")
        self.assertEqual(offering.merged_report_recommendations, "Assessment Committee to verify moderation notes.")

    def test_merged_report_totals_are_derived_not_manually_saved(self):
        offering = self._offering(course_type=4)
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        theory.exam_status = FinalResultsTheoryMark.EXAM_STATUS_DEBARRED
        theory.save(update_fields=["exam_status"])
        self.client.login(username="reportuser", password="pass12345")
        response = self.client.post(
            reverse("final_results_merged_report_metadata_update", kwargs={"pk": offering.pk}),
            {
                "form_kind": "totals",
                "merged_report_total_registered": "99",
                "merged_report_debar_count": "88",
                "merged_report_mfe_count": "77",
                "merged_report_cheating_cases_count": "66",
                "merged_report_withdrawn_count": "55",
                "merged_report_total_took_final": "44",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        offering.refresh_from_db()
        self.assertIsNone(offering.merged_report_total_registered)
        detail = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(detail, "Calculated totals")
        self.assertContains(detail, "Calculated totals")
        self.assertContains(detail, "Debarred")
        self.assertContains(detail, "<strong>1</strong>", html=False)
        self.assertNotContains(detail, "Save Student Marks Report totals")

    def test_derived_totals_count_each_status(self):
        offering = self._offering(course_type=4)
        for idx in range(2, 6):
            FinalResultsRosterEntry.objects.create(
                offering=offering,
                student_number=f"12S29{idx:03d}",
                student_name=f"Student {idx}",
                section_number="1",
            )
        ensure_blank_mark_records_for_offering(offering)
        roster = list(offering.roster_entries.order_by("id"))
        statuses = [
            FinalResultsTheoryMark.EXAM_STATUS_TOOK_EXAM,
            FinalResultsTheoryMark.EXAM_STATUS_ABSENT,
            FinalResultsTheoryMark.EXAM_STATUS_DEBARRED,
            FinalResultsTheoryMark.EXAM_STATUS_WITHDRAWN,
            FinalResultsTheoryMark.EXAM_STATUS_CHEATING_CASE,
        ]
        for entry, status in zip(roster, statuses):
            tm = FinalResultsTheoryMark.objects.get(roster_entry=entry)
            tm.exam_status = status
            tm.save(update_fields=["exam_status"])
        totals = derive_student_exam_status_totals(offering)
        self.assertEqual(totals["registered_students"], 5)
        self.assertEqual(totals["took_final_exam"], 1)
        self.assertEqual(totals["missed_final"], 1)
        self.assertEqual(totals["debarred"], 1)
        self.assertEqual(totals["withdrawn"], 1)
        self.assertEqual(totals["cheating_cases"], 1)

    def test_report_header_values_are_derived(self):
        offering = self._offering(course_type=4)
        values = report_metadata_values(offering)
        self.assertEqual(values["unit_of_engineering"], "Unit A")
        self.assertEqual(values["specialization"], "Software")
        self.assertEqual(values["course_level"], "Advanced Diploma")
        self.assertEqual(values["section_label"], "1")
        self.assertEqual(values["semester_no_display"], "69")
        self.assertEqual(values["semester_label_display"], "2-Spring")
        self.assertEqual(values["academic_year_display"], "2025-26")
        self.assertEqual(values["academic_period_text"], "Feb-2026 to Jul-2026")
        self.assertEqual(values["course_coordinator_name"], "Rana Lecturer")
        self.assertEqual(values["course_lecturer_names"], "Rana Lecturer")

    def test_merged_report_context_exposes_notes_totals_and_grade_distribution(self):
        offering = self._offering(course_type=4)
        offering.merged_report_observations = "Observation text"
        offering.merged_report_recommendations = "Recommendation text"
        offering.save()
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        theory.test1_mark = Decimal("15")
        theory.mid_mark = Decimal("20")
        theory.test2_mark = Decimal("15")
        theory.final_exam_mark = Decimal("45")
        theory.exam_status = FinalResultsTheoryMark.EXAM_STATUS_DEBARRED
        theory.save()
        distribution = summarize_result_distribution(calculate_offering_results(offering))
        context = build_merged_report_context(offering, distribution)
        self.assertEqual(context["narrative"]["observations"], "Observation text")
        self.assertEqual(context["narrative"]["recommendations"], "Recommendation text")
        self.assertEqual(context["manual_totals"]["total_registered"], 1)
        self.assertEqual(context["manual_totals"]["debar_fw"], 1)
        self.assertEqual(context["manual_totals"]["absent_final_exam"], 0)
        self.assertEqual(context["manual_totals"]["cheating_case"], 0)
        self.assertEqual(context["manual_totals"]["withdrawn"], 0)
        self.assertEqual(context["manual_totals"]["took_final_exam"], 0)
        self.assertIn("counts", context["grade_distribution"])
        self.assertIn("percents", context["grade_distribution"])
        self.assertEqual(context["approval_footer"]["lecturer_coordinator_name"], "Rana Lecturer")

    def test_offering_page_consolidated_student_marks_report(self):
        offering = self._offering(course_type=4)
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        theory.test1_mark = Decimal("15")
        theory.mid_mark = Decimal("20")
        theory.test2_mark = Decimal("15")
        theory.final_exam_mark = Decimal("45")
        theory.save()

        self.client.login(username="reportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Student Marks Report")
        self.assertContains(response, "Calculated totals")
        self.assertContains(response, "Student marks")
        self.assertContains(response, "Grade distribution")
        self.assertContains(response, "Marks summary")
        self.assertNotContains(response, "OBSERVATIONS &amp; RECOMMENDATIONS")
        self.assertNotContains(response, "Observations &amp; Recommendations: Incomplete")
        self.assertNotContains(response, "Observations &amp; Recommendations: Ready")
        self.assertContains(response, "Save observations and recommendations")
        self.assertContains(response, "Observations and recommendations")
        self.assertNotContains(response, "COURSE GRADE ANALYSIS - ALL MARKS DISTRIBUTION SHEET")
        self.assertNotContains(response, "COURSE GRADE ANALYSIS - MID ANALYSIS")
        self.assertNotContains(response, "STUDENT MARKS REPORT TOTALS")
        self.assertNotContains(response, ">Signatures<", html=False)
        self.assertNotContains(response, "lecturer_signature_role")
        self.assertContains(
            response,
            reverse("final_results_export_student_marks_list_docx", kwargs={"pk": offering.pk}),
        )
        self.assertContains(response, "Download student marks list (DOCX)")
        self.assertContains(response, "This is to share the total marks before the final exam.")

    def test_export_context_still_includes_notes_and_signatures(self):
        offering = self._offering(course_type=4)
        offering.merged_report_observations = "Export observation"
        offering.merged_report_recommendations = "Export recommendation"
        offering.save()
        ctx = build_student_marks_report_context(offering)
        self.assertEqual(ctx["docx"]["observations"], "Export observation")
        self.assertEqual(ctx["docx"]["recommendations"], "Export recommendation")
        self.assertIn("lecturer_signature_role", ctx["docx"])
        self.assertIn("footer_full_text", ctx["docx"])
        self.assertIn("official_student_marks_rows", ctx["docx"])
        self.assertFalse(ctx["docx"]["show_ac_verifier_block"])

    def test_report_style_section_renders(self):
        offering = self._offering(course_type=4)
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        theory.test1_mark = Decimal("15")
        theory.mid_mark = Decimal("20")
        theory.test2_mark = Decimal("15")
        theory.final_exam_mark = Decimal("45")
        theory.save()

        self.client.login(username="reportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Student Marks Report")
        self.assertContains(response, "Marks summary")
        self.assertContains(response, "Unit of engineering")
        self.assertContains(response, "Unit A")
        self.assertContains(response, "2-Spring")
        self.assertContains(response, "Feb-2026 to Jul-2026")
        self.assertContains(response, "Student marks")
        # CGA-S1: the nested "All marks distribution" matrix is removed from the report.
        self.assertNotContains(response, "STUDENT ID NO")
        self.assertNotContains(response, "GRADE( MIXED)")
        self.assertNotContains(response, "All marks distribution")

    def test_active_inactive_component_display_is_scheme_driven(self):
        offering = self._offering(course_type=2)
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        theory.test1_mark = Decimal("8")
        theory.final_exam_mark = Decimal("18")
        theory.save()

        self.client.login(username="reportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        # Student marks table columns are scheme-driven: Type 2 enables Test 1 + Final Exam + Lab.
        self.assertContains(response, "Test 1/Assignment")
        self.assertContains(response, "Final Exam")
        self.assertContains(response, "Lab Total")

    def test_computed_results_are_collapsible(self):
        offering = self._offering(course_type=4)
        self.client.login(username="reportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(response, "<details", html=False)
        self.assertContains(response, "RESULTS READINESS")

    def test_top_approval_status_card_removed_bottom_approval_remains(self):
        offering = self._offering(course_type=4)
        self.client.login(username="reportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        # Duplicate top "APPROVAL STATUS" card is gone; bottom approval workflow stays.
        self.assertNotContains(response, "APPROVAL STATUS")
        self.assertContains(response, "Approval workflow")
        self.assertContains(response, "Signature stages")

    def test_mid_analysis_is_standalone_collapsed_section_not_nested(self):
        offering = self._offering(course_type=4)
        self.client.login(username="reportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        # Standalone offering-page section (uppercase heading) exists.
        self.assertContains(response, "MID ANALYSIS")
        self.assertContains(response, 'id="mid-analysis"', html=False)
        # The old nested "Mid analysis" sub-section inside the Student Marks Report is gone.
        self.assertNotContains(response, "Mid analysis")
        self.assertNotContains(response, "Temporary assumption for this phase")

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

    def test_lab_missing_shows_incomplete_lab_marks_summary(self):
        offering = self._offering(course_type=2)
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        theory.test1_mark = Decimal("8")
        theory.final_exam_mark = Decimal("18")
        theory.save()

        self.client.login(username="reportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Lab marks: Incomplete")
        self.assertContains(response, "Theory marks: Ready")

    def test_incomplete_row_shows_dashes_in_student_marks_report(self):
        offering = self._offering(course_type=2)
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        theory.test1_mark = Decimal("8")
        theory.final_exam_mark = Decimal("18")
        theory.save()

        table = build_student_marks_report_marks_table(offering)
        row_cells = table["rows"][0]["cells"]
        total_index = next(idx for idx, col in enumerate(table["columns"]) if col["key"] == "total")
        grade_index = next(idx for idx, col in enumerate(table["columns"]) if col["key"] == "grade")
        self.assertEqual(row_cells[total_index], "—")
        self.assertEqual(row_cells[grade_index], "—")
        self.assertEqual(table["current_distribution"]["included_count"], 0)

    def test_grade_distribution_excludes_incomplete_rows(self):
        offering = self._offering(course_type=2)
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="99S94001",
            student_name="Student Two",
            section_number="1",
        )
        ensure_blank_mark_records_for_offering(offering)
        entries = list(offering.roster_entries.order_by("id"))
        for entry in entries:
            theory = entry.theory_marks
            theory.test1_mark = Decimal("8")
            theory.final_exam_mark = Decimal("18")
            theory.save()
        self._fill_all_lab_marks(offering)

        table = build_student_marks_report_marks_table(offering)
        self.assertEqual(table["current_distribution"]["included_count"], 2)

        incomplete_theory = entries[1].theory_marks
        incomplete_theory.final_exam_mark = None
        incomplete_theory.save()

        table = build_student_marks_report_marks_table(offering)
        self.assertEqual(table["current_distribution"]["included_count"], 1)

        ctx = build_student_marks_report_context(offering)
        self.assertIn(
            "Grade distribution is based on students with complete marks.",
            ctx["preview"]["distribution_preview"]["note"],
        )

    def test_lab_total_zero_only_when_lab_complete(self):
        offering = self._offering(course_type=2)
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        theory.test1_mark = Decimal("8")
        theory.final_exam_mark = Decimal("18")
        theory.save()
        self._fill_all_lab_marks(offering)
        lab_mark = FinalResultsLabMark.objects.get(roster_entry=offering.roster_entries.get())
        for activity in FinalResultsLabActivityMark.objects.filter(lab_mark=lab_mark):
            activity.mark = Decimal("0")
            activity.save()
        lab_mark.lab_mid_assessment_mark = Decimal("0")
        lab_mark.lab_final_assessment_mark = Decimal("0")
        lab_mark.save()

        table = build_student_marks_report_marks_table(offering)
        row_cells = table["rows"][0]["cells"]
        lab_total_index = next(
            idx for idx, col in enumerate(table["columns"]) if col["key"] == "lab_total"
        )
        total_index = next(idx for idx, col in enumerate(table["columns"]) if col["key"] == "total")
        self.assertEqual(row_cells[lab_total_index], "0.00")
        self.assertNotEqual(row_cells[total_index], "—")

    def test_student_marks_insights_section_renders(self):
        offering = self._offering(course_type=4)
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        theory.test1_mark = Decimal("15")
        theory.mid_mark = Decimal("20")
        theory.test2_mark = Decimal("15")
        theory.final_exam_mark = Decimal("45")
        theory.save()

        self.client.login(username="reportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Student Marks Insights")
        self.assertContains(response, "Component averages")
        self.assertContains(response, "Component average marks across entered theory and lab components.")
        self.assertContains(response, "Marks summary")
        self.assertContains(response, "Examination dates")
        self.assertContains(response, "Calculated totals")
        self.assertContains(response, "Student marks")
        self.assertContains(response, "Grade distribution")
        self.assertNotContains(response, "Pass / fail")
        self.assertNotContains(response, "Mark bands")
        self.assertNotContains(response, "conic-gradient")
        self.assertNotContains(response, "Missing marks insight")
        self.assertNotContains(response, "All marks distribution")

    def test_student_marks_table_includes_status_column(self):
        offering = self._offering(course_type=4)
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        theory.exam_status = FinalResultsTheoryMark.EXAM_STATUS_WITHDRAWN
        theory.save()

        table = build_student_marks_report_marks_table(offering)
        column_keys = [col["key"] for col in table["columns"]]
        self.assertIn("status", column_keys)
        status_index = column_keys.index("status")
        grade_index = column_keys.index("grade")
        self.assertGreater(status_index, grade_index)
        self.assertEqual(table["rows"][0]["cells"][status_index], "Withdrawn")

    def test_student_marks_insights_context_keeps_component_averages_only(self):
        offering = self._offering(course_type=2)
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="99S94002",
            student_name="Student Two",
            section_number="1",
        )
        ensure_blank_mark_records_for_offering(offering)
        entries = list(offering.roster_entries.order_by("id"))
        for entry in entries:
            theory = entry.theory_marks
            theory.test1_mark = Decimal("8")
            theory.final_exam_mark = Decimal("18")
            theory.save()
        self._fill_all_lab_marks(offering)

        incomplete_theory = entries[1].theory_marks
        incomplete_theory.final_exam_mark = None
        incomplete_theory.save()

        ctx = build_student_marks_report_context(offering)
        insights = ctx["preview"]["student_marks_insights"]["charts"]
        self.assertEqual(set(insights.keys()), {"component_average_bar_chart"})
        self.assertTrue(insights["component_average_bar_chart"]["has_data"])

        table = build_student_marks_report_marks_table(offering)
        row_cells = table["rows"][1]["cells"]
        total_index = next(idx for idx, col in enumerate(table["columns"]) if col["key"] == "total")
        grade_index = next(idx for idx, col in enumerate(table["columns"]) if col["key"] == "grade")
        self.assertEqual(row_cells[total_index], "—")
        self.assertEqual(row_cells[grade_index], "—")
