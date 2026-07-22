import json
from io import BytesIO
import zipfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.models import AdvisingImportBatch, AdvisingStudentProfile
from apps.advising.services import (
    _extract_student_id_from_filename,
    analyze_student_profile,
    build_advising_ai_payload,
    extract_latest_semester_label,
    import_transcript_zip,
    parse_transcript_text,
)
from apps.advising.tasks import analyze_advising_profile_task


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


def _import_pdf_lines(core):
    """Append a recent semester line so ZIP import passes AcademicTermSequence freshness checks in tests."""
    return list(core) + ["Semester : 2025 Fall"]


def _my_advisee_report_html_bytes(student_ids: list[str]) -> bytes:
    """Minimal HTML export so _looks_like_advisee_roster is true and IDs are discoverable."""
    lines = [
        "<html><body>",
        "My Advisee Report",
        "Student No Dept Sem Advised Registered SemGPA AcuGPA LvlGPA FDL4 IELTS",
    ]
    for sid in student_ids:
        lines.append(f"{sid} Example Student 2025 Fall 2 2 3.0 3.0 3.0 80 6.5 Male STD")
    lines.append("</body></html>")
    return "\n".join(lines).encode("utf-8")


def _zip_files_with_roster(files: dict, student_ids: list[str]) -> dict:
    merged = dict(files)
    merged["my_advisee_report.html"] = _my_advisee_report_html_bytes(student_ids)
    return merged


class AdvisingPhase1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.staff = User.objects.create_user(
            username="advisor_staff",
            email="advisor@example.com",
            password="advising-pass",
            first_name="Advisor",
            last_name="Staff",
        )
        StaffProfile.objects.create(
            user=cls.staff,
            name="Advisor Staff",
            email=cls.staff.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.other_staff = User.objects.create_user(
            username="advisor_staff_other",
            email="advisor2@example.com",
            password="advising-pass",
            first_name="Other",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.other_staff,
            name="Other Advisor",
            email=cls.other_staff.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )

    def _login(self):
        self.client.login(username="advisor_staff", password="advising-pass")

    def test_extract_latest_semester_label_prefers_last_occurrence_in_document(self):
        text = "\n".join(
            [
                "Semester : 2020 Fall",
                "Some grades",
                "Semester : 2025 Fall",
                "Latest grades",
            ]
        )
        self.assertEqual(extract_latest_semester_label(text), "2025 Fall")

    def test_import_raises_when_my_advisee_report_missing(self):
        with self.assertRaisesMessage(ValueError, "My Advisee report"):
            import_transcript_zip(
                uploaded_file=_zip_upload(
                    {
                        "student_a.pdf": _pdf_bytes(
                            _import_pdf_lines(
                                [
                                    "Student ID: 99J90018",
                                    "Student Name: Aisha Ahmed",
                                    "CGPA: 2.78",
                                    "Semester GPA: 3.10",
                                    "Level: Diploma Second Year",
                                ]
                            )
                        ),
                    }
                ),
                user=self.staff,
            )

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_import_skips_transcript_not_listed_on_my_advisee_report(self, mock_enqueue):
        batch = import_transcript_zip(
            uploaded_file=_zip_upload(
                _zip_files_with_roster(
                    {
                        "on_roster.pdf": _pdf_bytes(
                            _import_pdf_lines(
                                [
                                    "Student ID: 99J90018",
                                    "Student Name: Aisha Ahmed",
                                    "CGPA: 2.78",
                                    "Semester GPA: 3.10",
                                    "Level: Diploma Second Year",
                                ]
                            )
                        ),
                        "off_roster.pdf": _pdf_bytes(
                            _import_pdf_lines(
                                [
                                    "Student ID: 12J9999",
                                    "Student Name: Other Person",
                                    "CGPA: 2.78",
                                    "Semester GPA: 3.10",
                                    "Level: Diploma Second Year",
                                ]
                            )
                        ),
                    },
                    ["99J90018"],
                )
            ),
            user=self.staff,
        )
        self.assertEqual(AdvisingStudentProfile.objects.filter(advisor=self.staff).count(), 1)
        self.assertEqual(batch.summary_json.get("rejected_not_on_advisee_roster_count"), 1)
        self.assertTrue(any("not listed in the My Advisee report" in s for s in batch.summary_json.get("skipped", [])))

    def test_parse_transcript_text_extracts_key_fields(self):
        parsed = parse_transcript_text(
            "\n".join(
                [
                    "Student Transcript",
                    "Diploma",
                    "Student No : 99J90018 Department : Engineering",
                    "Student Name : Aisha Ahmed Specialization : Computer Engineering",
                    "Gender : Female Birth Date : 01-01-2000",
                    "Semester : 2024 Fall",
                    "Credits Total Attempted:34 Earned:16 Attempted:16 SGPA:2.84 LCGPA:2.67 CGPA:2.67 Grade Point:45.5",
                    "Semester Course Load Status:Normal Load",
                    "Semester : 2025 Fall",
                    "Credits Total Attempted:61 Earned:15 Attempted:15 SGPA:3.06 LCGPA:2.83 CGPA:2.83 Grade Point:45.9",
                    "Semester Course Load Status:Normal Load",
                ]
            )
        )

        self.assertEqual(parsed["student_id"], "99J90018")
        self.assertEqual(parsed["student_name"], "Aisha Ahmed")
        self.assertEqual(str(parsed["cumulative_gpa"]), "2.83")
        self.assertEqual(str(parsed["semester_gpa"]), "3.06")
        self.assertEqual(str(parsed["level_gpa"]), "2.83")
        self.assertEqual(parsed["level"], "Diploma")
        self.assertEqual(parsed["program"], "Computer Engineering")
        self.assertEqual(parsed["gender"], "Female")
        self.assertEqual(parsed["birth_date"], "01-01-2000")
        self.assertEqual(parsed["latest_semester"], "2025 Fall")
        self.assertFalse(parsed["is_on_probation"])

    def test_parse_transcript_text_handles_legacy_transcript_layout(self):
        parsed = parse_transcript_text(
            "\n".join(
                [
                    "Student Transcript",
                    "Diploma First Year",
                    "Student No : 99S90021 Department : Engineering",
                    "Student Name : Demo Student Orion Vale Specialization : Computer Engineering",
                    "Gender : Male Birth Date : 03-03-2002",
                    "Probation :",
                    "2020 - 2021( Semester 3 )",
                    "Sem GPA: 3.7 Cum GPA: 3.7 Sem CR.Hrs: 6",
                    "2021 - 2022( Semester 1 )",
                    "Sem GPA: 1.5 Cum GPA: 2.23 Sem CR.Hrs: 15",
                    "2022 - 2023( Semester 1 )",
                    "Sem GPA: 2.4 Cum GPA: 2.82 Sem CR.Hrs: 9",
                    "Overall Cum GPA : 2.82",
                ]
            )
        )

        self.assertEqual(parsed["student_id"], "99S90021")
        self.assertEqual(parsed["student_name"], "Demo Student Orion Vale")
        self.assertEqual(str(parsed["cumulative_gpa"]), "2.82")
        self.assertEqual(str(parsed["semester_gpa"]), "2.4")
        self.assertEqual(str(parsed["level_gpa"]), "2.82")
        self.assertEqual(parsed["level"], "Diploma First Year")
        self.assertEqual(parsed["program"], "Computer Engineering")
        self.assertEqual(parsed["gender"], "Male")
        self.assertEqual(parsed["birth_date"], "03-03-2002")
        self.assertEqual(parsed["latest_semester"], "2022 - 2023( Semester 1 )")
        self.assertFalse(parsed["is_on_probation"])

    def test_parse_transcript_text_split_header_classic_student_transcript_pdf(self):
        """Classic layout: name split across lines; specialization on a later 'Student Name : Specialization :' row."""
        parsed = parse_transcript_text(
            "\n".join(
                [
                    "University of Technology and Applied Sciences",
                    "Student Transcript",
                    "Diploma First Year",
                    "Student No : 99J90018 Department : Engineering",
                    "AL MA'MOON SABEEH RASHID AL",
                    "Student Name : Specialization :",
                    "ABRAWI",
                    "Gender : Male Birth Date : 02-02-2001",
                    "Probation : EE",
                    "2021 - 2022( Semester 1 )",
                    "Sem GPA: 2 Cum GPA: 2 Sem CR.Hrs: 15",
                    "Diploma Second Year",
                    "Student No : 99J90018 Department : Engineering",
                    "AL MA'MOON SABEEH RASHID AL",
                    "Student Name : Specialization : Computer Engineering",
                    "ABRAWI",
                    "Gender : Male Birth Date : 02-02-2001",
                    "Overall Cum GPA : 2.6",
                ]
            )
        )
        self.assertEqual(parsed["student_id"], "99J90018")
        self.assertEqual(parsed["program"], "Computer Engineering")
        self.assertEqual(parsed["dept_sem"], "2021 - 2022( Semester 1 )")

    def test_parse_transcript_text_normalizes_lowercase_student_letters(self):
        parsed = parse_transcript_text(
            "Student Number: 99s93001\nDiploma\nOverall Cum GPA : 2.5\n",
        )
        self.assertEqual(parsed["student_id"], "99S93001")

    def test_parse_transcript_text_finds_id_token_without_standard_label(self):
        parsed = parse_transcript_text(
            "\n".join(
                [
                    "Student Transcript Detail",
                    "Some header noise",
                    "99S90001 ColumnA ColumnB",
                    "Diploma",
                    "Overall Cum GPA : 3.00",
                ]
            )
        )
        self.assertEqual(parsed["student_id"], "99S90001")

    def test_extract_student_id_from_filename_det_report(self):
        self.assertEqual(
            _extract_student_id_from_filename("advising26/StudentTranscriptDetReport 99S90001.pdf"),
            "99S90001",
        )

    def test_my_advisee_report_extracts_fdl4_and_ielts_marks(self):
        from apps.advising.services import _build_my_advisee_metrics_map

        snippet = (
            "99J90018 SABEEH RASHID Male STD 90000103 Electrical & 2021 Fall 10 10 2.92 2.92 2.6 68\n"
            "99J90005 KHALFAN AL Male STD 90000102 Electrical & 2023 Fall 8 8 2.9 2.56 2.5 59 4.5\n"
            "99J90002 AHMED HILAL Male STD 90000101 Electrical & 2022 Fall 7 7 2.93 2.65 2.82 67\n"
        )
        m = _build_my_advisee_metrics_map(snippet)
        self.assertEqual(str(m["99J90018"]["fdl4_score"]), "68")
        self.assertIsNone(m["99J90018"]["ielts_score"])
        self.assertEqual(str(m["99J90005"]["fdl4_score"]), "59")
        self.assertEqual(str(m["99J90005"]["ielts_score"]), "4.5")
        self.assertEqual(str(m["99J90002"]["fdl4_score"]), "67")

    def test_parse_transcript_text_extracts_legacy_level_gpa_without_overwriting_overall_cgpa(self):
        parsed = parse_transcript_text(
            "\n".join(
                [
                    "Advanced Diploma",
                    "Student No : 99S90021 Department : Engineering",
                    "Student Name : Demo Student Orion Vale Specialization : Computer Engineering",
                    "Gender : Male Birth Date : 03-03-2002",
                    "2025 - 2026( Semester 1 )",
                    "Sem GPA: 2.98 Cum GPA: 2.98 Sem CR.Hrs: 15",
                    "Overall Cum GPA : 2.71",
                ]
            )
        )

        self.assertEqual(str(parsed["semester_gpa"]), "2.98")
        self.assertEqual(str(parsed["level_gpa"]), "2.98")
        self.assertEqual(str(parsed["cumulative_gpa"]), "2.71")
        self.assertEqual(parsed["program"], "Computer Engineering")

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_second_upload_of_identical_pdf_skips_update_and_ai_enqueue(self, mock_enqueue):
        zip_files = _zip_files_with_roster(
            {
                "student_a.pdf": _pdf_bytes(
                    _import_pdf_lines(
                        [
                            "Student ID: 99J90018",
                            "Student Name: Aisha Ahmed",
                            "CGPA: 2.78",
                            "Semester GPA: 3.10",
                            "Level: Diploma Second Year",
                            "Program: Computer Engineering",
                        ]
                    )
                ),
            },
            ["99J90018"],
        )
        upload = _zip_upload(zip_files)
        import_transcript_zip(uploaded_file=upload, user=self.staff)
        self.assertEqual(mock_enqueue.call_count, 1)
        self.assertEqual(len(mock_enqueue.call_args[0][0]), 1)

        batch2 = import_transcript_zip(uploaded_file=_zip_upload(zip_files), user=self.staff)
        self.assertEqual(mock_enqueue.call_count, 1)
        self.assertEqual((batch2.summary_json or {}).get("unchanged_duplicate_count"), 1)
        self.assertEqual((batch2.summary_json or {}).get("queued_profile_count"), 0)

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_second_upload_refreshes_intake_from_roster_when_transcript_unchanged(self, mock_enqueue):
        zip_files = _zip_files_with_roster(
            {
                "student_a.pdf": _pdf_bytes(
                    _import_pdf_lines(
                        [
                            "Student ID: 99J90018",
                            "Student Name: Aisha Ahmed",
                            "CGPA: 2.78",
                            "Semester GPA: 3.10",
                            "Level: Diploma Second Year",
                            "Program: Computer Engineering",
                        ]
                    )
                ),
            },
            ["99J90018"],
        )
        import_transcript_zip(uploaded_file=_zip_upload(zip_files), user=self.staff)
        profile = AdvisingStudentProfile.objects.get(advisor=self.staff, student_id="99J90018")
        self.assertEqual(profile.intake_regime, "NEW")
        profile.intake_regime = ""
        profile.intake_semester = ""
        profile.intake_classification_basis = ""
        profile.save()

        batch2 = import_transcript_zip(uploaded_file=_zip_upload(zip_files), user=self.staff)
        profile.refresh_from_db()
        self.assertEqual((batch2.summary_json or {}).get("unchanged_duplicate_count"), 1)
        self.assertEqual(profile.intake_regime, "NEW")
        self.assertEqual(profile.intake_classification_basis, "DEPT_SEM_THRESHOLD")

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_upload_zip_creates_student_profiles_and_cards(self, mock_enqueue):
        zip_files = _zip_files_with_roster(
            {
                "student_a.pdf": _pdf_bytes(
                    _import_pdf_lines(
                        [
                            "Student ID: 99J90018",
                            "Student Name: Aisha Ahmed",
                            "CGPA: 2.78",
                            "Semester GPA: 3.10",
                            "Level: Diploma Second Year",
                            "Program: Computer Engineering",
                            "Probation Status: On Probation",
                        ]
                    )
                ),
                "student_b.pdf": _pdf_bytes(
                    _import_pdf_lines(
                        [
                            "Student ID: 12J2057",
                            "Student Name: Hamad Ali",
                            "Cumulative GPA: 3.44",
                            "Sem GPA: 3.65",
                            "Level: Bachelor Third Year",
                            "Program: Network Engineering",
                            "Academic Standing: Good Standing",
                        ]
                    )
                ),
            },
            ["99J90018", "12J2057"],
        )
        upload = _zip_upload(
            zip_files
        )

        batch = import_transcript_zip(uploaded_file=upload, user=self.staff)

        self.assertEqual(batch.status, "IMPORTED")
        self.assertEqual(AdvisingStudentProfile.objects.count(), 2)
        self.assertEqual(AdvisingImportBatch.objects.count(), 1)
        self.assertEqual(AdvisingStudentProfile.objects.filter(analysis_status="QUEUED").count(), 2)
        mock_enqueue.assert_called()

        self._login()
        response = self.client.post(reverse("advising_list"), {"transcript_zip": _zip_upload(zip_files)}, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(AdvisingStudentProfile.objects.count(), 2)
        self.assertEqual(AdvisingImportBatch.objects.count(), 2)
        self.assertContains(response, "Aisha Ahmed")
        self.assertContains(response, "Hamad Ali")
        self.assertContains(response, "CGPA")
        self.assertContains(response, "Sem GPA")
        self.assertContains(response, "Academic Level")
        self.assertContains(response, "Birth Date")
        self.assertContains(response, "Analysis")
        self.assertContains(response, "AI advising analysis is queued.")

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_advising_workspace_is_scoped_per_staff_user(self, mock_enqueue):
        zip_files = _zip_files_with_roster(
            {
                "student_a.pdf": _pdf_bytes(
                    _import_pdf_lines(
                        [
                            "Student ID: 99J90018",
                            "Student Name: Aisha Ahmed",
                            "CGPA: 2.78",
                            "Semester GPA: 3.10",
                            "Level: Diploma Second Year",
                            "Program: Computer Engineering",
                        ]
                    )
                ),
            },
            ["99J90018"],
        )
        import_transcript_zip(uploaded_file=_zip_upload(zip_files), user=self.staff)
        mock_enqueue.assert_called()

        self.client.login(username="advisor_staff_other", password="advising-pass")
        response = self.client.get(reverse("advising_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Student Profiles")
        self.assertContains(response, "No student profiles yet.")
        self.assertNotContains(response, "Aisha Ahmed")

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    @patch("apps.advising.ai_services._openai_chat_completion")
    def test_profile_analysis_can_run_after_import(self, mock_openai, mock_enqueue):
        from tests.test_advising_ai import _fake_openai_completion

        mock_openai.side_effect = _fake_openai_completion
        with self.settings(OPENAI_API_KEY="sk-test"):
            upload = _zip_upload(
                _zip_files_with_roster(
                    {
                        "student_a.pdf": _pdf_bytes(
                            _import_pdf_lines(
                                [
                                    "Student ID: 99J90018",
                                    "Student Name: Aisha Ahmed",
                                    "CGPA: 2.78",
                                    "Semester GPA: 3.10",
                                    "Level: Diploma Second Year",
                                ]
                            )
                        ),
                    },
                    ["99J90018"],
                )
            )
            import_transcript_zip(uploaded_file=upload, user=self.staff)
            mock_enqueue.assert_called()

            profile = AdvisingStudentProfile.objects.get(student_id="99J90018", advisor=self.staff)
            self.assertEqual(profile.analysis_status, "QUEUED")
            analyze_student_profile(profile)
            profile.refresh_from_db()
            self.assertEqual(profile.analysis_status, "READY")
            self.assertEqual(profile.analysis_json.get("focus_label"), "Networks")
            self.assertIn("network", (profile.analysis_json.get("insight_summary") or "").lower())

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    def test_analysis_endpoint_queues_pending_profile(self, mock_enqueue):
        upload = _zip_upload(
            _zip_files_with_roster(
                {
                    "student_a.pdf": _pdf_bytes(
                        _import_pdf_lines(
                            [
                                "Student ID: 99J90018",
                                "Student Name: Aisha Ahmed",
                                "CGPA: 2.78",
                                "Semester GPA: 3.10",
                                "Level: Diploma Second Year",
                            ]
                        )
                    ),
                },
                ["99J90018"],
            )
        )
        import_transcript_zip(uploaded_file=upload, user=self.staff)
        profile = AdvisingStudentProfile.objects.get(student_id="99J90018", advisor=self.staff)

        self._login()
        response = self.client.post(reverse("advising_profile_analyze", args=[profile.pk]))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["queued"])
        mock_enqueue.assert_called_with([profile.pk], requested_by=self.staff)

    @patch("apps.advising.services.enqueue_profile_analysis_tasks")
    @patch("apps.advising.ai_services._openai_chat_completion")
    def test_status_endpoint_returns_background_analysis_result(self, mock_openai, mock_enqueue):
        from tests.test_advising_ai import _fake_openai_completion

        mock_openai.side_effect = _fake_openai_completion
        with self.settings(OPENAI_API_KEY="sk-test"):
            upload = _zip_upload(
                _zip_files_with_roster(
                    {
                        "student_a.pdf": _pdf_bytes(
                            _import_pdf_lines(
                                [
                                    "Student ID: 99J90018",
                                    "Student Name: Aisha Ahmed",
                                    "CGPA: 2.78",
                                    "Semester GPA: 3.10",
                                    "Level: Diploma Second Year",
                                ]
                            )
                        ),
                    },
                    ["99J90018"],
                )
            )
            import_transcript_zip(uploaded_file=upload, user=self.staff)
            profile = AdvisingStudentProfile.objects.get(student_id="99J90018", advisor=self.staff)
            profile.analysis_status = "RUNNING"
            profile.save(update_fields=["analysis_status"])
            analyze_advising_profile_task(profile.pk)

            self._login()
            response = self.client.get(reverse("advising_profiles_status"), {"ids": str(profile.pk)})

            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(len(payload["profiles"]), 1)
            self.assertEqual(payload["profiles"][0]["analysis_status"], "READY")
            self.assertEqual(payload["profiles"][0]["focus_label"], "Networks")
            self.assertNotIn("admin_message", json.dumps(payload))

    def test_advising_ai_payload_is_deidentified(self):
        parsed = {
            "student_id": "99J90018",
            "student_name": "Aisha Ahmed",
            "birth_date": "01-01-2000",
            "level": "Diploma",
            "latest_semester": "2025 Fall",
            "cumulative_gpa": "2.83",
            "semester_gpa": "3.06",
            "probation_label": "",
            "academic_standing": "Normal Load",
            "program": "Computer Engineering",
            "department": "Engineering",
        }
        transcript_text = "\n".join(
            [
                "Student No : 99J90018 Department : Engineering",
                "Student Name : Aisha Ahmed Specialization : Computer Engineering",
                "Gender : Female Birth Date : 01-01-2000",
                "Semester : 2025 Fall",
                "EGCO2210 COMPUTER NETWORKS 3 F 0 F",
            ]
        )

        payload = build_advising_ai_payload(parsed=parsed, transcript_text=transcript_text)

        payload_text = payload["transcript_evidence"]
        self.assertNotIn("99J90018", payload_text)
        self.assertNotIn("Aisha Ahmed", payload_text)
        self.assertNotIn("01-01-2000", payload_text)
        self.assertNotIn("student_id", payload)
        self.assertNotIn("student_name", payload)
        self.assertEqual(payload["latest_semester"], "2025 Fall")
        self.assertIn("EGCO2210 COMPUTER NETWORKS", payload_text)

    def test_dashboard_shows_advising_card_for_staff(self):
        self._login()
        response = self.client.get(reverse("dashboard_home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Advising")
        self.assertContains(response, reverse("advising_list"))
