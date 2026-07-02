from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.cgpa_calculator import (
    cgpa_grade_field_name,
    compute_cgpa_scenario,
    gpa_counting_registration_rows,
)
from apps.advising.evaluation_resolvers import AdvisingContextBuilder
from apps.advising.models import (
    AdvisingAction,
    AdvisingStudentProfile,
    CurriculumPlan,
    CurriculumPlanCourse,
    StudentCurrentRegistration,
    StudentProjection,
)
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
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


class AdvisingCgpaCalculatorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_CGPA", name="Lecturer")
        cls.advisor = User.objects.create_user(
            username="cgpa_advisor",
            email="cgpa@example.com",
            password="cgpa-pass",
            first_name="Cgpa",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Cgpa Advisor",
            email=cls.advisor.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        cls.course_a = Course.objects.create(
            code="EGCO2120",
            title="Digital Logic Design",
            specialization="Computer Engineering",
            unit="EECE",
            credit_hours=3,
        )
        cls.course_b = Course.objects.create(
            code="EGCO2210",
            title="Computer Networks",
            specialization="Computer Engineering",
            unit="EECE",
            credit_hours=3,
        )
        cls.practical_only = Course.objects.create(
            code="LABP1010",
            title="Lab Only Workshop",
            specialization="Computer Engineering",
            unit="EECE",
            credit_hours=1,
            course_type=3,
        )
        cls.plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="2026",
            title="CE 2026",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )
        CurriculumPlanCourse.objects.create(
            plan=cls.plan,
            course=cls.course_a,
            level_bucket="Diploma",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=1,
        )
        CurriculumPlanCourse.objects.create(
            plan=cls.plan,
            course=cls.course_b,
            level_bucket="Advanced Diploma",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_2,
            recommended_semester="Semester 2",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=2,
        )

    def _make_profile(
        self,
        *,
        student_id="12J6001",
        name="Cgpa Student",
        transcript_lines=None,
    ):
        lines = transcript_lines or [
            f"Student No : {student_id} Department : Engineering",
            f"Student Name : {name} Specialization : Computer Engineering",
            "Semester : 2025 Fall",
            "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            "EGCO2210 COMPUTER NETWORKS 3 F 0 F",
            "Semester : 2026 Spring",
            "EGCO2120 DIGITAL LOGIC DESIGN 3 B+ 3.3 P",
        ]
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor,
            file=ContentFile(_pdf_bytes(lines), name=f"{student_id}.pdf"),
            original_name=f"{student_id}.pdf",
            metadata={"student_id": student_id},
        )
        return AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id=student_id,
            student_name=name,
            specialization="Computer Engineering",
            academic_level="Diploma",
            level="Diploma",
            status_code="ACTIVE",
            semester_gpa="2.45",
            cumulative_gpa="2.55",
            level_gpa="2.50",
            eligibility_status="Eligible",
            intake_regime="NEW",
            current_semester_label="2026 Spring",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"latest_semester": "2026 Spring"},
        )

    def _register(self, profile, *, course_code, title="Course"):
        StudentCurrentRegistration.objects.create(
            profile=profile,
            course_code=course_code,
            course_title=title,
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )

    def test_gpa_counting_rows_excludes_practical_only(self):
        student = self._make_profile(student_id="12J6002")
        self._register(student, course_code="LABP1010", title="Lab Only Workshop")
        self._register(student, course_code="EGCO2120", title="Digital Logic Design")

        context = AdvisingContextBuilder().build(student=student)
        rows = gpa_counting_registration_rows(student, context)
        codes = {row["course_code"] for row in rows}

        self.assertIn("EGCO2120", codes)
        self.assertNotIn("LABP1010", codes)

    def test_merge_theory_lab_single_calculator_row(self):
        student = self._make_profile(student_id="12J6003")
        self._register(student, course_code="EGCO2120", title="Digital Logic Design")
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="EGCO2120P",
            course_title="Digital Logic Design Practical",
            section="2",
            session_slots=1,
            term_label="2026 Spring",
        )

        context = AdvisingContextBuilder().build(student=student)
        rows = gpa_counting_registration_rows(student, context)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["course_code"], "EGCO2120")

    def test_semester_gpa_calculation_known_values(self):
        student = self._make_profile(student_id="12J6004")
        self._register(student, course_code="EGCO2120", title="Digital Logic Design")
        self._register(student, course_code="EGCO2210", title="Computer Networks")

        context = AdvisingContextBuilder().build(student=student)
        result = compute_cgpa_scenario(
            context,
            {"EGCO2120": "A", "EGCO2210": "B"},
        )

        self.assertEqual(result["semester_gpa"], Decimal("3.50"))

    def test_level_cgpa_uses_transcript_baseline_plus_registered(self):
        student = self._make_profile(student_id="12J6005")
        self._register(student, course_code="EGCO2120", title="Digital Logic Design")

        context = AdvisingContextBuilder().build(student=student)
        baseline = compute_cgpa_scenario(context, {"EGCO2120": "B+"})
        scenario = compute_cgpa_scenario(context, {"EGCO2120": "A"})

        self.assertEqual(baseline["level_cgpa"], Decimal("3.30"))
        self.assertEqual(scenario["level_cgpa"], Decimal("4.00"))

    def test_overall_cgpa_excludes_withdrawn_attempts(self):
        student = self._make_profile(
            student_id="12J6006",
            transcript_lines=[
                "Student No : 12J6006 Department : Engineering",
                "Student Name : Withdrawn Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2210 COMPUTER NETWORKS 3 W 0 W",
            ],
        )
        self._register(student, course_code="EGCO2120", title="Digital Logic Design")

        context = AdvisingContextBuilder().build(student=student)
        result = compute_cgpa_scenario(context, {"EGCO2120": "A"})

        self.assertEqual(result["overall_cgpa"], Decimal("4.00"))

    def test_registered_course_replaces_prior_attempt_in_scenario(self):
        student = self._make_profile(student_id="12J6007")
        self._register(student, course_code="EGCO2120", title="Digital Logic Design")

        context = AdvisingContextBuilder().build(student=student)
        with_b_plus = compute_cgpa_scenario(context, {"EGCO2120": "B+"})
        with_a = compute_cgpa_scenario(context, {"EGCO2120": "A"})

        self.assertEqual(with_b_plus["overall_cgpa"], Decimal("1.65"))
        self.assertEqual(with_a["overall_cgpa"], Decimal("2.00"))
        self.assertEqual(with_a["level_cgpa"], Decimal("4.00"))

    def test_calculate_post_does_not_mutate_profile(self):
        from django.urls import reverse

        student = self._make_profile(student_id="12J6008")
        self._register(student, course_code="EGCO2120", title="Digital Logic Design")
        student.refresh_from_db()
        before = {
            "semester_gpa": str(student.semester_gpa),
            "cumulative_gpa": str(student.cumulative_gpa),
            "level_gpa": str(student.level_gpa),
        }

        self.client.login(username="cgpa_advisor", password="cgpa-pass")
        response = self.client.post(
            reverse("advising_workspace", args=[student.pk]),
            {
                "action": "cgpa_calculate",
                cgpa_grade_field_name("EGCO2120"): "A",
            },
        )

        self.assertEqual(response.status_code, 200)
        student.refresh_from_db()
        after = {
            "semester_gpa": str(student.semester_gpa),
            "cumulative_gpa": str(student.cumulative_gpa),
            "level_gpa": str(student.level_gpa),
        }
        self.assertEqual(before, after)
        self.assertContains(response, "Expected Semester GPA")
        self.assertContains(response, "4.00")

    def test_no_student_projection_or_grade_analysis_created(self):
        from django.urls import reverse

        student = self._make_profile(student_id="12J6009")
        self._register(student, course_code="EGCO2120", title="Digital Logic Design")
        projection_before = StudentProjection.objects.filter(student=student).count()
        registration_before = StudentCurrentRegistration.objects.filter(profile=student).count()
        action_before = AdvisingAction.objects.filter(student=student).count()

        self.client.login(username="cgpa_advisor", password="cgpa-pass")
        response = self.client.post(
            reverse("advising_workspace", args=[student.pk]),
            {
                "action": "cgpa_calculate",
                cgpa_grade_field_name("EGCO2120"): "B",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(StudentProjection.objects.filter(student=student).count(), projection_before)
        self.assertEqual(StudentCurrentRegistration.objects.filter(profile=student).count(), registration_before)
        self.assertEqual(AdvisingAction.objects.filter(student=student).count(), action_before)
