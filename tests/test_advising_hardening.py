from io import BytesIO
import zipfile

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.forms import ProjectionSettingsForm
from apps.advising.models import AdvisingStudentProfile, CurriculumPlan, CurriculumPlanCourse, ProjectionRun
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
from apps.advising.projection_services import generate_projection_run
from apps.advising.services import import_transcript_zip
from apps.artifacts.models import Artifact
from apps.catalog.models import Course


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
    lines = ["<html><body>", "My Advisee Report", "cols"]
    for sid in student_ids:
        lines.append(f"{sid} Student 2025 Fall 2 2 3.0 3.0 3.0 80 6.5 Male STD")
    lines.append("</body></html>")
    return "\n".join(lines).encode("utf-8")


class AdvisingHardeningTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_HARDENING", name="Lecturer")
        registrar_role, _ = Role.objects.get_or_create(key="REGISTRAR", defaults={"name": "Registrar"})
        cls.advisor = User.objects.create_user(username="hardening_advisor", password="pass12345", first_name="Hard", last_name="Advisor")
        cls.registrar = User.objects.create_user(username="hardening_registrar", password="pass12345", first_name="Hard", last_name="Registrar")
        cls.outsider = User.objects.create_user(username="hardening_outsider", password="pass12345", first_name="Outside", last_name="User")
        StaffProfile.objects.create(user=cls.advisor, name="Hard Advisor", email="advisor@utas.test", role=lecturer_role, branch="MUSCAT", unit="EECE")
        StaffProfile.objects.create(user=cls.registrar, name="Hard Registrar", email="registrar@utas.test", role=registrar_role, branch="MUSCAT", unit="EECE")

        cls.policy = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        cls.course = Course.objects.create(code="EGCO3001", title="Advising Hardening Course", credit_hours=3, specialization="Computer Engineering", unit="EECE")
        cls.plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="2026",
            title="CE 2026 Hardening",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )
        CurriculumPlanCourse.objects.create(
            plan=cls.plan,
            course=cls.course,
            level_bucket="Diploma",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=1,
        )

        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=cls.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        "Student No : 12J9901 Department : Engineering",
                        "Student Name : Hardening Student Specialization : Computer Engineering",
                        "Semester : 2025 Fall",
                        "EGCO3001 ADVISING HARDENING COURSE 3 B 3.0 P",
                    ]
                ),
                name="12J9901.pdf",
            ),
            original_name="12J9901.pdf",
            metadata={"student_id": "12J9901"},
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="12J9901",
            student_name="Hardening Student",
            specialization="Computer Engineering",
            academic_level="Diploma",
            level="Diploma",
            status_code="ACTIVE",
            cumulative_gpa="2.80",
            semester_gpa="2.70",
            level_gpa="2.75",
            current_semester_label="2026 Fall",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"latest_semester": "2025 Fall", "program": "Computer Engineering"},
            source_freshness_json={"transcript_imported_at": "2026-04-14T10:00:00+04:00"},
        )

    def test_import_rejects_malformed_zip_cleanly(self):
        bad_upload = SimpleUploadedFile("broken.zip", b"not-a-zip", content_type="application/zip")
        with self.assertRaisesMessage(ValueError, "not a valid ZIP archive"):
            import_transcript_zip(uploaded_file=bad_upload, user=self.advisor)

    def test_duplicate_student_transcripts_are_warned_not_duplicated(self):
        upload = _zip_upload(
            {
                "my_advisee_report.html": _my_advisee_report_html_bytes(["12J3001"]),
                "a.pdf": _pdf_bytes(
                    [
                        "Student ID: 12J3001",
                        "Student Name: A Student",
                        "CGPA: 2.50",
                        "Semester GPA: 2.60",
                        "Level: Diploma",
                        "Semester : 2025 Fall",
                    ]
                ),
                "b.pdf": _pdf_bytes(
                    [
                        "Student ID: 12J3001",
                        "Student Name: A Student Duplicate",
                        "CGPA: 2.70",
                        "Semester GPA: 2.80",
                        "Level: Diploma",
                        "Semester : 2025 Fall",
                    ]
                ),
            }
        )
        batch = import_transcript_zip(uploaded_file=upload, user=self.advisor)
        self.assertEqual(AdvisingStudentProfile.objects.filter(advisor=self.advisor, student_id="12J3001").count(), 1)
        self.assertEqual(batch.summary_json["warning_count"], 1)
        self.assertIn("duplicate transcript", batch.summary_json["warnings"][0])

    def test_projection_settings_form_enforces_credit_band_order(self):
        form = ProjectionSettingsForm(
            data={
                "minimum_target_credits": 12,
                "normal_target_credits": 9,
                "upper_caution_credits": 8,
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("normal_target_credits", form.errors)
        self.assertIn("upper_caution_credits", form.errors)

    def test_registrar_can_view_other_advisor_workspace(self):
        self.client.login(username="hardening_registrar", password="pass12345")
        response = self.client.get(reverse("advising_workspace", args=[self.student.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hardening Student")

    def test_outsider_cannot_view_other_advisor_workspace(self):
        self.client.login(username="hardening_outsider", password="pass12345")
        response = self.client.get(reverse("advising_workspace", args=[self.student.pk]))
        self.assertEqual(response.status_code, 403)

    def test_registrar_can_open_other_advisor_projection_run(self):
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        self.client.login(username="hardening_registrar", password="pass12345")
        response = self.client.get(reverse("advising_projection_dashboard_run", args=[run.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f"Current Run #{run.pk}")

    def test_workspace_shows_stale_evaluation_warning_after_snapshot_change(self):
        self.client.login(username="hardening_advisor", password="pass12345")
        first = self.client.get(reverse("advising_workspace", args=[self.student.pk]))
        self.assertEqual(first.status_code, 200)
        self.student.cumulative_gpa = "2.10"
        self.student.save(update_fields=["cumulative_gpa", "updated_at"])
        second = self.client.get(reverse("advising_workspace", args=[self.student.pk]))
        self.assertEqual(second.status_code, 200)
        self.assertContains(second, "Deterministic evaluation generated")
