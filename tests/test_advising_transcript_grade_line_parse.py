"""
Transcript PDF text line formats: standard, compact (missing title), and title+grade without credit column.
"""

from django.test import SimpleTestCase, TestCase
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from reportlab.pdfgen import canvas
from io import BytesIO

from apps.accounts.models import Role, StaffProfile
from apps.advising.evaluation_resolvers import _extract_course_attempts_from_text
from apps.advising.models import AdvisingStudentProfile
from apps.artifacts.models import Artifact

User = get_user_model()


class TranscriptLineFormatTests(SimpleTestCase):
    def test_standard_row_with_title_credits_grade(self):
        text = "Semester : 2025 Fall\nEGCO3110 ADVANCED COMPUTER NETWORKS 3 B+ 3.3 P\n"
        rows = _extract_course_attempts_from_text(text)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].course_code, "EGCO3110")
        self.assertIn("NETWORKS", rows[0].course_title)
        self.assertTrue(rows[0].passed)

    def test_compact_row_missing_title_egco3130(self):
        text = "Semester : 2025 Fall\nEGCO3130 3 C 2 P\n"
        rows = _extract_course_attempts_from_text(text)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].course_code, "EGCO3130")
        self.assertEqual(str(rows[0].credit_hours), "3")
        self.assertEqual(rows[0].grade, "C")
        self.assertTrue(rows[0].passed)

    def test_title_with_ll_suffix_before_grade_egco3240(self):
        text = "Semester : 2025 Fall\nEGCO3240 ADVANCED DIPLOMA PROJECT LL3 B+ 3.3 P\n"
        rows = _extract_course_attempts_from_text(text)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].course_code, "EGCO3240")
        self.assertIn("DIPLOMA PROJECT", rows[0].course_title)
        self.assertEqual(rows[0].grade, "B+")
        self.assertTrue(rows[0].passed)


def _pdf_bytes(lines: list[str]) -> bytes:
    buf = BytesIO()
    pdf = canvas.Canvas(buf)
    y = 800
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 14
    pdf.save()
    return buf.getvalue()


class TranscriptPdfExtractIntegrationTests(TestCase):
    """End-to-end text extraction + parse (mirrors advising profile path)."""

    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_TXPARSE", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(username="txparse_adv", email="txparse@test.invalid", password="x")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Tx Parse",
            email=cls.advisor.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )

    def test_pdf_roundtrip_extracts_compact_and_ll_lines(self):
        from apps.advising.services import _extract_pdf_text

        lines = [
            "Student No : X1 Department : Engineering",
            "Semester : 2025 Fall",
            "EGCO3130 3 C 2 P",
            "EGCO3240 ADVANCED DIPLOMA PROJECT LL3 B+ 3.3 P",
        ]
        art = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor,
            file=ContentFile(_pdf_bytes(lines), name="t.pdf"),
            original_name="t.pdf",
            metadata={"student_id": "X1"},
        )
        art.file.open("rb")
        text = _extract_pdf_text(art.file.read())
        art.file.close()
        attempts = _extract_course_attempts_from_text(text)
        codes = [a.course_code for a in attempts]
        self.assertIn("EGCO3130", codes)
        self.assertIn("EGCO3240", codes)
        self.assertTrue(any(a.passed and a.course_code == "EGCO3130" for a in attempts))
        self.assertTrue(any(a.passed and a.course_code == "EGCO3240" for a in attempts))
