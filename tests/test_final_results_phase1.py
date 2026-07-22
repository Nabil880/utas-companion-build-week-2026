"""
Phase 1: Final Results offering + Class Absent Percentage PDF import (preview/confirm).
"""

import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from apps.accounts.utas_branches import UtasBranch
from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.absent_percentage_pdf import parse_class_absent_percentage_pdf
from apps.final_results.models import (
    FinalResultsImport,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsTheoryMark,
)
from apps.final_results.views import ROSTER_COURSE_MISMATCH_MESSAGE, ROSTER_UPLOAD_CLOSED_MARKS_MESSAGE
from apps.workflows.models import WorkflowInstance

User = get_user_model()


def _build_absent_percentage_pdf(
    *,
    course_code: str = "EGCO3110",
    course_title: str = "Software Engineering",
    lecturer: str = "Dr. Example",
    section: str = "1",
    student_rows: list[tuple[str, str, str]],
) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    text = c.beginText(40, 750)
    text.textLine(f"Course Code: {course_code}")
    text.textLine(f"Course Title: {course_title}")
    text.textLine(f"Lecturer: {lecturer}")
    text.textLine(f"Section: {section}")
    text.textLine("")
    for sid, name, pct in student_rows:
        text.textLine(f"{sid} {name} {pct}%")
    c.drawText(text)
    c.save()
    return buf.getvalue()


class FinalResultsPhase1Tests(TestCase):
    def setUp(self):
        self.course = Course.objects.create(code="EGCO3110", title="Software Engineering")
        self.user = User.objects.create_user(username="fr_owner", password="pass12345")
        self.other = User.objects.create_user(username="fr_other", password="pass12345")
        self.approved_cdp = CDPDocument.objects.create(
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Fall",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            owner=self.user,
            data={},
        )

    def _create_offering(self, user=None):
        user = user or self.user
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={"course_code": self.course.code, "semester": "Fall", "academic_year": "2025-26"},
            created_by=user,
        )
        return FinalResultsOffering.objects.create(
            course=self.course,
            semester="Fall",
            academic_year="2025-26",
            workflow=wf,
            created_by=user,
        )

    def test_anonymous_blocked_from_module(self):
        for url_name, kwargs in [
            ("final_results_list", {}),
            ("final_results_offering_new", {}),
        ]:
            with self.subTest(url=url_name):
                url = reverse(url_name, kwargs=kwargs)
                r = self.client.get(url)
                self.assertEqual(r.status_code, 302)
                self.assertIn("/accounts/login/", r.url)

    def test_authenticated_user_can_access_list_and_new(self):
        self.client.login(username="fr_owner", password="pass12345")
        r = self.client.get(reverse("final_results_list"))
        self.assertEqual(r.status_code, 200)
        r = self.client.get(reverse("final_results_offering_new"))
        self.assertEqual(r.status_code, 200)

    def test_non_owner_does_not_see_other_users_offering_in_list(self):
        self._create_offering(user=self.user)
        self.client.login(username="fr_other", password="pass12345")
        response = self.client.get(reverse("final_results_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.course.code)

    def test_non_owner_cannot_open_offering_detail(self):
        offering = self._create_offering(user=self.user)
        self.client.login(username="fr_other", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 403)

    def test_superuser_does_not_see_other_users_offering_in_list(self):
        offering = self._create_offering(user=self.user)
        admin = User.objects.create_superuser(username="fr_admin_list", email="a2@a.com", password="pass12345")
        self.client.login(username="fr_admin_list", password="pass12345")
        response = self.client.get(reverse("final_results_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, offering.course.code)

    def test_superuser_cannot_open_other_users_offering_detail(self):
        offering = self._create_offering(user=self.user)
        admin = User.objects.create_superuser(username="fr_admin_detail", email="a3@a.com", password="pass12345")
        self.client.login(username="fr_admin_detail", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 403)

    def test_dashboard_card_links_to_final_results(self):
        self.client.login(username="fr_owner", password="pass12345")
        r = self.client.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, reverse("final_results_list"))

    def test_offering_can_be_created_from_approved_cdp(self):
        self.client.login(username="fr_owner", password="pass12345")
        r = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.approved_cdp.pk},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(FinalResultsOffering.objects.count(), 1)
        o = FinalResultsOffering.objects.get()
        self.assertEqual(o.course_id, self.course.pk)
        self.assertEqual(o.semester, "Fall")
        self.assertEqual(o.academic_year, "2025-26")
        self.assertEqual(o.workflow.workflow_type, "FINAL_RESULTS")

    def test_superuser_can_create_from_catalog_with_term_fields(self):
        admin = User.objects.create_superuser(username="fr_admin", email="a@a.com", password="pass12345")
        self.client.login(username="fr_admin", password="pass12345")
        r = self.client.post(
            reverse("final_results_offering_new"),
            {
                "course": self.course.pk,
                "semester": "Spring",
                "academic_year": "2026-27",
                "branch": UtasBranch.MUSCAT,
            },
        )
        self.assertEqual(r.status_code, 302)
        o = FinalResultsOffering.objects.get(
            course=self.course,
            semester="Spring",
            academic_year="2026-27",
            branch=UtasBranch.MUSCAT,
        )
        self.assertEqual(o.created_by_id, admin.id)

    def test_upload_creates_artifact_and_import_parsed(self):
        self.client.login(username="fr_owner", password="pass12345")
        offering = self._create_offering()
        pdf_bytes = _build_absent_percentage_pdf(
            student_rows=[
                ("12345678", "Ali Ahmed", "5.5"),
                ("87654321", "Sara Said", "10"),
            ],
        )
        up = SimpleUploadedFile("absent.pdf", pdf_bytes, content_type="application/pdf")
        r = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": up},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Artifact.objects.filter(artifact_type="FINAL_RESULTS_CANONICAL_ABSENT_PDF").count(), 1)
        imp = FinalResultsImport.objects.get()
        self.assertEqual(imp.status, FinalResultsImport.STATUS_PARSED)
        self.assertEqual(len(imp.parsed_rows_json), 2)

    def test_preview_and_confirm_creates_roster(self):
        self.client.login(username="fr_owner", password="pass12345")
        offering = self._create_offering()
        pdf_bytes = _build_absent_percentage_pdf(
            student_rows=[("11111111", "One Student", "2")],
        )
        self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("a.pdf", pdf_bytes, content_type="application/pdf")},
        )
        imp = FinalResultsImport.objects.get()
        r_prev = self.client.get(reverse("final_results_import_preview", kwargs={"import_pk": imp.pk}))
        self.assertEqual(r_prev.status_code, 200)
        self.assertContains(r_prev, "11111111")
        r_conf = self.client.post(reverse("final_results_import_confirm", kwargs={"import_pk": imp.pk}))
        self.assertEqual(r_conf.status_code, 302)
        self.assertEqual(FinalResultsRosterEntry.objects.filter(offering=offering).count(), 1)
        entry = FinalResultsRosterEntry.objects.get()
        self.assertEqual(entry.student_number, "11111111")
        self.assertEqual(entry.absent_percentage, Decimal("2"))

    def test_new_offering_detail_shows_roster_upload_before_confirmation(self):
        offering = self._create_offering()
        self.client.login(username="fr_owner", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Upload student list")
        self.assertNotContains(response, "Upload and parse")
        self.assertNotContains(response, "Authoritative roster")

    def test_updated_upload_allowed_after_roster_confirm_before_marks(self):
        self.client.login(username="fr_owner", password="pass12345")
        offering = self._create_offering()
        first_pdf = _build_absent_percentage_pdf(student_rows=[("22222222", "A", "1")])
        self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("x.pdf", first_pdf, content_type="application/pdf")},
        )
        imp = FinalResultsImport.objects.order_by("-id").first()
        self.assertEqual(imp.status, FinalResultsImport.STATUS_PARSED)
        self.client.post(reverse("final_results_import_confirm", kwargs={"import_pk": imp.pk}))
        offering.refresh_from_db()
        self.assertEqual(offering.status, FinalResultsOffering.STATUS_ROSTER_READY)

        second_pdf = _build_absent_percentage_pdf(student_rows=[("33333333", "B", "3")])
        response = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("y.pdf", second_pdf, content_type="application/pdf")},
        )
        self.assertEqual(response.status_code, 302)
        imp2 = FinalResultsImport.objects.order_by("-id").first()
        self.assertNotEqual(imp2.pk, imp.pk)
        self.client.post(reverse("final_results_import_confirm", kwargs={"import_pk": imp2.pk}))
        self.assertEqual(FinalResultsRosterEntry.objects.filter(offering=offering).count(), 1)
        self.assertEqual(
            FinalResultsRosterEntry.objects.get(offering=offering).student_number,
            "33333333",
        )
        detail_response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(detail_response, "Upload updated student list")

    def test_upload_blocked_after_marks_entered(self):
        self.client.login(username="fr_owner", password="pass12345")
        offering = self._create_offering()
        pdf_bytes = _build_absent_percentage_pdf(student_rows=[("44444444", "C", "2")])
        self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("a.pdf", pdf_bytes, content_type="application/pdf")},
        )
        imp = FinalResultsImport.objects.get()
        self.client.post(reverse("final_results_import_confirm", kwargs={"import_pk": imp.pk}))
        roster = FinalResultsRosterEntry.objects.get(offering=offering)
        theory_mark = FinalResultsTheoryMark.objects.get(roster_entry=roster)
        theory_mark.mid_mark = Decimal("10")
        theory_mark.save(update_fields=["mid_mark"])

        response = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("b.pdf", pdf_bytes, content_type="application/pdf")},
        )
        self.assertEqual(response.status_code, 302)
        detail = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(detail, ROSTER_UPLOAD_CLOSED_MARKS_MESSAGE)
        self.assertNotContains(detail, "Upload updated student list")

    def test_course_mismatch_preview_blocks_confirm_ui(self):
        self.client.login(username="fr_owner", password="pass12345")
        offering = self._create_offering()
        pdf_bytes = _build_absent_percentage_pdf(
            course_code="WRONG9999",
            course_title="Different Course",
            student_rows=[("55555555", "Mismatch Student", "1")],
        )
        self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("bad-course.pdf", pdf_bytes, content_type="application/pdf")},
        )
        imp = FinalResultsImport.objects.get()
        preview = self.client.get(reverse("final_results_import_preview", kwargs={"import_pk": imp.pk}))
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, "Review uploaded student list")
        self.assertContains(preview, "Students found in uploaded list")
        self.assertContains(preview, ROSTER_COURSE_MISMATCH_MESSAGE)
        self.assertNotContains(preview, "Confirm student list")

    def test_course_mismatch_post_confirm_blocked(self):
        self.client.login(username="fr_owner", password="pass12345")
        offering = self._create_offering()
        pdf_bytes = _build_absent_percentage_pdf(
            course_code="WRONG9999",
            student_rows=[("66666666", "X", "1")],
        )
        self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("bad-course.pdf", pdf_bytes, content_type="application/pdf")},
        )
        imp = FinalResultsImport.objects.get()
        response = self.client.post(reverse("final_results_import_confirm", kwargs={"import_pk": imp.pk}))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(FinalResultsRosterEntry.objects.filter(offering=offering).count(), 0)
        imp.refresh_from_db()
        self.assertEqual(imp.status, FinalResultsImport.STATUS_PARSED)

    def test_staff_facing_roster_labels_on_preview_and_detail(self):
        self.client.login(username="fr_owner", password="pass12345")
        offering = self._create_offering()
        detail = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(detail, "Upload student list")
        self.assertNotContains(detail, "canonical")
        self.assertNotContains(detail, "parsed")

        pdf_bytes = _build_absent_percentage_pdf(student_rows=[("77777777", "Y", "1")])
        self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("ok.pdf", pdf_bytes, content_type="application/pdf")},
        )
        imp = FinalResultsImport.objects.get()
        preview = self.client.get(reverse("final_results_import_preview", kwargs={"import_pk": imp.pk}))
        self.assertContains(preview, "Review uploaded student list")
        self.assertContains(preview, "Students found in uploaded list")
        self.assertContains(preview, "Confirm student list")
        self.assertNotContains(preview, "canonical")
        self.assertNotContains(preview, "parsed")

    def test_non_owner_cannot_upload(self):
        self.client.login(username="fr_other", password="pass12345")
        offering = self._create_offering(user=self.user)
        pdf_bytes = _build_absent_percentage_pdf(student_rows=[("11111111", "X", "1")])
        r = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("a.pdf", pdf_bytes, content_type="application/pdf")},
        )
        self.assertEqual(r.status_code, 403)

    def test_non_owner_cannot_preview_or_confirm(self):
        self.client.login(username="fr_owner", password="pass12345")
        offering = self._create_offering()
        pdf_bytes = _build_absent_percentage_pdf(student_rows=[("11111111", "X", "1")])
        self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("a.pdf", pdf_bytes, content_type="application/pdf")},
        )
        imp = FinalResultsImport.objects.get()
        self.client.logout()
        self.client.login(username="fr_other", password="pass12345")
        self.assertEqual(
            self.client.get(reverse("final_results_import_preview", kwargs={"import_pk": imp.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse("final_results_import_confirm", kwargs={"import_pk": imp.pk})).status_code,
            403,
        )

    def test_parse_failure_creates_failed_import(self):
        self.client.login(username="fr_owner", password="pass12345")
        offering = self._create_offering()
        r = self.client.post(
            reverse("final_results_roster_upload", kwargs={"pk": offering.pk}),
            {"pdf_file": SimpleUploadedFile("bad.pdf", b"not a pdf", content_type="application/pdf")},
        )
        self.assertEqual(r.status_code, 302)
        imp = FinalResultsImport.objects.get()
        self.assertEqual(imp.status, FinalResultsImport.STATUS_FAILED)
        self.assertEqual(imp.parsed_rows_json, [])

    def test_parser_extracts_expected_fields(self):
        pdf_bytes = _build_absent_percentage_pdf(
            course_code="MATH1001",
            course_title="Calculus",
            lecturer="Dr. Z",
            section="2",
            student_rows=[("99999999", "Test User", "4.25")],
        )
        out = parse_class_absent_percentage_pdf(pdf_bytes)
        self.assertEqual(out["summary"]["course_code"], "MATH1001")
        self.assertIn("Calculus", out["summary"]["course_title"])
        self.assertIn("Z", out["summary"]["lecturer_name"])
        row = out["rows"][0]
        self.assertEqual(row["student_number"], "99999999")
        self.assertEqual(row["absent_percentage"], "4.25")

    def test_utas_classlist_pdf_parses_alphanumeric_ids_and_sections(self):
        """Muscat branch PDF: Sno + Student No (e.g. 99S92001) + wrapped names + Section No."""
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=letter)
        text = c.beginText(40, 750)
        lines = [
            "Absent Percentage Based On Classlist",
            "Lecturer Name : 100001 - DEMO FACULTY",
            "Course Name :EGCO3120 -DATABASE MANAGEMENT SYSTEMS",
            "Section No :1",
            "Sno Student No Student Name Gender",
            # Collapsed first line (extract_text often yields this shape):
            "1 99S92001 DEMO STUDENT ALPHA Male Advanced Computer 90000000 6.67",
            # Surname/tribe often appears on next line with 'Diploma' after it:
            "FAMILY ONE Diploma Engineering",
            "2 99J92002 DEMO STUDENT BETA",
            "Male 6.67",
            "Section No :2",
            "1 99S90008 DEMO STUDENT GAMMA",
            "Male 4.00",
            # Some student numbers have a 3-digit prefix before the letter (e.g. 112S...):
            "2 99S90001 DEMO STUDENT DELTA FAMILY Female Advanced Diploma",
            "TWO Diploma Engineering",
        ]
        for ln in lines:
            text.textLine(ln)
        c.drawText(text)
        c.save()
        out = parse_class_absent_percentage_pdf(buf.getvalue())
        self.assertEqual(out["summary"].get("parser_format"), "UTAS_CLASSLIST")
        self.assertEqual(out["summary"]["course_code"], "EGCO3120")
        self.assertIn("DATABASE", out["summary"]["course_title"].upper())
        by_id = {r["student_number"]: r for r in out["rows"]}
        self.assertEqual(by_id["99S92001"]["section_number"], "1")
        self.assertEqual(by_id["99S92001"]["student_name"], "DEMO STUDENT ALPHA FAMILY ONE")
        self.assertEqual(by_id["99S90008"]["section_number"], "2")
        self.assertEqual(by_id["99S90001"]["student_name"], "DEMO STUDENT DELTA FAMILY TWO")


class FinalResultsParserFailureTests(TestCase):
    def test_no_extractable_text_raises(self):
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=letter)
        c.showPage()
        c.save()
        pdf_bytes = buf.getvalue()
        with self.assertRaises(ValueError) as ctx:
            parse_class_absent_percentage_pdf(pdf_bytes)
        self.assertIn("extractable text", str(ctx.exception).lower())
