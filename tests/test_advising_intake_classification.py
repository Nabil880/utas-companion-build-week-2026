from io import BytesIO
import zipfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.intake_services import normalize_dept_sem_label, resolve_intake_classification
from apps.advising.models import AdvisingStudentProfile
from apps.advising.services import _build_dept_sem_map_from_roster_text, _dept_sem_from_parts, import_transcript_zip


User = get_user_model()


def _pdf_bytes(lines):
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    y = 800
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 18
    pdf.save()
    return buffer.getvalue()


def _zip_upload(files):
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, payload in files.items():
            zf.writestr(name, payload)
    return SimpleUploadedFile("transcripts.zip", buffer.getvalue(), content_type="application/zip")


def _my_advisee_report_html_bytes(student_ids: list[str], *, dept_sem_label: str = "2025 Fall") -> bytes:
    lines = ["<html><body>", "My Advisee Report", "cols..."]
    for sid in student_ids:
        lines.append(f"{sid} Student {dept_sem_label} 2 2 3.0 3.0 3.0 80 6.5 Male STD")
    lines.append("</body></html>")
    return "\n".join(lines).encode("utf-8")


def _sparse_my_advisee_html_bytes(student_ids: list[str]) -> bytes:
    """IDs only (still matches My Advisee report) so Dept Sem is not pulled from this file."""
    lines = ["<html><body>", "My Advisee Report"]
    for sid in student_ids:
        lines.append(sid)
    lines.append("</body></html>")
    return "\n".join(lines).encode("utf-8")


class AdvisingIntakeClassificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_INTAKE", name="Lecturer")
        cls.staff = User.objects.create_user(
            username="advisor_intake",
            email="intake@example.com",
            password="advising-pass",
        )
        StaffProfile.objects.create(
            user=cls.staff,
            name="Advisor Intake",
            email=cls.staff.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )

    def _login(self):
        self.client.login(username="advisor_intake", password="advising-pass")

    def test_dept_sem_map_handles_split_pdf_lines(self):
        text = (
            "My Advisee Report\n"
            "12J5001\n"
            "LONG NAME HERE\n"
            "2024 Spring\n"
            "other columns…"
        )
        m = _build_dept_sem_map_from_roster_text(text)
        self.assertEqual(m.get("12J5001"), "2024 Spring")

    def test_dept_sem_pairs_year_above_row_with_season_below(self):
        """Like Oracle BI PDFs: year on email line, season after the second ID line."""
        back = "DEMO NAME 99S90020@example. 2020\n"
        fwd = (
            " 99S90020 ArabicName Male STD 90000106 Electrical & 5 5 2.01 2.62 2.71 71 Bachelor\n"
            "DEMO STUDENT ORION example.org Summer\n"
            "junk 2022 Fall other student row far away"
        )
        self.assertEqual(_dept_sem_from_parts(back, fwd), "2020 Summer")

    def test_dept_sem_normalization_handles_expected_variants(self):
        self.assertEqual(normalize_dept_sem_label("2023 fall"), "2023 Fall")
        self.assertEqual(normalize_dept_sem_label("Fall 2023"), "2023 Fall")
        self.assertEqual(normalize_dept_sem_label("2023-Fall"), "2023 Fall")
        self.assertEqual(normalize_dept_sem_label("  2025   Spring "), "2025 Spring")

    def test_lookup_classifies_old_when_semester_number_is_58_or_below(self):
        result = resolve_intake_classification("2021 Summer")
        self.assertEqual(result.normalized_term_label, "2021 Summer")
        self.assertEqual(result.semester_number, 55)
        self.assertEqual(result.intake_regime, "OLD")
        self.assertEqual(result.basis, "DEPT_SEM_THRESHOLD")
        self.assertEqual(result.warning, "")

    def test_lookup_classifies_new_when_semester_number_is_59_or_above(self):
        result = resolve_intake_classification("Fall 2022")
        self.assertEqual(result.normalized_term_label, "2022 Fall")
        self.assertEqual(result.semester_number, 59)
        self.assertEqual(result.intake_regime, "NEW")
        self.assertEqual(result.warning, "")

    def test_invalid_mapping_returns_warning_without_unknown_regime(self):
        result = resolve_intake_classification("2099 Winter")
        self.assertEqual(result.intake_regime, "")
        self.assertIsNone(result.semester_number)
        self.assertIn("could not be normalized", result.warning)

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_transcript_import_preserves_and_classifies_existing_dept_sem(self, mock_enqueue):
        AdvisingStudentProfile.objects.create(
            advisor=self.staff,
            student_id="12J3001",
            student_name="Existing Student",
            intake_semester="Fall 2023",
        )
        import_transcript_zip(
            uploaded_file=_zip_upload(
                {
                    "my_advisee_report.html": _my_advisee_report_html_bytes(["12J3001"], dept_sem_label="2023 Fall"),
                    "student.pdf": _pdf_bytes(
                        [
                            "Student ID: 12J3001",
                            "Student Name: Existing Student",
                            "CGPA: 2.80",
                            "Semester GPA: 3.00",
                            "Level: Diploma",
                            "Semester : 2023 Fall",
                        ]
                    ),
                }
            ),
            user=self.staff,
        )

        profile = AdvisingStudentProfile.objects.get(advisor=self.staff, student_id="12J3001")
        self.assertEqual(profile.dept_entry_term_label, "2023 Fall")
        self.assertEqual(profile.dept_entry_sem_number, 62)
        self.assertEqual(profile.intake_regime, "NEW")
        self.assertEqual(profile.intake_classification_basis, "DEPT_SEM_THRESHOLD")

    @override_settings(ADVISING_IMPORT_VALIDATE_LATEST_SEMESTER=False)
    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_transcript_import_records_warning_when_existing_dept_sem_is_invalid(self, mock_enqueue):
        batch = import_transcript_zip(
            uploaded_file=_zip_upload(
                {
                    "my_advisee_report.html": _sparse_my_advisee_html_bytes(["12J3002"]),
                    "student.pdf": _pdf_bytes(
                        [
                            "Student ID: 12J3002",
                            "Student Name: Warning Student",
                            "CGPA: 2.50",
                            "Semester GPA: 2.70",
                            "Level: Diploma",
                        ]
                    ),
                }
            ),
            user=self.staff,
        )
        profile = AdvisingStudentProfile.objects.get(advisor=self.staff, student_id="12J3002")
        profile.intake_semester = "Winter 2099"
        profile.save(update_fields=["intake_semester", "updated_at"])

        batch = import_transcript_zip(
            uploaded_file=_zip_upload(
                {
                    "my_advisee_report.html": _sparse_my_advisee_html_bytes(["12J3002"]),
                    "student.pdf": _pdf_bytes(
                        [
                            "Student ID: 12J3002",
                            "Student Name: Warning Student",
                            "CGPA: 2.55",
                            "Semester GPA: 2.75",
                            "Level: Diploma",
                        ]
                    ),
                }
            ),
            user=self.staff,
        )

        profile.refresh_from_db()
        self.assertEqual(profile.intake_regime, "")
        self.assertIn("intake_classification_warning", profile.source_freshness_json)
        self.assertTrue(any("could not be normalized" in warning for warning in batch.summary_json["warnings"]))

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_import_merges_dept_sem_from_my_advisee_pdf_in_zip(self, mock_enqueue):
        roster_pdf = _pdf_bytes(
            [
                "My Advisee Report",
                "99J90014 Roster Mapped Student 2023 Fall",
            ]
        )
        transcript_pdf = _pdf_bytes(
            [
                "Student ID: 99J90014",
                "Student Name: Roster Mapped Student",
                "CGPA: 2.50",
                "Semester GPA: 2.60",
                "Level: Diploma",
                "Semester : 2023 Fall",
            ]
        )
        import_transcript_zip(
            uploaded_file=_zip_upload({"roster.pdf": roster_pdf, "t_99J90014.pdf": transcript_pdf}),
            user=self.staff,
        )
        profile = AdvisingStudentProfile.objects.get(advisor=self.staff, student_id="99J90014")
        self.assertEqual(profile.dept_entry_term_label, "2023 Fall")
        self.assertEqual(profile.intake_regime, "NEW")

    def test_student_card_renders_old_new_badge_without_unknown(self):
        old_profile = AdvisingStudentProfile.objects.create(
            advisor=self.staff,
            student_id="12J4001",
            student_name="Old Badge Student",
            intake_regime="OLD",
        )
        new_profile = AdvisingStudentProfile.objects.create(
            advisor=self.staff,
            student_id="12J4002",
            student_name="New Badge Student",
            intake_regime="NEW",
        )
        AdvisingStudentProfile.objects.create(
            advisor=self.staff,
            student_id="12J4003",
            student_name="No Badge Student",
        )

        self._login()
        response = self.client.get(reverse("advising_list"))

        self.assertContains(response, "Old Badge Student")
        self.assertContains(response, "New Badge Student")
        self.assertContains(response, ">Old<", html=False)
        self.assertContains(response, ">New<", html=False)
        self.assertNotContains(response, "Unknown")
        self.assertIn(old_profile, response.context["students"])
        self.assertIn(new_profile, response.context["students"])
