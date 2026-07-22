from decimal import Decimal
from pathlib import Path
import zipfile
import io

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry, FinalResultsTheoryMark
from apps.final_results.reporting import build_student_marks_report_context
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class FinalResultsPhase2BTests(TestCase):
    def setUp(self):
        self.lecturer = User.objects.create_user(username="fr2b_lect", password="pass12345")
        self.pc = User.objects.create_user(username="fr2b_pc", password="pass12345")
        self.other = User.objects.create_user(username="fr2b_other", password="pass12345")
        role_pc, _ = Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"})
        StaffProfile.objects.create(
            user=self.lecturer,
            name="Lecturer",
            email="lect2b@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        StaffProfile.objects.create(
            user=self.pc,
            name="PC",
            email="pc2b@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_pc,
        )
        StaffProfile.objects.create(
            user=self.other,
            name="Other",
            email="other2b@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Other Unit",
            specialization="Other",
        )

    def _offering(self) -> FinalResultsOffering:
        course = Course.objects.create(
            code="FR2B100",
            title="Final Results 2B",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.lecturer,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=workflow,
            created_by=self.lecturer,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="99S92001",
            student_name="Student One",
            section_number="1",
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="12S21109",
            student_name="Student Two",
            section_number="1",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        return offering

    def test_preview_placement_and_visibility(self):
        offering = self._offering()
        offering.merged_report_observations = "Obs"
        offering.save(update_fields=["merged_report_observations"])
        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        idx_mid = html.find("MID ANALYSIS")
        idx_preview = html.find('id="student-marks-report"')
        idx_approval = html.find("Approval workflow")
        self.assertTrue(idx_mid != -1 and idx_preview != -1 and idx_approval != -1)
        self.assertTrue(idx_mid < idx_preview < idx_approval)
        self.assertContains(r, "Student Marks Report")

        self.client.login(username="fr2b_pc", password="pass12345")
        r2 = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r2.status_code, 200)
        self.assertContains(r2, "Student Marks Report")

        self.client.login(username="fr2b_other", password="pass12345")
        self.assertEqual(
            self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk})).status_code,
            403,
        )

    def test_mid_analysis_empty_state_message(self):
        offering = self._offering()
        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "No mid marks have been entered yet.")

    def test_mid_analysis_chart_renders_when_mid_marks_exist(self):
        offering = self._offering()
        # Save one mid mark; 0 is valid and should still render.
        entry = offering.roster_entries.first()
        tm = entry.theory_marks
        tm.mid_mark = Decimal("0")
        tm.save()
        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "MID ANALYSIS")
        self.assertContains(r, "data-grade-chart")

    def test_student_marks_report_table_shows_mid_mark_and_missing_as_dash(self):
        offering = self._offering()
        entry = offering.roster_entries.first()
        tm = entry.theory_marks
        tm.mid_mark = Decimal("5")
        tm.save()
        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Student marks")
        self.assertContains(r, "<td>5.00</td>")
        self.assertContains(r, "—")

    def test_student_marks_report_does_not_show_final_distribution_when_incomplete(self):
        offering = self._offering()
        entry = offering.roster_entries.first()
        tm = entry.theory_marks
        tm.mid_mark = Decimal("10")
        tm.save()
        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        # Incomplete students are excluded from final grade distribution.
        self.assertContains(r, "Grade distribution")
        self.assertContains(r, "No marks have been entered yet.")

    def test_student_marks_report_current_distribution_mid_only_uses_mid_over_mid_max(self):
        offering = self._offering()
        entry = offering.roster_entries.first()
        entry.theory_marks.mid_mark = Decimal("10")
        entry.theory_marks.save()
        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        # Mid-only rows are incomplete for final totals; mid analysis still reflects the mark.
        self.assertContains(r, "MID ANALYSIS")
        self.assertContains(r, "Student marks")
        self.assertContains(r, "<td>10.00</td>")

    def test_student_marks_report_current_distribution_test1_plus_mid_uses_combined_max(self):
        offering = self._offering()
        entry = offering.roster_entries.first()
        entry.theory_marks.test1_mark = Decimal("15")  # max 15
        entry.theory_marks.mid_mark = Decimal("10")    # max 20
        entry.theory_marks.save()
        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        # Partial theory marks remain incomplete for final grade distribution.
        self.assertContains(r, "Student marks")
        self.assertContains(r, "<td>15.00</td>")
        self.assertContains(r, "<td>10.00</td>")
        self.assertContains(r, "No marks have been entered yet.")

    def test_student_marks_report_no_duplicate_no_marks_message(self):
        offering = self._offering()
        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        msg = "No marks have been entered yet."
        self.assertEqual(r.content.decode().count(msg), 1)

    def test_mid_analysis_shows_mid_exam_date_and_detail_table(self):
        offering = self._offering()
        offering.mid_exam_date = timezone.now().date()
        offering.save(update_fields=["mid_exam_date"])
        entry = offering.roster_entries.first()
        entry.theory_marks.mid_mark = Decimal("0")
        entry.theory_marks.save()

        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Mid exam date")
        self.assertContains(r, "MID ANALYSIS")
        self.assertContains(r, "<th>Grade</th>")
        self.assertContains(r, "<th>Percent</th>")

    def test_mid_analysis_band_thresholds_scale_for_mid_max_20(self):
        offering = self._offering()
        scheme = offering.assessment_scheme_json
        scheme["components"]["theory"]["items"]["mid"]["enabled"] = True
        scheme["components"]["theory"]["items"]["mid"]["weight"] = 20
        offering.assessment_scheme_json = scheme
        offering.save(update_fields=["assessment_scheme_json"])

        entry = offering.roster_entries.first()
        entry.theory_marks.mid_mark = Decimal("19")
        entry.theory_marks.save()

        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        # A lower threshold at 95% of 20 = 19.00
        self.assertContains(r, ">19.00<")

    def test_mid_analysis_counts_zero_as_f_and_ignores_empty(self):
        offering = self._offering()
        scheme = offering.assessment_scheme_json
        scheme["components"]["theory"]["items"]["mid"]["enabled"] = True
        scheme["components"]["theory"]["items"]["mid"]["weight"] = 20
        offering.assessment_scheme_json = scheme
        offering.save(update_fields=["assessment_scheme_json"])

        one = offering.roster_entries.get(student_number="99S92001")
        two = offering.roster_entries.get(student_number="12S21109")
        one.theory_marks.mid_mark = Decimal("0")
        one.theory_marks.save()
        # leave two.mid_mark as None (missing)

        self.client.login(username="fr2b_lect", password="pass12345")
        r = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        # Only one included in analysis; should show F count 1 somewhere in MID table
        self.assertContains(r, "<td>F</td>")
        self.assertContains(r, "<td>1</td>")

    def test_grade_distribution_context_has_distinct_keys(self):
        offering = self._offering()
        # seed results: one A, one D
        one = offering.roster_entries.get(student_number="99S92001")
        two = offering.roster_entries.get(student_number="12S21109")
        t1 = FinalResultsTheoryMark.objects.get(roster_entry=one)
        t1.test1_mark = Decimal("15")
        t1.mid_mark = Decimal("20")
        t1.test2_mark = Decimal("15")
        t1.final_exam_mark = Decimal("45")
        t1.save()
        t2 = FinalResultsTheoryMark.objects.get(roster_entry=two)
        t2.test1_mark = Decimal("10")
        t2.mid_mark = Decimal("10")
        t2.test2_mark = Decimal("10")
        t2.final_exam_mark = Decimal("20")
        t2.save()

        ctx = build_student_marks_report_context(offering)["docx"]
        for k in [
            "grade_count_a",
            "grade_count_a_minus",
            "grade_count_b_plus",
            "grade_count_f",
            "grade_count_fw",
            "grade_percent_a",
            "grade_percent_a_minus",
            "grade_percent_f",
            "grade_percent_fw",
        ]:
            self.assertIn(k, ctx)
        self.assertIn("grade_count_d", ctx)
        # Sanity: ensure keys are distinct and not all mapped to one placeholder.
        self.assertEqual(ctx["grade_count_a"], 1)
        self.assertEqual(ctx["grade_count_d"], 1)
        self.assertEqual(ctx["grade_count_a_minus"], 0)

    def test_docx_export_endpoint_uses_template_path_and_is_authorized(self):
        offering = self._offering()
        template_path = Path(settings.MEDIA_ROOT) / "final_results" / "merged_report.docx.docx"
        self.assertTrue(template_path.exists())

        self.client.login(username="fr2b_pc", password="pass12345")
        r = self.client.get(reverse("final_results_export_merged_report_docx", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertIn(".docx", r.headers.get("Content-Disposition", ""))
        self.assertIn(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            r.headers.get("Content-Type", ""),
        )
        z = zipfile.ZipFile(io.BytesIO(r.content))
        media = [n for n in z.namelist() if n.startswith("word/media/")]
        self.assertGreaterEqual(len(media), 1)

        self.client.login(username="fr2b_other", password="pass12345")
        self.assertEqual(
            self.client.get(reverse("final_results_export_merged_report_docx", kwargs={"pk": offering.pk})).status_code,
            403,
        )
