import json
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.action_services import create_or_update_action
from apps.advising.ai_services import (
    AdvisingAIContextBuilder,
    generate_action_draft,
    generate_projection_commentary,
    generate_student_ai_bundle,
)
from apps.advising.models import AdvisingAIOutput, AdvisingStudentProfile, CourseAdvisingMeta, CurriculumPlan, CurriculumPlanCourse, ProjectionRun, RuleValue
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


def _fake_openai_completion(*, messages, purpose):
    from tests.test_advising_ai_privacy import mock_advising_openai_json

    return mock_advising_openai_json(messages=messages, purpose=purpose)


class AdvisingAITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_AI", name="Lecturer")
        cls.advisor = User.objects.create_user(
            username="advising_ai_advisor",
            email="advising_ai@example.com",
            password="advising-ai-pass",
            first_name="AI",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="AI Advisor",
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
        RuleValue.objects.filter(
            policy_version=cls.policy,
            rule_definition__group__code="level_mixing",
            from_level="DIPLOMA",
            to_level="ADVANCED_DIPLOMA",
        ).update(json_value={"allowed": False, "minimum_gpa": 2.0}, needs_review=False)
        RuleValue.objects.filter(policy_version=cls.policy, rule_definition__group__code="prerequisite_coreg").update(
            json_value={
                "scope_label": "General",
                "same_semester_prerequisite_exception_allowed": False,
                "theory_practical_advised_together": False,
                "special_approval_required": False,
            },
            needs_review=False,
        )

        cls.course_math = Course.objects.create(code="MATH1202", title="Calculus 1", credit_hours=3, course_type=4, specialization="Computer Engineering", unit="EECE")
        cls.course_prog = Course.objects.create(code="EGCO1130", title="Programming", credit_hours=3, course_type=1, specialization="Computer Engineering", unit="EECE")
        cls.course_next = Course.objects.create(code="EGCO2210", title="Networks", credit_hours=3, course_type=4, specialization="Computer Engineering", unit="EECE")
        CourseAdvisingMeta.objects.create(course=cls.course_math, offered_in_fall=True, offered_in_spring=True)
        CourseAdvisingMeta.objects.create(course=cls.course_prog, offered_in_fall=True, offered_in_spring=True)
        CourseAdvisingMeta.objects.create(course=cls.course_next, offered_in_fall=True, offered_in_spring=True)
        cls.course_next.prerequisites.add(cls.course_math)

        cls.plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="2026",
            title="CE 2026",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )
        CurriculumPlanCourse.objects.create(plan=cls.plan, course=cls.course_math, level_bucket="Diploma", semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1, recommended_semester="Semester 1", requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION, display_order=1)
        CurriculumPlanCourse.objects.create(plan=cls.plan, course=cls.course_prog, level_bucket="Diploma", semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1, recommended_semester="Semester 1", requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION, display_order=2)
        CurriculumPlanCourse.objects.create(plan=cls.plan, course=cls.course_next, level_bucket="Advanced Diploma", semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_2, recommended_semester="Semester 2", requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION, display_order=3)

    def _make_student(self, student_id="32J9901"):
        transcript_text = "\n".join(
            [
                f"Student No : {student_id} Department : Engineering",
                "Student Name : AI Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "MATH1202 CALCULUS 1 3 F 0 F",
                "EGCO1130 PROGRAMMING 3 B 3.0 P",
            ]
        )
        artifact = Artifact.objects.create(
            artifact_type="ADVISING_TRANSCRIPT_PDF",
            uploaded_by=self.advisor,
            file=ContentFile(_pdf_bytes(transcript_text.splitlines()), name=f"{student_id}.pdf"),
            original_name=f"{student_id}.pdf",
            metadata={"student_id": student_id},
        )
        student = AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id=student_id,
            student_name="AI Student",
            specialization="Computer Engineering",
            academic_level="Diploma",
            level="Diploma",
            status_code="ACTIVE",
            current_semester_label="2026 Fall",
            cumulative_gpa="2.10",
            semester_gpa="1.90",
            level_gpa="2.05",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"student_name": "AI Student", "student_id": student_id, "program": "Computer Engineering", "level": "Diploma"},
        )
        return student, transcript_text

    def test_ai_context_builder_is_grounded_and_deidentified(self):
        student, transcript_text = self._make_student("32J9902")
        bundle = AdvisingAIContextBuilder().build_student_bundle(
            student=student,
            transcript_text=transcript_text,
            parsed_summary=student.transcript_summary_json,
        )
        payload = json.dumps(bundle)
        self.assertNotIn("AI Student", payload)
        self.assertNotIn("32J9902", payload)
        self.assertIn("rule_results", bundle)
        self.assertIn("history_summary", bundle)
        self.assertIn("transcript_evidence", bundle)

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("apps.advising.ai_services._openai_chat_completion", side_effect=_fake_openai_completion)
    def test_student_ai_bundle_uses_grounded_outputs_and_mirrors_profile(self, _mock_completion):
        student, transcript_text = self._make_student("32J9903")
        outputs = generate_student_ai_bundle(student=student, transcript_text=transcript_text, parsed_summary=student.transcript_summary_json, force=True)
        student.refresh_from_db()

        self.assertEqual(outputs[AdvisingAIOutput.TYPE_STUDENT_INSIGHT].status, AdvisingAIOutput.STATUS_READY)
        self.assertEqual(student.analysis_status, "READY")
        self.assertIn("network", student.analysis_json["insight_summary"].lower())
        self.assertTrue(student.analysis_json["advisor_talking_points"])

    @override_settings(OPENAI_API_KEY="")
    def test_ai_bundle_marks_not_configured_when_api_missing(self):
        student, transcript_text = self._make_student("32J9904")
        outputs = generate_student_ai_bundle(student=student, transcript_text=transcript_text, parsed_summary=student.transcript_summary_json, force=True)
        self.assertEqual(outputs[AdvisingAIOutput.TYPE_STUDENT_INSIGHT].status, AdvisingAIOutput.STATUS_NOT_CONFIGURED)

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("apps.advising.ai_services._openai_chat_completion", side_effect=_fake_openai_completion)
    def test_projection_commentary_generation_path(self, _mock_completion):
        student, _transcript_text = self._make_student("32J9905")
        run = generate_projection_run(advisor=self.advisor, target_term=ProjectionRun.TERM_FALL)
        projection = run.student_projections.get(student=student)
        commentary = generate_projection_commentary(projection=projection, force=True)
        self.assertEqual(commentary.status, AdvisingAIOutput.STATUS_READY)
        self.assertIn("exam-heavy", commentary.content_json["projection_commentary"].lower())

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("apps.advising.ai_services._openai_chat_completion", side_effect=_fake_openai_completion)
    def test_action_drafting_generation_path(self, _mock_completion):
        student, transcript_text = self._make_student("32J9906")
        generate_student_ai_bundle(student=student, transcript_text=transcript_text, parsed_summary=student.transcript_summary_json, force=True)
        action = create_or_update_action(
            student=student,
            actor=self.advisor,
            cleaned_data={
                "action_type": "MEETING",
                "title": "Advising meeting",
                "summary": "Discussed performance",
                "student_reason": "",
                "advisor_remarks": "",
                "concerns_discussed": "Math difficulty",
                "agreed_actions": "Attend support sessions",
                "undertaking_reason": "",
                "undertaking_trigger": "",
                "escalation_reason": "",
                "recommended_decision": "",
                "notes": "",
                "next_step": "Follow up next month",
                "meeting_date": None,
                "meeting_mode": "",
                "follow_up_date": None,
                "due_date": None,
                "assigned_to": None,
                "escalated_to": "",
                "urgency": "MEDIUM",
                "typed_student_name": "",
                "typed_advisor_name": "",
                "acknowledgment_checked": False,
                "courses": [],
                "include_rule_snapshot": True,
                "structured_payload_json": {},
            },
        )
        draft = generate_action_draft(action=action, force=True)
        self.assertEqual(draft.status, AdvisingAIOutput.STATUS_READY)
        self.assertIn("recovery", draft.content_json["draft_summary"].lower())

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("apps.advising.ai_services._openai_chat_completion", side_effect=_fake_openai_completion)
    def test_student_ai_outputs_mark_stale_after_action_change(self, _mock_completion):
        student, transcript_text = self._make_student("32J9907")
        outputs = generate_student_ai_bundle(student=student, transcript_text=transcript_text, parsed_summary=student.transcript_summary_json, force=True)
        self.assertFalse(outputs[AdvisingAIOutput.TYPE_STUDENT_INSIGHT].stale)

        create_or_update_action(
            student=student,
            actor=self.advisor,
            cleaned_data={
                "action_type": "GENERAL",
                "title": "General action",
                "summary": "Needs follow-up",
                "student_reason": "",
                "advisor_remarks": "",
                "concerns_discussed": "",
                "agreed_actions": "",
                "undertaking_reason": "",
                "undertaking_trigger": "",
                "escalation_reason": "",
                "recommended_decision": "",
                "notes": "",
                "next_step": "",
                "meeting_date": None,
                "meeting_mode": "",
                "follow_up_date": None,
                "due_date": None,
                "assigned_to": None,
                "escalated_to": "",
                "urgency": "MEDIUM",
                "typed_student_name": "",
                "typed_advisor_name": "",
                "acknowledgment_checked": False,
                "courses": [],
                "include_rule_snapshot": True,
                "structured_payload_json": {},
            },
        )
        for item in AdvisingAIOutput.objects.filter(student=student, output_type=AdvisingAIOutput.TYPE_STUDENT_INSIGHT):
            self.assertTrue(item.stale)
        student.refresh_from_db()
        self.assertEqual(student.analysis_status, "STALE")
