import csv
import io
import tempfile
import zipfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from apps.final_results.models import (
    FinalResultsLabActivityMark,
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsTheoryMark,
)
from apps.final_results.docx_exports import render_student_marks_report_docx, resolve_official_smr_template_path
from apps.final_results.reporting import build_official_smr_footer_context, build_student_marks_report_context
from apps.final_results.smr_docx_tables import (
    SMR_STUDENT_MARKS_COLUMN_WIDTHS_DXA,
    SMR_STUDENT_MARKS_HEADER_FILL,
    SMR_STUDENT_MARKS_STRIPE_FILL,
    SMR_STUDENT_MARKS_TABLE_HEADERS,
    SMR_STUDENT_MARKS_TABLE_MARKER,
    build_smr_student_marks_docx_rows,
)
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import WorkflowInstance

try:
    from docx import Document
except ImportError:  # pragma: no cover
    Document = None

User = get_user_model()


class FinalResultsExportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="exportuser", password="pass12345")

    def _offering(self, *, course_type: int) -> FinalResultsOffering:
        course = Course.objects.create(
            code=f"EGCO{5000 + course_type + FinalResultsOffering.objects.count()}",
            title="Export Course",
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

    def _seed_ready_marks(self, offering: FinalResultsOffering) -> None:
        first = offering.roster_entries.get(student_number="99S92001")
        second = offering.roster_entries.get(student_number="12S21109")

        first_theory = FinalResultsTheoryMark.objects.get(roster_entry=first)
        first_theory.test1_mark = Decimal("15")
        first_theory.mid_mark = Decimal("20")
        first_theory.test2_mark = Decimal("15")
        first_theory.final_exam_mark = Decimal("45")
        first_theory.save()

        second_theory = FinalResultsTheoryMark.objects.get(roster_entry=second)
        second_theory.test1_mark = Decimal("10")
        second_theory.mid_mark = Decimal("10")
        second_theory.test2_mark = Decimal("10")
        second_theory.final_exam_mark = Decimal("20")
        second_theory.save()

    def test_theory_marks_entry_export_generates_csv_from_current_results(self):
        offering = self._offering(course_type=4)
        self._seed_ready_marks(offering)
        self.client.login(username="exportuser", password="pass12345")

        response = self.client.get(reverse("final_results_export_theory_marks_entry", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("theory_marks_entry.csv", response["Content-Disposition"])

        decoded = response.content.decode("utf-8-sig")
        self.assertIn("Course code,{}".format(offering.course.code), decoded)
        self.assertIn("Test 1/Assignment", decoded)
        self.assertIn("Mid", decoded)
        self.assertIn("Test 2/Assignment", decoded)
        self.assertIn("Final Exam", decoded)
        self.assertIn("95.00", decoded)
        self.assertIn("A", decoded)
        self.assertEqual(Artifact.objects.filter(artifact_type="FINAL_RESULTS_THEORY_MARKS_ENTRY_CSV").count(), 1)

    def test_theory_marks_entry_export_respects_active_components_only(self):
        offering = self._offering(course_type=2)
        roster_entry = offering.roster_entries.get(student_number="99S92001")
        theory = FinalResultsTheoryMark.objects.get(roster_entry=roster_entry)
        theory.test1_mark = Decimal("8")
        theory.final_exam_mark = Decimal("18")
        theory.save()

        lab_mark = FinalResultsLabMark.objects.get(roster_entry=roster_entry)
        for activity_no in range(1, 11):
            FinalResultsLabActivityMark.objects.filter(lab_mark=lab_mark, activity_no=activity_no).update(mark=Decimal("5"))
        lab_mark.lab_mid_assessment_mark = Decimal("9")
        lab_mark.lab_final_assessment_mark = Decimal("10")
        lab_mark.save()

        self.client.login(username="exportuser", password="pass12345")
        response = self.client.get(reverse("final_results_export_theory_marks_entry", kwargs={"pk": offering.pk}))
        decoded = response.content.decode("utf-8-sig")
        self.assertIn("Test 1/Assignment", decoded)
        self.assertIn("Final Exam", decoded)
        self.assertNotIn("Mid,", decoded)
        self.assertNotIn("Test 2/Assignment", decoded)

    def test_merged_report_export_generates_html_with_distribution(self):
        offering = self._offering(course_type=4)
        self._seed_ready_marks(offering)
        self.client.login(username="exportuser", password="pass12345")

        response = self.client.get(reverse("final_results_export_merged_report", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/html; charset=utf-8")
        self.assertIn("merged_report.html", response["Content-Disposition"])
        self.assertContains(response, "STUDENT MARKS REPORT")
        self.assertContains(response, "Student Final Results")
        self.assertContains(response, "Grade Distribution")
        self.assertContains(response, "95.00")
        self.assertContains(response, "50.00")
        self.assertContains(response, ">A<", html=False)
        self.assertContains(response, ">D<", html=False)
        self.assertEqual(Artifact.objects.filter(artifact_type="FINAL_RESULTS_MERGED_REPORT_HTML").count(), 1)

    def test_merged_report_reflects_incomplete_results(self):
        offering = self._offering(course_type=2)
        roster_entry = offering.roster_entries.get(student_number="99S92001")
        theory = FinalResultsTheoryMark.objects.get(roster_entry=roster_entry)
        theory.test1_mark = Decimal("8")
        theory.final_exam_mark = Decimal("18")
        theory.save()

        self.client.login(username="exportuser", password="pass12345")
        response = self.client.get(reverse("final_results_export_merged_report", kwargs={"pk": offering.pk}))
        self.assertContains(response, "Incomplete")
        self.assertContains(response, "Activity 1")
        self.assertContains(response, "<td>0</td>", html=False)
    def test_export_links_appear_on_offering_workspace(self):
        offering = self._offering(course_type=4)
        self.client.login(username="exportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(response, reverse("final_results_export_merged_report_docx", kwargs={"pk": offering.pk}))

    def test_student_marks_report_docx_grade_counts_match_context(self):
        """
        Template must use distinct placeholders per column (grade_count_a, grade_count_b_plus, …).
        Rendered document.xml should not leave duplicate grade_count_a cells for every column.
        """
        template_path = resolve_official_smr_template_path()
        if template_path is None:
            self.skipTest("official SMR template not in MEDIA_ROOT")
        offering = self._offering(course_type=4)
        self._seed_ready_marks(offering)
        ctx = build_student_marks_report_context(offering)["docx"]
        self.assertNotEqual(ctx.get("grade_count_a"), ctx.get("grade_count_d_plus"))
        self.assertFalse(ctx.get("show_ac_verifier_block"))
        body = render_student_marks_report_docx(
            template_path=template_path,
            context=ctx,
            offering=offering,
        )
        xml = zipfile.ZipFile(io.BytesIO(body)).read("word/document.xml").decode("utf-8")
        # Unresolved placeholder would still show "grade_count_a" in multiple cells (bad template)
        self.assertLessEqual(xml.count("grade_count_a"), 1)
        # Static label text remains in the current runtime template.
        self.assertIn("Lecturer/ Course Coordinator", xml)
        self.assertIn("Program Coordinator", xml)

    def test_official_smr_footer_context_present(self):
        offering = self._offering(course_type=4)
        offering.branch = UtasBranch.MUSCAT
        offering.semester = "2"
        offering.academic_year = "2025-26"
        offering.course.department = "Applied Chemical Engineering"
        offering.course.unit = "Applied Sciences"
        offering.save(update_fields=["branch", "semester", "academic_year"])
        offering.course.save(update_fields=["department", "unit"])
        footer = build_official_smr_footer_context(offering)
        self.assertEqual(footer["footer_institution_code"], "UTAS")
        self.assertEqual(footer["footer_branch_code"], "MCT")
        self.assertEqual(footer["footer_report_code"], "CGR")
        self.assertIn("UTAS_MCT", footer["footer_document_code"])
        self.assertIn(offering.course.code, footer["footer_document_code"])
        self.assertIn("Effective Date:", footer["footer_full_text"])
        ctx = build_student_marks_report_context(offering)["docx"]
        self.assertIn("footer_full_text", ctx)
        self.assertTrue(ctx["footer_document_code"])

    def test_direct_to_pc_offering_export_context_hides_ac_verifier_stage(self):
        offering = self._offering(course_type=4)
        offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC
        offering.save(update_fields=["approval_status"])
        ctx = build_student_marks_report_context(offering)["docx"]
        self.assertFalse(ctx["show_ac_verifier_block"])
        self.assertFalse(ctx["has_legacy_ac_verifier_stage"])
        self.assertEqual(ctx["ac_verifier_signature_name"], "")
        self.assertEqual(ctx["ac_verifier_signature_role"], "")

    def test_legacy_ac_offering_export_context_keeps_ac_verifier_stage(self):
        ac_user = User.objects.create_user(
            username="export_ac",
            password="pass12345",
            first_name="AC",
            last_name="Verifier",
        )
        ac_profile = StaffProfile.objects.create(
            user=ac_user,
            name="AC Verifier",
            email="ac@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
        )
        offering = self._offering(course_type=4)
        offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        offering.ac_verifier = ac_profile
        offering.submitted_to_ac_at = timezone.now()
        offering.ac_verified_by = ac_user
        offering.ac_verified_at = timezone.now()
        offering.save()
        ctx = build_student_marks_report_context(offering)["docx"]
        self.assertTrue(ctx["show_ac_verifier_block"])
        self.assertTrue(ctx["has_legacy_ac_verifier_stage"])
        self.assertEqual(ctx["ac_verifier_signature_name"], "AC Verifier")
        self.assertEqual(ctx["ac_verifier_signature_role"], "Assessment Committee Verifier")

    def test_official_export_context_includes_observations_and_official_student_rows(self):
        offering = self._offering(course_type=4)
        self._seed_ready_marks(offering)
        offering.merged_report_observations = "Export observation"
        offering.merged_report_recommendations = "Export recommendation"
        offering.save(update_fields=["merged_report_observations", "merged_report_recommendations"])
        ctx = build_student_marks_report_context(offering)["docx"]
        self.assertEqual(ctx["observations"], "Export observation")
        self.assertEqual(ctx["recommendations"], "Export recommendation")
        self.assertTrue(ctx["official_student_marks_ready"])
        self.assertEqual(len(ctx["official_student_marks_rows"]), 2)

    @override_settings(
        FINAL_RESULTS_OFFICIAL_SMR_TEMPLATE="media/final_results/__missing_official_smr__.docx",
        MEDIA_ROOT="/tmp/utas_missing_smr_media",
    )
    def test_missing_official_template_redirects_with_message(self):
        offering = self._offering(course_type=4)
        self.client.login(username="exportuser", password="pass12345")
        response = self.client.get(
            reverse("final_results_export_merged_report_docx", kwargs={"pk": offering.pk}),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Official Student Marks Report template is not available")

    def test_student_marks_list_button_appears_when_roster_exists(self):
        offering = self._offering(course_type=4)
        self.client.login(username="exportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(response, "Download student marks list (DOCX)")
        self.assertContains(response, "This is to share the total marks before the final exam.")
        self.assertContains(
            response,
            reverse("final_results_export_student_marks_list_docx", kwargs={"pk": offering.pk}),
        )

    def test_student_marks_list_button_absent_without_roster(self):
        course = Course.objects.create(code="EGCO5999", title="No Roster Course", course_type=4)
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
        self.client.login(username="exportuser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertNotContains(response, "Download student marks list (DOCX)")

    def test_student_marks_list_docx_download(self):
        if Document is None:
            self.skipTest("python-docx not installed")
        offering = self._offering(course_type=4)
        self._seed_ready_marks(offering)
        self.client.login(username="exportuser", password="pass12345")
        response = self.client.get(
            reverse("final_results_export_student_marks_list_docx", kwargs={"pk": offering.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertIn("Student_Marks.docx", response["Content-Disposition"])
        self.assertIn("Export_Course", response["Content-Disposition"])
        self.assertIn("Section1", response["Content-Disposition"])
        self.assertIn("_1_2025_", response["Content-Disposition"])
        self.assertEqual(
            Artifact.objects.filter(artifact_type="FINAL_RESULTS_STUDENT_MARKS_LIST_DOCX").count(),
            1,
        )

        doc = Document(io.BytesIO(response.content))
        text = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("Export Course", text)
        self.assertIn("Section: 1", text)
        self.assertIn("2025-26", text)

        table = doc.tables[0]
        header_cells = [cell.text for cell in table.rows[0].cells]
        self.assertEqual(
            header_cells,
            [
                "S No",
                "Section",
                "Student ID",
                "Student Name",
                "Test 1 / Assignment",
                "Mid",
                "Lab Total",
                "Total",
            ],
        )
        row_one = [cell.text for cell in table.rows[1].cells]
        self.assertEqual(row_one[0], "1")
        self.assertEqual(row_one[2], "99S92001")
        self.assertEqual(row_one[3], "Student One")
        self.assertEqual(row_one[4], "15.00")
        self.assertEqual(row_one[5], "20.00")
        self.assertEqual(row_one[7], "95.00")

        full_xml = zipfile.ZipFile(io.BytesIO(response.content)).read("word/document.xml").decode("utf-8")
        self.assertNotIn("Observations", full_xml)
        self.assertNotIn("Recommendations", full_xml)
        self.assertNotIn("Assessment Committee Verifier", full_xml)

    def test_student_marks_list_docx_cross_branch_user_forbidden(self):
        owner = User.objects.create_user(username="export_owner", password="pass12345")
        other = User.objects.create_user(username="export_other", password="pass12345")
        StaffProfile.objects.create(
            user=owner,
            name="Owner",
            email="owner@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
        )
        StaffProfile.objects.create(
            user=other,
            name="Other",
            email="other@example.com",
            branch=UtasBranch.SOHAR,
            unit="Other Unit",
        )
        course = Course.objects.create(
            code="EGCO5888",
            title="Branch Export Course",
            course_type=4,
            unit="Engineering Computing",
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=owner,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            workflow=workflow,
            created_by=owner,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="99S92001",
            student_name="Student One",
            section_number="1",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)

        self.client.login(username="export_other", password="pass12345")
        response = self.client.get(
            reverse("final_results_export_student_marks_list_docx", kwargs={"pk": offering.pk})
        )
        self.assertEqual(response.status_code, 403)


@override_settings(MEDIA_ROOT="/tmp/utas_test_fr_export_hou_sig")
class CGAHoUSignatureDocxExportTests(TestCase):
    def test_attach_signature_images_reads_hou_signature_image_field(self):
        from unittest.mock import MagicMock

        from apps.final_results.docx_exports import _attach_signature_images

        user = User.objects.create_user("hou_docx", password="pass")
        course = Course.objects.create(code="HOUX101", title="HoU Export", course_type=4)
        workflow = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=user,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="1",
            academic_year="2025-26",
            workflow=workflow,
            created_by=user,
        )
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        offering.hou_signature_image.save(
            "hou.png",
            SimpleUploadedFile("hou.png", png, content_type="image/png"),
            save=True,
        )
        tpl = MagicMock()
        ctx = _attach_signature_images(tpl, {}, offering)
        self.assertNotEqual(ctx.get("hou_signature_image"), "")


class CGASMRDocx2ExportTests(TestCase):
    """CGA-SMR-DOCX-2: full student marks table + component averages chart placeholders."""

    def setUp(self):
        self.user = User.objects.create_user(username="smr_docx2", password="pass12345")

    def _offering(self, *, course_type: int) -> FinalResultsOffering:
        course = Course.objects.create(
            code=f"EGCO{5100 + course_type + FinalResultsOffering.objects.count()}",
            title="SMR DOCX Course",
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

    def _seed_ready_marks(self, offering: FinalResultsOffering) -> None:
        first = offering.roster_entries.get(student_number="99S92001")
        second = offering.roster_entries.get(student_number="12S21109")
        first_theory = FinalResultsTheoryMark.objects.get(roster_entry=first)
        first_theory.test1_mark = Decimal("15")
        first_theory.mid_mark = Decimal("20")
        first_theory.test2_mark = Decimal("15")
        first_theory.final_exam_mark = Decimal("45")
        first_theory.save()
        second_theory = FinalResultsTheoryMark.objects.get(roster_entry=second)
        second_theory.test1_mark = Decimal("10")
        second_theory.mid_mark = Decimal("10")
        second_theory.test2_mark = Decimal("10")
        second_theory.final_exam_mark = Decimal("20")
        second_theory.save()

    def _fill_all_lab_marks(self, offering: FinalResultsOffering) -> None:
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

    def _minimal_template_path(
        self,
        tmp_dir: str,
        *,
        table: bool,
        chart: bool,
        grade_chart: bool = True,
    ) -> Path:
        if Document is None:
            self.skipTest("python-docx not installed")

        doc = Document()
        doc.add_paragraph("Course {{ course_code }} — {{ course_title }}")
        if table:
            doc.add_paragraph("{{p smr_student_marks_table}}")
        if chart:
            doc.add_paragraph("{{ smr_component_averages_chart }}")
        if grade_chart:
            doc.add_paragraph("{{ grade_distribution_chart }}")
        path = Path(tmp_dir) / "smr_docx2_minimal.docx"
        doc.save(path)
        return path

    def test_docx_context_includes_smr_placeholders(self):
        offering = self._offering(course_type=4)
        self._seed_ready_marks(offering)
        ctx = build_student_marks_report_context(offering)["docx"]
        self.assertIn("smr_student_marks_rows", ctx)
        self.assertEqual(ctx["smr_student_marks_table"], SMR_STUDENT_MARKS_TABLE_MARKER)
        self.assertIn("smr_component_averages_chart_data", ctx)
        self.assertEqual(ctx["smr_component_averages_chart"], "")
        self.assertEqual(len(ctx["smr_student_marks_rows"]), 2)

    def test_smr_student_marks_docx_rows_use_dashes_for_incomplete_totals(self):
        offering = self._offering(course_type=2)
        theory = FinalResultsTheoryMark.objects.get(
            roster_entry=offering.roster_entries.get(student_number="99S92001")
        )
        theory.test1_mark = Decimal("8")
        theory.final_exam_mark = Decimal("18")
        theory.save()

        rows = build_smr_student_marks_docx_rows(offering)
        self.assertEqual(len(rows), 2)
        incomplete = rows[0]
        self.assertEqual(incomplete["total"], "—")
        self.assertEqual(incomplete["grade"], "—")
        self.assertEqual(incomplete["lab_total"], "—")

    def test_render_with_smr_student_marks_table_placeholder(self):
        if Document is None:
            self.skipTest("python-docx not installed")

        offering = self._offering(course_type=4)
        self._seed_ready_marks(offering)
        self._fill_all_lab_marks(offering)
        ctx = build_student_marks_report_context(offering)["docx"]

        with tempfile.TemporaryDirectory() as tmp_dir:
            template_path = self._minimal_template_path(tmp_dir, table=True, chart=False)
            body = render_student_marks_report_docx(
                template_path=template_path,
                context=ctx,
                offering=offering,
            )
            doc = Document(io.BytesIO(body))
            self.assertEqual(len(doc.tables), 1)
            headers = [cell.text for cell in doc.tables[0].rows[0].cells]
            self.assertEqual(list(SMR_STUDENT_MARKS_TABLE_HEADERS), headers)
            name_col_width = doc.tables[0].columns[3].cells[0].width
            self.assertGreaterEqual(int(name_col_width), int(SMR_STUDENT_MARKS_COLUMN_WIDTHS_DXA[3] * 0.9))
            self.assertIn(offering.course.code, doc.paragraphs[0].text)
            self.assertIn("95.00", doc.tables[0].rows[1].cells[8].text)
            xml = zipfile.ZipFile(io.BytesIO(body)).read("word/document.xml").decode("utf-8")
            self.assertNotIn(SMR_STUDENT_MARKS_TABLE_MARKER, xml)
            self.assertIn(f'w:fill="{SMR_STUDENT_MARKS_HEADER_FILL}"', xml)
            self.assertIn(f'w:fill="{SMR_STUDENT_MARKS_STRIPE_FILL}"', xml)

    def test_render_with_smr_component_averages_chart_placeholder(self):
        offering = self._offering(course_type=4)
        self._seed_ready_marks(offering)
        self._fill_all_lab_marks(offering)
        ctx = build_student_marks_report_context(offering)["docx"]
        chart_data = ctx["smr_component_averages_chart_data"]
        self.assertTrue(chart_data.get("has_data"))

        with tempfile.TemporaryDirectory() as tmp_dir:
            template_path = self._minimal_template_path(tmp_dir, table=False, chart=True)
            body = render_student_marks_report_docx(
                template_path=template_path,
                context=ctx,
                offering=offering,
            )
            zf = zipfile.ZipFile(io.BytesIO(body))
            media = [n for n in zf.namelist() if n.startswith("word/media/")]
            self.assertGreaterEqual(len(media), 1)
            xml = zf.read("word/document.xml").decode("utf-8")
            self.assertIn("w:drawing", xml)

    def test_component_averages_chart_skips_safely_without_data(self):
        offering = self._offering(course_type=4)
        ctx = build_student_marks_report_context(offering)["docx"]
        chart_data = ctx["smr_component_averages_chart_data"]
        self.assertFalse(chart_data.get("has_data"))

        with tempfile.TemporaryDirectory() as tmp_dir:
            template_path = self._minimal_template_path(
                tmp_dir,
                table=False,
                chart=True,
                grade_chart=False,
            )
            body = render_student_marks_report_docx(
                template_path=template_path,
                context=ctx,
                offering=offering,
            )
            zf = zipfile.ZipFile(io.BytesIO(body))
            media = [n for n in zf.namelist() if n.startswith("word/media/")]
            self.assertEqual(len(media), 0)

    def test_grade_distribution_chart_and_scalar_placeholders_still_render(self):
        offering = self._offering(course_type=4)
        self._seed_ready_marks(offering)
        ctx = build_student_marks_report_context(offering)["docx"]
        self.assertEqual(ctx["course_code"], offering.course.code)
        self.assertEqual(ctx["course_title"], offering.course.title)
        self.assertNotEqual(ctx.get("grade_count_a"), ctx.get("grade_count_d_plus"))

        with tempfile.TemporaryDirectory() as tmp_dir:
            template_path = self._minimal_template_path(tmp_dir, table=False, chart=False)
            body = render_student_marks_report_docx(
                template_path=template_path,
                context=ctx,
                offering=offering,
            )
            zf = zipfile.ZipFile(io.BytesIO(body))
            media = [n for n in zf.namelist() if n.startswith("word/media/")]
            self.assertGreaterEqual(len(media), 1)
            doc = Document(io.BytesIO(body))
            self.assertIn(offering.course.code, doc.paragraphs[0].text)
