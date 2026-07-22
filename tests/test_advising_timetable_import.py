"""Phase 2: timetable PDF detection, parsing, and persistence in transcript ZIP import."""

from io import BytesIO
import zipfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.models import AdvisingStudentProfile, StudentCurrentRegistration
from apps.advising.services import import_transcript_zip
from apps.advising.timetable_import import (
    TimetableParsedCourse,
    collapse_registration_courses,
    looks_like_timetable_pdf,
    merge_current_registration_row_dicts,
    parse_timetable_pdf_text,
)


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


def _my_advisee_report_html_bytes(student_ids: list[str]) -> bytes:
    lines = [
        "<html><body>",
        "My Advisee Report",
        "Student No Dept Sem Advised Registered SemGPA AcuGPA LvlGPA FDL4 IELTS",
    ]
    for sid in student_ids:
        lines.append(f"{sid} Example Student 2025 Fall 2 2 3.0 3.0 3.0 80 6.5 Male STD")
    lines.append("</body></html>")
    return "\n".join(lines).encode("utf-8")


def _transcript_core(student_id: str = "99J90018"):
    return [
        f"Student ID: {student_id}",
        "Student Name: Test Student",
        "CGPA: 2.78",
        "Semester GPA: 3.10",
        "Level: Diploma Second Year",
        "Semester : 2025 Fall",
    ]


def _timetable_lines(student_id: str = "99J90018"):
    return [
        "Student Class Timetable",
        f"Student Number: {student_id}",
        "Semester: 2026 Spring",
        "EGCO3110 ADVANCED COMPUTER NETWORKS Section 01",
        "MATH3120 ENGINEERING MATHEMATICS Section 02",
    ]


class AdvisingTimetableImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_TT", name="Lecturer")
        cls.advisor = User.objects.create_user(
            username="advisor_tt",
            email="tt@example.com",
            password="advising-pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Advisor TT",
            email=cls.advisor.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_timetable_zip_import_merges_theory_and_practical_lines(self, _mock_enqueue):
        """Line-based timetable: practical + theory for the same code → one StudentCurrentRegistration row."""
        lines = [
            "Student Class Timetable",
            "Student Number: 99J90018",
            "Semester: 2026 Spring",
            "EGCO3110P ADVANCED LAB PRACTICAL Section 02",
            "EGCO3110 ADVANCED COMPUTER NETWORKS Section 01",
            "MATH3120 ENGINEERING MATHEMATICS Section 02",
        ]
        batch = import_transcript_zip(
            uploaded_file=_zip_upload(
                {
                    "roster.html": _my_advisee_report_html_bytes(["99J90018"]),
                    "tr.pdf": _pdf_bytes(_transcript_core("99J90018")),
                    "tt.pdf": _pdf_bytes(lines),
                }
            ),
            user=self.advisor,
        )
        self.assertEqual(batch.status, "IMPORTED")
        profile = AdvisingStudentProfile.objects.get(advisor=self.advisor, student_id="99J90018")
        rows = list(StudentCurrentRegistration.objects.filter(profile=profile).order_by("course_code"))
        self.assertEqual(len(rows), 2)
        codes = [r.course_code for r in rows]
        self.assertEqual(codes.count("EGCO3110"), 1)
        self.assertNotIn("EGCO3110P", codes)
        tt_row = next(r for r in rows if r.course_code == "EGCO3110")
        self.assertGreaterEqual(tt_row.session_slots, 1)

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_timetable_pdf_detected_and_courses_persisted(self, _mock_enqueue):
        batch = import_transcript_zip(
            uploaded_file=_zip_upload(
                {
                    "roster.html": _my_advisee_report_html_bytes(["99J90018"]),
                    "tr.pdf": _pdf_bytes(_transcript_core("99J90018")),
                    "tt.pdf": _pdf_bytes(_timetable_lines("99J90018")),
                }
            ),
            user=self.advisor,
        )
        tt = (batch.summary_json or {}).get("timetable") or {}
        self.assertGreaterEqual(int(tt.get("pdf_files_seen") or 0), 1)
        self.assertEqual(int(tt.get("profiles_updated") or 0), 1)
        profile = AdvisingStudentProfile.objects.get(advisor=self.advisor, student_id="99J90018")
        rows = list(StudentCurrentRegistration.objects.filter(profile=profile).order_by("course_code"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].course_code, "EGCO3110")
        self.assertIn("NETWORKS", rows[0].course_title.upper())
        self.assertEqual(rows[0].section, "01")
        self.assertEqual(rows[1].course_code, "MATH3120")
        self.assertEqual(rows[1].term_label, "2026 Spring")

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_timetable_skipped_when_student_not_on_roster(self, _mock_enqueue):
        batch = import_transcript_zip(
            uploaded_file=_zip_upload(
                {
                    "roster.html": _my_advisee_report_html_bytes(["99J90018"]),
                    "tr.pdf": _pdf_bytes(_transcript_core("99J90018")),
                    "off.pdf": _pdf_bytes(_timetable_lines("12J9999")),
                }
            ),
            user=self.advisor,
        )
        tt = (batch.summary_json or {}).get("timetable") or {}
        self.assertIn("not on My Advisee roster", " ".join(tt.get("skipped") or []))

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_timetable_skipped_when_no_profile_yet(self, _mock_enqueue):
        batch = import_transcript_zip(
            uploaded_file=_zip_upload(
                {
                    "roster.html": _my_advisee_report_html_bytes(["99J90018", "12J8888"]),
                    "tr.pdf": _pdf_bytes(_transcript_core("99J90018")),
                    "only_tt.pdf": _pdf_bytes(_timetable_lines("12J8888")),
                }
            ),
            user=self.advisor,
        )
        tt = (batch.summary_json or {}).get("timetable") or {}
        self.assertTrue(any("no advisee profile" in s for s in (tt.get("skipped") or [])))
        self.assertFalse(StudentCurrentRegistration.objects.filter(profile__student_id="12J8888").exists())

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_timetable_no_course_rows_skipped_gracefully(self, _mock_enqueue):
        batch = import_transcript_zip(
            uploaded_file=_zip_upload(
                {
                    "roster.html": _my_advisee_report_html_bytes(["99J90018"]),
                    "tr.pdf": _pdf_bytes(_transcript_core("99J90018")),
                    "99J90018_timetable.pdf": _pdf_bytes(
                        [
                            "Student Class Timetable",
                            "Student Number: 99J90018",
                            "Semester: 2026 Spring",
                        ]
                    ),
                }
            ),
            user=self.advisor,
        )
        tt = (batch.summary_json or {}).get("timetable") or {}
        self.assertTrue(any("no course rows" in s for s in (tt.get("skipped") or [])))

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_excel_timetable_filename_does_not_emit_spreadsheet_warning(self, _mock_enqueue):
        batch = import_transcript_zip(
            uploaded_file=_zip_upload(
                {
                    "roster.html": _my_advisee_report_html_bytes(["99J90018"]),
                    "tr.pdf": _pdf_bytes(_transcript_core("99J90018")),
                    "spring_timetable.xlsx": b"PK\x03\x04not-a-real-xlsx",
                }
            ),
            user=self.advisor,
        )
        joined = " ".join(batch.summary_json.get("warnings") or [])
        self.assertNotIn("Spreadsheet timetable", joined)

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_zip_without_timetable_regression(self, _mock_enqueue):
        batch = import_transcript_zip(
            uploaded_file=_zip_upload(
                {
                    "roster.html": _my_advisee_report_html_bytes(["99J90018"]),
                    "tr.pdf": _pdf_bytes(_transcript_core("99J90018")),
                }
            ),
            user=self.advisor,
        )
        self.assertEqual(batch.summary_json.get("imported"), 1)
        tt = (batch.summary_json or {}).get("timetable") or {}
        self.assertEqual(int(tt.get("pdf_files_seen") or 0), 0)
        self.assertEqual(int(tt.get("profiles_updated") or 0), 0)

    def test_parse_timetable_unit(self):
        text = "\n".join(_timetable_lines("99J90018"))
        r = parse_timetable_pdf_text(text, "tt.pdf")
        self.assertEqual(r.student_id, "99J90018")
        self.assertEqual(len(r.courses), 2)

    def test_looks_like_timetable_excludes_transcript(self):
        t = "Student Transcript\n99J90018\nClass timetable would be ignored"
        self.assertFalse(looks_like_timetable_pdf(text=t, filename="x.pdf"))

    def test_merge_registration_row_dicts_matches_collapse_behavior(self):
        merged = merge_current_registration_row_dicts(
            [
                {"course_code": "EGCO2120", "course_title": "DIGITAL LOGIC DESIGN", "section": "1", "session_slots": 1, "term_label": "2026 Spring"},
                {
                    "course_code": "EGCO2120P",
                    "course_title": "DIGITAL LOGIC DESIGN Practical",
                    "section": "2",
                    "session_slots": 1,
                    "term_label": "2026 Spring",
                },
            ]
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["course_code"], "EGCO2120")
        self.assertGreaterEqual(merged[0]["session_slots"], 2)

    def test_collapse_theory_and_practical_same_course(self):
        rows = [
            TimetableParsedCourse(code="EGCO2120", title="DIGITAL LOGIC DESIGN", section="1"),
            TimetableParsedCourse(code="EGCO2120P", title="DIGITAL LOGIC DESIGN Practical", section="2"),
        ]
        out = collapse_registration_courses(rows)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].code, "EGCO2120")
        self.assertEqual(out[0].session_slots, 2)
        self.assertIn("1", out[0].section)
        self.assertIn("2", out[0].section)

class AdvisingTimetableImportNoRosterRequiredTests(TestCase):
    """Timetable-only ZIP: no transcript PDFs → My Advisee roster not required."""

    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_TT2", name="Lecturer")
        cls.advisor = User.objects.create_user(
            username="advisor_tt2",
            email="tt2@example.com",
            password="advising-pass",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Advisor TT2",
            email=cls.advisor.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    @override_settings(ADVISING_IMPORT_REQUIRE_MY_ADVISEE_ROSTER=False)
    def test_timetable_applies_without_roster_when_profile_exists(self, _mock_enqueue):
        AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id="12J7001",
            student_name="Existing",
        )
        batch = import_transcript_zip(
            uploaded_file=_zip_upload({"solo_tt.pdf": _pdf_bytes(_timetable_lines("12J7001"))}),
            user=self.advisor,
        )
        self.assertEqual(batch.status, "IMPORTED")
        tt = (batch.summary_json or {}).get("timetable") or {}
        self.assertEqual(int(tt.get("profiles_updated") or 0), 1)
        self.assertEqual(StudentCurrentRegistration.objects.filter(profile__student_id="12J7001").count(), 2)
