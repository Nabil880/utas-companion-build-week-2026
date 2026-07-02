from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.course_profile_services import course_advising_profile_service
from apps.advising.models import AdvisingStudentProfile, CourseAdvisingMeta, CurriculumPlan, CurriculumPlanCourse, ProjectionRun, RuleValue
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
from apps.advising.projection_services import generate_projection_run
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


class AdvisingCourseProfileTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_COURSE_PROFILES", name="Lecturer")
        cls.advisor = User.objects.create_user(
            username="course_profile_advisor",
            email="course_profile@example.com",
            password="course-profile-pass",
            first_name="Course",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Course Profile Advisor",
            email=cls.advisor.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.policy = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        RuleValue.objects.filter(policy_version=cls.policy, rule_definition__group__code="english_progression").update(
            json_value={
                "scope_label": "General progression",
                "minimum_credits_for_progression": 3,
                "minimum_cumulative_gpa": 2.00,
                "english_requirement_type": "NONE",
            },
            needs_review=False,
        )
        RuleValue.objects.filter(policy_version=cls.policy, rule_definition__group__code="prerequisite_coreg").update(
            json_value={
                "scope_label": "General",
                "same_semester_prerequisite_exception_allowed": False,
                "theory_practical_advised_together": True,
                "special_approval_required": False,
            },
            needs_review=False,
        )
        RuleValue.objects.filter(
            policy_version=cls.policy,
            rule_definition__group__code="level_mixing",
            from_level="DIPLOMA",
            to_level="ADVANCED_DIPLOMA",
        ).update(
            json_value={"allowed": True, "minimum_gpa": 2.0},
            needs_review=False,
        )

        cls.type_courses = {}
        for type_no in range(1, 10):
            course = Course.objects.create(
                code=f"TYP{type_no:02d}",
                title=f"Type {type_no} Course",
                course_type=type_no,
                credit_hours=3,
                hours_theory=2 if type_no != 3 else 0,
                hours_practical=2 if type_no != 4 else 0,
                specialization="Computer Engineering",
                unit="EECE",
            )
            CourseAdvisingMeta.objects.create(
                course=course,
                offered_in_fall=True,
                offered_in_spring=True,
                theory_practical_pairing_group="PAIR1" if type_no == 1 else "",
            )
            cls.type_courses[type_no] = course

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
            course=cls.type_courses[4],
            level_bucket="Diploma",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=1,
        )
        CurriculumPlanCourse.objects.create(
            plan=cls.plan,
            course=cls.type_courses[3],
            level_bucket="Diploma",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SUPPORT,
            display_order=2,
        )

    def _login(self):
        self.client.login(username="course_profile_advisor", password="course-profile-pass")

    def _make_profile(self, *, student_id="12J9001"):
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor,
            file=ContentFile(
                _pdf_bytes(
                    [
                        f"Student No : {student_id} Department : Engineering",
                        "Student Name : Profile Student Specialization : Computer Engineering",
                        "Semester : 2025 Fall",
                        "TYP04 TYPE 4 COURSE 3 B 3.0 P",
                        "TYP03 TYPE 3 COURSE 3 C 2.0 P",
                    ]
                ),
                name=f"{student_id}.pdf",
            ),
            original_name=f"{student_id}.pdf",
            metadata={"student_id": student_id},
        )
        return AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id=student_id,
            student_name="Profile Student",
            specialization="Computer Engineering",
            academic_level="Diploma",
            level="Diploma",
            status_code="ACTIVE",
            semester_gpa="2.50",
            cumulative_gpa="2.60",
            level_gpa="2.55",
            current_semester_label="2026 Fall",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"program": "Computer Engineering", "latest_semester": "2025 Fall"},
            analysis_status="READY",
        )

    def test_all_nine_course_types_build_profiles(self):
        profiles = course_advising_profile_service.get_bulk_course_profiles(list(self.type_courses.values()))
        self.assertEqual(len(profiles), 9)
        for type_no, course in self.type_courses.items():
            profile = profiles[course.code]
            self.assertEqual(profile["course_type"], type_no)
            self.assertIn("assessment_mode", profile)
            self.assertIn("effective_tag_labels", profile)

    def test_type_specific_tags_are_derived_deterministically(self):
        type3 = course_advising_profile_service.get_course_profile(self.type_courses[3].pk)
        type4 = course_advising_profile_service.get_course_profile(self.type_courses[4].pk)
        type8 = course_advising_profile_service.get_course_profile(self.type_courses[8].pk)

        self.assertIn("Practical only", type3["effective_tag_labels"])
        self.assertIn("No final", type3["effective_tag_labels"])
        self.assertIn("Exam-heavy", type4["effective_tag_labels"])
        self.assertIn("No lab", type4["effective_tag_labels"])
        self.assertIn("Continuous-assessment heavy", type8["effective_tag_labels"])

    def test_manual_overrides_remain_separate_from_derived_profile(self):
        meta = self.type_courses[2].advising_meta
        meta.advisory_tags = ["HISTORICALLY_DIFFICULT"]
        meta.manual_removed_tags = ["LAB_HEAVY"]
        meta.manual_notes = "Requires close time management."
        meta.save(update_fields=["advisory_tags", "manual_removed_tags", "manual_notes", "updated_at"])

        profile = course_advising_profile_service.get_course_profile(self.type_courses[2].pk)

        self.assertIn("LAB_HEAVY", profile["advisory_tags"])
        self.assertIn("HISTORICALLY_DIFFICULT", profile["manual_tags"])
        self.assertNotIn("LAB_HEAVY", profile["effective_tags"])
        self.assertEqual(profile["manual_notes"], "Requires close time management.")

    def test_semester_load_summary_counts_profile_shapes(self):
        summary = course_advising_profile_service.summarize_semester_load(
            [self.type_courses[4], self.type_courses[4], self.type_courses[3]]
        )
        self.assertEqual(summary["counts"]["exam_heavy"], 2)
        self.assertEqual(summary["counts"]["no_final"], 1)
        self.assertEqual(summary["load_shape"], "Exam-dominant")

    def test_workspace_shows_course_profile_labels(self):
        student = self._make_profile(student_id="12J9002")
        self._login()

        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Transcript History")
        self.assertNotContains(response, "Exam-heavy")

    def test_projection_screen_shows_load_summary_and_tags(self):
        student = self._make_profile(student_id="12J9003")
        self._login()

        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.first()
        self.assertIsNotNone(projection)
        response = self.client.get(
            reverse(
                "advising_projection_student_detail",
                args=[run.pk, projection.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Projected load shape")
        self.assertContains(response, "Exam-heavy")
