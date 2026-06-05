from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.evaluation_engine import RuleEvaluationEngine
from apps.advising.evaluation_persistence import evaluate_student_profile, get_latest_evaluation_run, is_evaluation_stale
from apps.advising.models import AdvisingStudentProfile, CourseAdvisingMeta, CurriculumPlan, CurriculumPlanCourse, RuleValue, StudentRuleEvaluationRun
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


class AdvisingEvaluationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.advisor = User.objects.create_user(
            username="advisor_eval",
            email="advisor_eval@example.com",
            password="eval-pass",
            first_name="Eval",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Eval Advisor",
            email=cls.advisor.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )

        cls.prereq_course = Course.objects.create(code="EGCO2120", title="Digital Logic Design", specialization="Computer Engineering", unit="EECE")
        cls.target_course = Course.objects.create(code="EGCO2210", title="Computer Networks", specialization="Computer Engineering", unit="EECE")
        cls.target_course.prerequisites.add(cls.prereq_course)
        cls.extra_course = Course.objects.create(code="EGCO2110", title="Programming 2", specialization="Computer Engineering", unit="EECE")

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
            course=cls.prereq_course,
            level_bucket="Diploma",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=1,
        )
        CurriculumPlanCourse.objects.create(
            plan=cls.plan,
            course=cls.target_course,
            level_bucket="Advanced Diploma",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_2,
            recommended_semester="Semester 2",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=2,
        )

        cls.policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        cls._configure_policy_rows()

    @classmethod
    def _configure_policy_rows(cls):
        def update_group(group_code, matcher, payload):
            value = cls.policy_version.rule_values.filter(rule_definition__group__code=group_code, **matcher).get()
            value.json_value.update(payload)
            value.needs_review = False
            value.note = "Test-configured deterministic rule."
            value.save(update_fields=["json_value", "needs_review", "note", "updated_at"])

        update_group("english_progression", {"scope_value": "Diploma to Advanced Diploma"}, {
            "minimum_earned_credit_hours": 6,
            "gpa_basis": "level_cgpa",
            "minimum_gpa": 2.0,
            "english_required": True,
            "english_requirement_type": "ielts",
            "english_operator": "IELTS_ONLY",
            "minimum_ielts_score": 5.0,
        })
        update_group("english_progression", {"scope_value": "Bachelor completion"}, {
            "minimum_earned_credit_hours": 120,
            "gpa_basis": "overall_cgpa",
            "minimum_gpa": 2.0,
            "english_required": False,
            "english_requirement_type": "none",
            "english_operator": "NONE",
        })
        update_group("level_mixing", {"from_level": "DSY", "to_level": "ADVANCED_DIPLOMA"}, {
            "allowed": True,
            "minimum_gpa": 2.5,
            "gpa_basis": "level_cgpa",
            "english_required": True,
            "english_requirement_type": "ielts",
            "english_operator": "IELTS_ONLY",
            "minimum_ielts_score": 5.0,
        })
        update_group("study_duration", {"scope_value": "DIPLOMA"}, {
            "level": "DIPLOMA",
            "maximum_study_years": 2,
            "warning_threshold": 3,
            "escalation_threshold": 4,
        })
        update_group("withdrawal", {"scope_value": "Diploma"}, {
            "maximum_withdrawals_allowed": 2,
            "limit_basis": "current_level",
            "withdrawal_deadline_week": 8,
            "applies_in_fall": True,
            "applies_in_spring": True,
            "applies_in_summer": False,
            "mixed_level_lower_course_withdrawal_blocked": False,
        })
        update_group("postponement", {}, {
            "maximum_standard_postponements": 2,
            "allows_consecutive_postponements": True,
            "allows_nonconsecutive_postponements": True,
            "limit_basis": "university_period_total",
            "postponement_deadline_week": 10,
            "applies_in_fall": True,
            "applies_in_spring": True,
            "applies_in_summer": False,
            "exceptional_third_postponement_allowed": True,
            "exceptional_circumstances_required": True,
            "exceptional_approval_body": "branch_council",
            "allowance_paid_during_postponement": False,
            "next_semester_status_update_required": True,
            "counts_toward_maximum_study_duration": True,
        })
        update_group("prerequisite_coreg", {}, {
            "same_semester_prerequisite_exception_allowed": True,
            "prerequisite_must_have_been_attempted_before": True,
            "prerequisite_must_be_failed_or_not_passed": True,
            "applies_to_all_courses": True,
            "applies_to_tagged_courses_only": False,
            "theory_practical_pairing_required": False,
            "pairing_enforcement_mode": "soft_warning",
            "special_approval_required": True,
            "approval_scope": "both",
            "block_invalid_prerequisite_selection": True,
            "warn_on_missing_theory_practical_pair": True,
            "allow_registrar_override": True,
        })
        update_group("probation_undertaking", {"scope_value": "Probation undertaking"}, {
            "applies_to_probation_students": True,
            "applies_to_at_risk_students": False,
            "applies_to_all_students": False,
            "probation_scope_code": "probation_undertaking",
            "undertaking_required": True,
            "undertaking_timing": "before_registration_finalization",
            "special_follow_up_required": True,
            "monitoring_required": True,
            "monitoring_body": "student_progression_committee",
            "advisory_severity": "high",
            "escalation_required": False,
        })
        update_group("probation_undertaking", {"scope_value": "At-risk monitoring"}, {
            "applies_to_probation_students": False,
            "applies_to_at_risk_students": True,
            "applies_to_all_students": False,
            "probation_scope_code": "at_risk_monitoring",
            "undertaking_required": False,
            "undertaking_timing": "",
            "special_follow_up_required": True,
            "monitoring_required": True,
            "monitoring_body": "student_progression_committee",
            "advisory_severity": "medium",
            "escalation_required": False,
        })
        update_group("repeat_to_improve", {"scope_value": "General"}, {
            "repeat_passed_course_allowed": True,
            "undertaking_required": False,
            "approval_required": True,
            "repeated_passed_course_withdrawal_blocked": True,
        })

    def _make_profile(self, *, student_id, ielts_score=None, cumulative_gpa="3.00", level_gpa="3.10", intake_semester="2024 Fall", current_semester_label="2025 Fall", probation=False, transcript_lines=None):
        artifact = None
        if transcript_lines:
            artifact = Artifact.objects.create(
                artifact_type="ADVISING_TRANSCRIPT_PDF",
                uploaded_by=self.advisor,
                file=ContentFile(_pdf_bytes(transcript_lines), name=f"{student_id}.pdf"),
                original_name=f"{student_id}.pdf",
                metadata={"student_id": student_id},
            )
        return AdvisingStudentProfile.objects.create(
            advisor=self.advisor,
            student_id=student_id,
            student_name=f"Student {student_id}",
            specialization="Computer Engineering",
            academic_level="Diploma",
            level="Diploma",
            current_semester_label=current_semester_label,
            intake_semester=intake_semester,
            cumulative_gpa=cumulative_gpa,
            level_gpa=level_gpa,
            semester_gpa="2.80",
            ielts_score=ielts_score,
            is_on_probation=probation,
            probation_status="Probation" if probation else "",
            latest_transcript_artifact=artifact,
            transcript_summary_json={"latest_semester": current_semester_label, "program": "Computer Engineering"},
        )

    def test_engine_returns_pass_for_clearly_eligible_student(self):
        student = self._make_profile(
            student_id="12J2001",
            ielts_score="6.0",
            intake_semester="2024 Fall",
            current_semester_label="2024 Spring",
            transcript_lines=[
                "Student No : 12J2001 Department : Engineering",
                "Student Name : Eligible Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)

        self.assertEqual(evaluation.overall_status, "CLEAR")
        self.assertEqual(next(item for item in evaluation.results if item.rule_code == "english_requirement").status, "PASS")
        progression = next(item for item in evaluation.results if item.rule_code == "progression_eligibility")
        self.assertEqual(progression.status, "PASS")
        self.assertEqual(progression.data_used["progression_status"], "ELIGIBLE")
        self.assertEqual(progression.data_used["credit_check_status"], "MET")
        self.assertEqual(progression.data_used["gpa_check_status"], "MET")
        self.assertEqual(progression.data_used["english_check_status"], "MET")

    def test_engine_blocks_student_by_english_requirement(self):
        student = self._make_profile(
            student_id="12J2002",
            ielts_score="4.5",
            transcript_lines=[
                "Student No : 12J2002 Department : Engineering",
                "Student Name : English Blocked Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)

        self.assertEqual(next(item for item in evaluation.results if item.rule_code == "english_requirement").status, "BLOCK")
        progression = next(item for item in evaluation.results if item.rule_code == "progression_eligibility")
        self.assertEqual(progression.status, "BLOCK")
        self.assertEqual(progression.data_used["progression_status"], "NOT_ELIGIBLE")
        self.assertEqual(evaluation.overall_status, "BLOCKED")

    def test_engine_blocks_student_by_gpa(self):
        student = self._make_profile(
            student_id="12J2003",
            ielts_score="6.5",
            cumulative_gpa="2.10",
            level_gpa="1.90",
            transcript_lines=[
                "Student No : 12J2003 Department : Engineering",
                "Student Name : GPA Blocked Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 C 2.0 P",
                "EGCO2110 PROGRAMMING 2 3 C 2.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        progression = next(item for item in evaluation.results if item.rule_code == "progression_eligibility")

        self.assertEqual(progression.status, "BLOCK")
        self.assertEqual(progression.data_used["gpa_check_status"], "NOT_MET")
        self.assertIn("below the required", progression.detailed_reason)

    def test_engine_blocks_student_by_credits(self):
        student = self._make_profile(
            student_id="12J2090",
            ielts_score="6.5",
            cumulative_gpa="3.10",
            level_gpa="3.00",
            transcript_lines=[
                "Student No : 12J2090 Department : Engineering",
                "Student Name : Credit Blocked Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        progression = next(item for item in evaluation.results if item.rule_code == "progression_eligibility")

        self.assertEqual(progression.status, "BLOCK")
        self.assertEqual(progression.data_used["credit_check_status"], "NOT_MET")
        self.assertEqual(progression.data_used["progression_status"], "NOT_ELIGIBLE")

    def test_engine_returns_unknown_for_missing_english_data(self):
        student = self._make_profile(
            student_id="12J2004",
            ielts_score=None,
            intake_semester="2024 Fall",
            current_semester_label="2024 Spring",
            transcript_lines=[
                "Student No : 12J2004 Department : Engineering",
                "Student Name : Missing English Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)

        self.assertEqual(next(item for item in evaluation.results if item.rule_code == "english_requirement").status, "UNKNOWN")
        progression = next(item for item in evaluation.results if item.rule_code == "progression_eligibility")
        self.assertEqual(progression.status, "UNKNOWN")
        self.assertEqual(progression.data_used["progression_status"], "PENDING")
        self.assertEqual(evaluation.overall_status, "NEEDS_REVIEW")

    def test_progression_uses_overall_cgpa_for_completion_rule(self):
        student = self._make_profile(
            student_id="12J2091",
            cumulative_gpa="2.10",
            level_gpa="1.20",
            transcript_lines=[
                "Student No : 12J2091 Department : Engineering",
                "Student Name : Completion Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 60 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 60 B+ 3.3 P",
            ],
        )
        student.academic_level = "Bachelor"
        student.level = "Bachelor"
        student.ielts_score = None
        student.save(update_fields=["academic_level", "level", "ielts_score", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        progression = next(item for item in evaluation.results if item.rule_code == "progression_eligibility")

        self.assertEqual(progression.status, "PASS")
        self.assertEqual(progression.data_used["gpa_basis"], "overall_cgpa")
        self.assertEqual(progression.data_used["gpa_value_used"], "2.10")
        self.assertEqual(progression.data_used["progression_status"], "COMPLETION_READY")

    def test_level_mixing_allows_student_when_requirements_are_met(self):
        value = self.policy_version.rule_values.get(rule_definition__group__code="level_mixing", from_level="DSY", to_level="ADVANCED_DIPLOMA")
        value.json_value.update(
            {
                "minimum_gpa": 2.5,
                "gpa_basis": "level_cgpa",
                "english_required": True,
                "english_requirement_type": "ielts",
                "english_operator": "IELTS_ONLY",
                "minimum_ielts_score": 5.0,
            }
        )
        value.save(update_fields=["json_value", "updated_at"])

        student = self._make_profile(
            student_id="12J2092",
            ielts_score="6.0",
            level_gpa="2.80",
            cumulative_gpa="2.10",
            transcript_lines=[
                "Student No : 12J2092 Department : Engineering",
                "Student Name : DSY Mixing Allowed Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )
        student.academic_level = "DSY"
        student.level = "DSY"
        student.save(update_fields=["academic_level", "level", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        level_mixing = next(item for item in evaluation.results if item.rule_code == "level_mixing")

        self.assertEqual(level_mixing.status, "PASS")
        self.assertEqual(level_mixing.data_used["level_mixing_status"], "ALLOWED")
        self.assertEqual(level_mixing.data_used["level_mixing_display"], "Allowed")
        self.assertEqual(level_mixing.data_used["gpa_check_status"], "MET")
        self.assertEqual(level_mixing.data_used["english_check_status"], "MET")

    def test_level_mixing_blocks_student_by_gpa(self):
        value = self.policy_version.rule_values.get(rule_definition__group__code="level_mixing", from_level="DSY", to_level="ADVANCED_DIPLOMA")
        value.json_value.update(
            {
                "minimum_gpa": 2.5,
                "gpa_basis": "level_cgpa",
                "english_required": True,
                "english_requirement_type": "ielts",
                "english_operator": "IELTS_ONLY",
                "minimum_ielts_score": 5.0,
            }
        )
        value.save(update_fields=["json_value", "updated_at"])

        student = self._make_profile(
            student_id="12J2093",
            ielts_score="6.0",
            level_gpa="2.10",
            cumulative_gpa="3.10",
            transcript_lines=[
                "Student No : 12J2093 Department : Engineering",
                "Student Name : DSY Mixing GPA Block Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )
        student.academic_level = "DSY"
        student.level = "DSY"
        student.save(update_fields=["academic_level", "level", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        level_mixing = next(item for item in evaluation.results if item.rule_code == "level_mixing")

        self.assertEqual(level_mixing.status, "BLOCK")
        self.assertEqual(level_mixing.data_used["level_mixing_status"], "NOT_ALLOWED")
        self.assertEqual(level_mixing.data_used["gpa_check_status"], "NOT_MET")

    def test_level_mixing_is_pending_when_english_evidence_is_missing(self):
        value = self.policy_version.rule_values.get(rule_definition__group__code="level_mixing", from_level="DSY", to_level="ADVANCED_DIPLOMA")
        value.json_value.update(
            {
                "minimum_gpa": 2.5,
                "gpa_basis": "level_cgpa",
                "english_required": True,
                "english_requirement_type": "either",
                "english_operator": "IELTS_OR_FDL4",
                "minimum_ielts_score": None,
                "minimum_fdl4_score": None,
            }
        )
        value.save(update_fields=["json_value", "updated_at"])

        student = self._make_profile(
            student_id="12J2094",
            ielts_score=None,
            level_gpa="2.90",
            cumulative_gpa="3.20",
            transcript_lines=[
                "Student No : 12J2094 Department : Engineering",
                "Student Name : DSY Mixing Pending English Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )
        student.academic_level = "DSY"
        student.level = "DSY"
        student.eligibility_status = ""
        student.save(update_fields=["academic_level", "level", "eligibility_status", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        level_mixing = next(item for item in evaluation.results if item.rule_code == "level_mixing")

        self.assertEqual(level_mixing.status, "UNKNOWN")
        self.assertEqual(level_mixing.data_used["level_mixing_status"], "PENDING")
        self.assertEqual(level_mixing.data_used["english_check_status"], "MISSING_DATA")

    def test_level_mixing_returns_no_rule_when_no_matching_row_exists(self):
        student = self._make_profile(
            student_id="12J2095",
            ielts_score="6.0",
            level_gpa="3.00",
            cumulative_gpa="3.00",
            transcript_lines=[
                "Student No : 12J2095 Department : Engineering",
                "Student Name : Diploma No Mixing Rule Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )
        student.academic_level = "Bachelor"
        student.level = "Bachelor"
        student.save(update_fields=["academic_level", "level", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        level_mixing = next(item for item in evaluation.results if item.rule_code == "level_mixing")

        self.assertEqual(level_mixing.data_used["level_mixing_status"], "NO_RULE")
        self.assertEqual(level_mixing.data_used["level_mixing_display"], "No rule")

    def test_level_mixing_finds_dsy_row_when_profile_says_diploma_not_dsy(self):
        """Transcripts and cards often store 'Diploma' / 'Diploma Second Year'; policy uses from_level DSY."""
        student = self._make_profile(
            student_id="12J2095b",
            ielts_score="6.0",
            level_gpa="2.80",
            cumulative_gpa="2.10",
            transcript_lines=[
                "Student No : 12J2095b Department : Engineering",
                "Student Name : Plain Diploma Label Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )
        student.academic_level = "Diploma Second Year"
        student.level = "Diploma Second Year"
        student.save(update_fields=["academic_level", "level", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        level_mixing = next(item for item in evaluation.results if item.rule_code == "level_mixing")

        self.assertEqual(level_mixing.data_used["level_mixing_status"], "ALLOWED")
        self.assertEqual(level_mixing.data_used["current_level"], "DSY")

    def test_level_mixing_respects_configured_gpa_basis(self):
        value = self.policy_version.rule_values.get(rule_definition__group__code="level_mixing", from_level="ADVANCED_DIPLOMA", to_level="BACHELOR")
        value.json_value.update(
            {
                "minimum_gpa": 2.75,
                "gpa_basis": "overall_cgpa",
                "english_required": False,
                "english_requirement_type": "none",
                "english_operator": "NONE",
            }
        )
        value.save(update_fields=["json_value", "updated_at"])

        student = self._make_profile(
            student_id="12J2096",
            ielts_score=None,
            level_gpa="2.10",
            cumulative_gpa="2.90",
            transcript_lines=[
                "Student No : 12J2096 Department : Engineering",
                "Student Name : AD Mixing GPA Basis Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )
        student.academic_level = "Advanced Diploma"
        student.level = "Advanced Diploma"
        student.save(update_fields=["academic_level", "level", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        level_mixing = next(item for item in evaluation.results if item.rule_code == "level_mixing")

        self.assertEqual(level_mixing.status, "PASS")
        self.assertEqual(level_mixing.data_used["gpa_basis"], "overall_cgpa")
        self.assertEqual(level_mixing.data_used["gpa_value_used"], "2.90")

    def test_study_duration_warning_is_returned(self):
        student = self._make_profile(
            student_id="12J2005",
            ielts_score="6.0",
            intake_semester="2024 Fall",
            current_semester_label="2025 Fall",
            transcript_lines=[
                "Student No : 12J2005 Department : Engineering",
                "Student Name : Duration Warning Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        duration = next(item for item in evaluation.results if item.rule_code == "study_duration")

        self.assertEqual(duration.status, "WARN")
        self.assertEqual(duration.data_used["study_duration_status"], "WARNING")
        self.assertEqual(duration.data_used["regular_semesters_used"], 3)

    def test_study_duration_normal_case_is_within_limit(self):
        student = self._make_profile(
            student_id="12J2010",
            ielts_score="6.0",
            intake_semester="2024 Fall",
            current_semester_label="2024 Spring",
            transcript_lines=[
                "Student No : 12J2010 Department : Engineering",
                "Student Name : Duration Normal Specialization : Computer Engineering",
                "Semester : 2025 Spring",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        duration = next(item for item in evaluation.results if item.rule_code == "study_duration")

        self.assertEqual(duration.status, "PASS")
        self.assertEqual(duration.data_used["study_duration_status"], "NORMAL")
        self.assertEqual(duration.data_used["regular_semesters_used"], 2)

    def test_study_duration_critical_case_hits_escalation_threshold(self):
        student = self._make_profile(
            student_id="12J2011",
            ielts_score="6.0",
            intake_semester="2024 Fall",
            current_semester_label="2025 Spring",
            transcript_lines=[
                "Student No : 12J2011 Department : Engineering",
                "Student Name : Duration Critical Specialization : Computer Engineering",
                "Semester : 2026 Spring",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        duration = next(item for item in evaluation.results if item.rule_code == "study_duration")

        self.assertEqual(duration.status, "BLOCK")
        self.assertEqual(duration.data_used["study_duration_status"], "CRITICAL")
        self.assertEqual(duration.data_used["regular_semesters_used"], 4)

    def test_study_duration_exceeded_case_goes_beyond_maximum(self):
        student = self._make_profile(
            student_id="12J2012",
            ielts_score="6.0",
            intake_semester="2024 Fall",
            current_semester_label="2026 Fall",
            transcript_lines=[
                "Student No : 12J2012 Department : Engineering",
                "Student Name : Duration Exceeded Specialization : Computer Engineering",
                "Semester : 2026 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        duration = next(item for item in evaluation.results if item.rule_code == "study_duration")

        self.assertEqual(duration.status, "BLOCK")
        self.assertEqual(duration.data_used["study_duration_status"], "EXCEEDED")
        self.assertEqual(duration.data_used["regular_semesters_used"], 5)

    def test_study_duration_is_pending_without_start_term(self):
        student = self._make_profile(
            student_id="12J2013",
            ielts_score="6.0",
            intake_semester="",
            current_semester_label="2025 Fall",
            transcript_lines=[
                "Student No : 12J2013 Department : Engineering",
                "Student Name : Duration Pending Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        duration = next(item for item in evaluation.results if item.rule_code == "study_duration")

        self.assertEqual(duration.status, "UNKNOWN")
        self.assertEqual(duration.data_used["study_duration_status"], "PENDING")

    def test_study_duration_does_not_count_summer_as_regular_semester(self):
        student = self._make_profile(
            student_id="12J2014",
            ielts_score="6.0",
            intake_semester="2024 Fall",
            current_semester_label="2024 Summer",
            transcript_lines=[
                "Student No : 12J2014 Department : Engineering",
                "Student Name : Duration Summer Specialization : Computer Engineering",
                "Semester : 2025 Summer",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        duration = next(item for item in evaluation.results if item.rule_code == "study_duration")

        self.assertEqual(duration.data_used["regular_semesters_used"], 2)

    def test_study_duration_selects_policy_row_by_academic_level(self):
        ad_row = self.policy_version.rule_values.get(rule_definition__group__code="study_duration", scope_value="ADVANCED_DIPLOMA")
        ad_row.json_value.update(
            {
                "level": "ADVANCED_DIPLOMA",
                "maximum_study_years": 5,
                "warning_threshold": 7,
                "escalation_threshold": 8,
            }
        )
        ad_row.save(update_fields=["json_value", "updated_at"])

        student = self._make_profile(
            student_id="12J2015",
            ielts_score="6.0",
            intake_semester="2024 Fall",
            current_semester_label="2025 Spring",
            transcript_lines=[
                "Student No : 12J2015 Department : Engineering",
                "Student Name : Duration AD Policy Specialization : Computer Engineering",
                "Semester : 2026 Spring",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )
        student.academic_level = "Advanced Diploma"
        student.level = "Advanced Diploma"
        student.save(update_fields=["academic_level", "level", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        duration = next(item for item in evaluation.results if item.rule_code == "study_duration")

        self.assertEqual(duration.status, "PASS")
        self.assertEqual(duration.data_used["maximum_regular_semesters"], 10)
        self.assertEqual(duration.data_used["regular_semesters_used"], 4)

    def test_repeat_to_improve_not_allowed_when_policy_blocks_it(self):
        row = self.policy_version.rule_values.get(rule_definition__group__code="repeat_to_improve")
        row.json_value.update(
            {
                "repeat_passed_course_allowed": False,
                "approval_required": True,
                "undertaking_required": True,
                "repeated_passed_course_withdrawal_blocked": True,
            }
        )
        row.save(update_fields=["json_value", "updated_at"])
        student = self._make_profile(student_id="12J2020", transcript_lines=["Semester : 2025 Fall", "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        repeat_item = next(item for item in evaluation.results if item.rule_code == "repeat_to_improve")

        self.assertEqual(repeat_item.status, "BLOCK")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_status"], "NOT_ALLOWED")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_display"], "Not allowed")

    def test_repeat_to_improve_allowed_with_approval(self):
        row = self.policy_version.rule_values.get(rule_definition__group__code="repeat_to_improve")
        row.json_value.update(
            {
                "repeat_passed_course_allowed": True,
                "approval_required": True,
                "undertaking_required": False,
                "repeated_passed_course_withdrawal_blocked": True,
            }
        )
        row.save(update_fields=["json_value", "updated_at"])
        student = self._make_profile(student_id="12J2021", transcript_lines=["Semester : 2025 Fall", "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        repeat_item = next(item for item in evaluation.results if item.rule_code == "repeat_to_improve")

        self.assertEqual(repeat_item.status, "INFO")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_status"], "ALLOWED_WITH_APPROVAL")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_display"], "Allowed with approval")

    def test_repeat_to_improve_allowed_with_undertaking(self):
        row = self.policy_version.rule_values.get(rule_definition__group__code="repeat_to_improve")
        row.json_value.update(
            {
                "repeat_passed_course_allowed": True,
                "approval_required": False,
                "undertaking_required": True,
                "repeated_passed_course_withdrawal_blocked": True,
            }
        )
        row.save(update_fields=["json_value", "updated_at"])
        student = self._make_profile(student_id="12J2022", transcript_lines=["Semester : 2025 Fall", "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        repeat_item = next(item for item in evaluation.results if item.rule_code == "repeat_to_improve")

        self.assertEqual(repeat_item.status, "INFO")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_status"], "ALLOWED_WITH_UNDERTAKING")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_display"], "Allowed with undertaking")

    def test_repeat_to_improve_allowed_with_approval_and_undertaking(self):
        row = self.policy_version.rule_values.get(rule_definition__group__code="repeat_to_improve")
        row.json_value.update(
            {
                "repeat_passed_course_allowed": True,
                "approval_required": True,
                "undertaking_required": True,
                "repeated_passed_course_withdrawal_blocked": True,
            }
        )
        row.save(update_fields=["json_value", "updated_at"])
        student = self._make_profile(student_id="12J2023", transcript_lines=["Semester : 2025 Fall", "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        repeat_item = next(item for item in evaluation.results if item.rule_code == "repeat_to_improve")

        self.assertEqual(repeat_item.status, "INFO")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_status"], "ALLOWED_WITH_APPROVAL_AND_UNDERTAKING")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_display"], "Allowed with approval and undertaking")

    def test_repeat_to_improve_returns_pending_for_incomplete_policy(self):
        row = self.policy_version.rule_values.get(rule_definition__group__code="repeat_to_improve")
        row.json_value.update(
            {
                "repeat_passed_course_allowed": True,
                "approval_required": None,
                "undertaking_required": True,
                "repeated_passed_course_withdrawal_blocked": True,
            }
        )
        row.save(update_fields=["json_value", "updated_at"])
        student = self._make_profile(student_id="12J2024", transcript_lines=["Semester : 2025 Fall", "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        repeat_item = next(item for item in evaluation.results if item.rule_code == "repeat_to_improve")

        self.assertEqual(repeat_item.status, "UNKNOWN")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_status"], "PENDING")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_display"], "Pending")

    def test_repeat_to_improve_returns_no_rule_when_policy_row_missing(self):
        self.policy_version.rule_values.filter(rule_definition__group__code="repeat_to_improve").delete()
        student = self._make_profile(student_id="12J2025", transcript_lines=["Semester : 2025 Fall", "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        repeat_item = next(item for item in evaluation.results if item.rule_code == "repeat_to_improve")

        self.assertEqual(repeat_item.status, "INFO")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_status"], "NO_RULE")
        self.assertEqual(repeat_item.data_used["repeat_to_improve_display"], "No rule")

    def test_withdrawal_selects_seeded_row_by_level(self):
        student = self._make_profile(
            student_id="12J2026",
            transcript_lines=[
                "Student No : 12J2026 Department : Engineering",
                "Student Name : Withdrawal Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2210 COMPUTER NETWORKS 3 W 0 W",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        withdrawal = next(item for item in evaluation.results if item.rule_code == "withdrawal_allowance")

        self.assertEqual(withdrawal.status, "INFO")
        self.assertEqual(withdrawal.data_used["applicable_withdrawal_scope"], "Diploma")
        self.assertEqual(withdrawal.data_used["maximum_withdrawals_allowed"], 2)
        self.assertEqual(withdrawal.data_used["withdrawals_used"], 1)
        self.assertEqual(withdrawal.data_used["withdrawals_remaining"], 1)

    def test_withdrawal_uses_bachelor_entry_only_special_scope_when_present(self):
        student = self._make_profile(
            student_id="12J2027",
            cumulative_gpa="3.10",
            level_gpa="3.10",
            transcript_lines=[
                "Student No : 12J2027 Department : Engineering",
                "Student Name : Bachelor Entry Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 W 0 W",
                "EGCO2210 COMPUTER NETWORKS 3 W 0 W",
            ],
        )
        student.academic_level = "Bachelor"
        student.level = "Bachelor"
        student.save(update_fields=["academic_level", "level"])

        _, evaluation = RuleEvaluationEngine().evaluate(
            student=student,
            simulation_overrides={"withdrawal_special_scope_code": "bachelor_entry_only", "current_semester_label": "2025 Summer"},
        )
        withdrawal = next(item for item in evaluation.results if item.rule_code == "withdrawal_allowance")

        self.assertEqual(withdrawal.data_used["applicable_withdrawal_scope"], "Bachelor-entry only")
        self.assertEqual(withdrawal.data_used["maximum_withdrawals_allowed"], 4)
        self.assertEqual(withdrawal.data_used["limit_basis"], "cumulative_university_total")
        self.assertEqual(withdrawal.data_used["special_scope_code"], "bachelor_entry_only")
        self.assertEqual(withdrawal.data_used["withdrawal_status"], "NOT_ALLOWED")

    def test_withdrawal_is_pending_when_history_is_missing(self):
        student = self._make_profile(student_id="12J2028", transcript_lines=None)

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        withdrawal = next(item for item in evaluation.results if item.rule_code == "withdrawal_allowance")

        self.assertEqual(withdrawal.status, "UNKNOWN")
        self.assertEqual(withdrawal.data_used["withdrawal_status"], "PENDING")

    def test_withdrawal_returns_no_rule_when_matching_row_is_missing(self):
        self.policy_version.rule_values.filter(rule_definition__group__code="withdrawal", scope_value="Diploma").delete()
        student = self._make_profile(
            student_id="12J2029",
            transcript_lines=[
                "Student No : 12J2029 Department : Engineering",
                "Student Name : No Rule Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 W 0 W",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        withdrawal = next(item for item in evaluation.results if item.rule_code == "withdrawal_allowance")

        self.assertEqual(withdrawal.status, "INFO")
        self.assertEqual(withdrawal.data_used["withdrawal_status"], "NO_RULE")
        self.assertEqual(withdrawal.data_used["withdrawal_display"], "No rule")

    def test_withdrawal_surfaces_mixed_level_restriction_when_relevant(self):
        row = self.policy_version.rule_values.get(rule_definition__group__code="withdrawal", scope_value="Diploma")
        row.json_value.update(
            {
                "mixed_level_lower_course_withdrawal_blocked": True,
                "restriction_note": "Lower-level mixed course cannot be withdrawn.",
            }
        )
        row.save(update_fields=["json_value", "updated_at"])
        student = self._make_profile(
            student_id="12J2030",
            transcript_lines=[
                "Student No : 12J2030 Department : Engineering",
                "Student Name : Mixed Restriction Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 W 0 W",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(
            student=student,
            simulation_overrides={"is_withdrawing_lower_mixed_level_course": True},
        )
        withdrawal = next(item for item in evaluation.results if item.rule_code == "withdrawal_allowance")

        self.assertEqual(withdrawal.status, "BLOCK")
        self.assertEqual(withdrawal.data_used["mixed_level_restriction_status"], "BLOCKED")
        self.assertEqual(withdrawal.data_used["withdrawal_status"], "NOT_ALLOWED")

    def test_postponement_is_pending_when_history_is_missing(self):
        student = self._make_profile(
            student_id="12J20305",
            transcript_lines=[
                "Student No : 12J20305 Department : Engineering",
                "Student Name : Postponement Pending Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        postponement = next(item for item in evaluation.results if item.rule_code == "postponement_allowance")

        self.assertEqual(postponement.status, "UNKNOWN")
        self.assertEqual(postponement.data_used["postponement_status"], "PENDING")
        self.assertTrue(postponement.data_used["counts_toward_study_duration"])
        self.assertFalse(postponement.data_used["allowance_paid_during_postponement"])
        self.assertTrue(postponement.data_used["next_semester_status_update_required"])

    def test_postponement_is_allowed_when_usage_is_below_limit(self):
        student = self._make_profile(
            student_id="12J20306",
            current_semester_label="2025 Fall",
            transcript_lines=[
                "Student No : 12J20306 Department : Engineering",
                "Student Name : Postponement Allowed Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student, simulation_overrides={"postponement_count": 1})
        postponement = next(item for item in evaluation.results if item.rule_code == "postponement_allowance")

        self.assertEqual(postponement.status, "PASS")
        self.assertEqual(postponement.data_used["postponement_status"], "ALLOWED")
        self.assertEqual(postponement.data_used["postponements_used"], 1)
        self.assertEqual(postponement.data_used["postponements_remaining"], 1)

    def test_postponement_returns_exception_route_when_standard_limit_is_reached(self):
        student = self._make_profile(
            student_id="12J20307",
            current_semester_label="2025 Spring",
            transcript_lines=[
                "Student No : 12J20307 Department : Engineering",
                "Student Name : Postponement Exception Specialization : Computer Engineering",
                "Semester : 2025 Spring",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student, simulation_overrides={"postponement_count": 2})
        postponement = next(item for item in evaluation.results if item.rule_code == "postponement_allowance")

        self.assertEqual(postponement.status, "WARN")
        self.assertEqual(postponement.data_used["postponement_status"], "EXCEPTION_ROUTE")
        self.assertTrue(postponement.data_used["exceptional_third_postponement_allowed"])
        self.assertEqual(postponement.data_used["exceptional_approval_body"], "branch_council")

    def test_postponement_returns_not_allowed_when_over_limit_without_route(self):
        row = self.policy_version.rule_values.get(rule_definition__group__code="postponement")
        row.json_value.update(
            {
                "exceptional_third_postponement_allowed": False,
                "exceptional_circumstances_required": False,
            }
        )
        row.save(update_fields=["json_value", "updated_at"])
        student = self._make_profile(
            student_id="12J20308",
            current_semester_label="2025 Fall",
            transcript_lines=[
                "Student No : 12J20308 Department : Engineering",
                "Student Name : Postponement Blocked Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student, simulation_overrides={"postponement_count": 3})
        postponement = next(item for item in evaluation.results if item.rule_code == "postponement_allowance")

        self.assertEqual(postponement.status, "BLOCK")
        self.assertEqual(postponement.data_used["postponement_status"], "NOT_ALLOWED")

    def test_postponement_returns_no_rule_when_policy_row_missing(self):
        self.policy_version.rule_values.filter(rule_definition__group__code="postponement").delete()
        student = self._make_profile(
            student_id="12J20309",
            transcript_lines=[
                "Student No : 12J20309 Department : Engineering",
                "Student Name : Postponement No Rule Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        postponement = next(item for item in evaluation.results if item.rule_code == "postponement_allowance")

        self.assertEqual(postponement.status, "INFO")
        self.assertEqual(postponement.data_used["postponement_status"], "NO_RULE")
        self.assertEqual(postponement.data_used["postponement_display"], "No rule")

    def test_probation_student_requires_undertaking_and_monitoring(self):
        student = self._make_profile(
            student_id="12J2031",
            probation=True,
            transcript_lines=[
                "Student No : 12J2031 Department : Engineering",
                "Student Name : Probation Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 C 2.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        probation = next(item for item in evaluation.results if item.rule_code == "probation_undertaking")

        self.assertEqual(probation.status, "WARN")
        self.assertEqual(probation.data_used["probation_evaluation_status"], "ON_PROBATION")
        self.assertTrue(probation.data_used["undertaking_required"])
        self.assertTrue(probation.data_used["special_follow_up_required"])
        self.assertTrue(probation.data_used["monitoring_required"])
        self.assertEqual(probation.data_used["monitoring_body"], "student_progression_committee")

    def test_at_risk_student_has_monitoring_without_undertaking(self):
        student = self._make_profile(
            student_id="12J2035",
            cumulative_gpa="1.80",
            probation=False,
            transcript_lines=[
                "Student No : 12J2035 Department : Engineering",
                "Student Name : At Risk Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 D 1.0 P",
            ],
        )
        student.semester_gpa = "1.80"
        student.save(update_fields=["semester_gpa", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        probation = next(item for item in evaluation.results if item.rule_code == "probation_undertaking")

        self.assertEqual(probation.data_used["probation_evaluation_status"], "AT_RISK")
        self.assertIs(probation.data_used["undertaking_required"], False)
        self.assertTrue(probation.data_used["monitoring_required"])
        self.assertEqual(probation.data_used["probation_scope_code"], "at_risk_monitoring")

    def test_repeat_to_improve_reasoning_notes_withdrawal_when_repeated_courses(self):
        row = self.policy_version.rule_values.get(rule_definition__group__code="repeat_to_improve")
        row.json_value.update(
            {
                "repeat_passed_course_allowed": True,
                "approval_required": False,
                "undertaking_required": True,
                "repeated_passed_course_withdrawal_blocked": True,
            }
        )
        row.save(update_fields=["json_value", "updated_at"])
        student = self._make_profile(
            student_id="12J2036",
            transcript_lines=[
                "Student No : 12J2036 Department : Engineering",
                "Semester : 2024 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 C 2.0 P",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        repeat_item = next(item for item in evaluation.results if item.rule_code == "repeat_to_improve")

        self.assertIn("cannot be dropped or withdrawn", repeat_item.data_used.get("reasoning_text", ""))
        self.assertTrue(repeat_item.data_used.get("repeat_to_improve_relevant"))

    def test_clear_student_returns_clear_when_probation_data_is_explicit(self):
        student = self._make_profile(
            student_id="12J2032",
            probation=False,
            transcript_lines=[
                "Student No : 12J2032 Department : Engineering",
                "Student Name : Clear Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )
        student.probation_status = "Not on probation"
        student.probation_label = "Not on probation"
        student.save(update_fields=["probation_status", "probation_label", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        probation = next(item for item in evaluation.results if item.rule_code == "probation_undertaking")

        self.assertEqual(probation.status, "INFO")
        self.assertEqual(probation.data_used["probation_evaluation_status"], "CLEAR")
        self.assertEqual(probation.data_used["probation_display"], "Clear")

    def test_probation_returns_pending_when_inputs_are_incomplete(self):
        student = self._make_profile(student_id="12J2033", transcript_lines=None)
        student.probation_status = ""
        student.probation_label = ""
        student.is_on_probation = False
        student.cumulative_gpa = None
        student.semester_gpa = None
        student.save(update_fields=["probation_status", "probation_label", "is_on_probation", "cumulative_gpa", "semester_gpa", "updated_at"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        probation = next(item for item in evaluation.results if item.rule_code == "probation_undertaking")

        self.assertEqual(probation.status, "UNKNOWN")
        self.assertEqual(probation.data_used["probation_evaluation_status"], "PENDING")

    def test_probation_returns_no_rule_when_policy_row_missing(self):
        self.policy_version.rule_values.filter(rule_definition__group__code="probation_undertaking").delete()
        student = self._make_profile(student_id="12J2034", probation=True, transcript_lines=["Semester : 2025 Fall", "EGCO2120 DIGITAL LOGIC DESIGN 3 C 2.0 P"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)
        probation = next(item for item in evaluation.results if item.rule_code == "probation_undertaking")

        self.assertEqual(probation.status, "INFO")
        self.assertEqual(probation.data_used["probation_evaluation_status"], "NO_RULE")


    def test_prerequisite_evaluation_returns_pending_without_candidate_courses(self):
        student = self._make_profile(
            student_id="12J20055",
            ielts_score="6.0",
            transcript_lines=[
                "Student No : 12J20055 Department : Engineering",
                "Student Name : Pending Prereq Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student)

        prereq = next(item for item in evaluation.results if item.rule_code == "prerequisite_coreg")
        self.assertEqual(prereq.status, "UNKNOWN")
        self.assertEqual(prereq.data_used["prerequisite_coreg_status"], "PENDING")
        self.assertEqual(prereq.data_used["prerequisite_coreg_display"], "Pending")

    def test_prerequisite_evaluation_blocks_missing_prerequisite(self):
        student = self._make_profile(
            student_id="12J2006",
            ielts_score="6.0",
            transcript_lines=[
                "Student No : 12J2006 Department : Engineering",
                "Student Name : Missing Prereq Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student, target_course_codes=["EGCO2210"])

        prereq = next(item for item in evaluation.results if item.rule_code == "prerequisite_coreg")
        self.assertEqual(prereq.status, "BLOCK")
        self.assertEqual(prereq.data_used["prerequisite_coreg_status"], "BLOCKED")
        self.assertEqual(prereq.data_used["candidate_course_results"][0]["course_code"], "EGCO2210")
        self.assertIn("EGCO2120", prereq.data_used["candidate_course_results"][0]["missing_prerequisites"])

    def test_prerequisite_evaluation_allows_same_semester_exception_after_failed_attempt(self):
        student = self._make_profile(
            student_id="12J20061",
            ielts_score="6.0",
            transcript_lines=[
                "Student No : 12J20061 Department : Engineering",
                "Student Name : Failed Prereq Specialization : Computer Engineering",
                "Semester : 2024 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 F 0 F",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student, target_course_codes=["EGCO2120", "EGCO2210"])

        prereq = next(item for item in evaluation.results if item.rule_code == "prerequisite_coreg")
        self.assertIn(prereq.status, {"WARN", "PASS"})
        self.assertEqual(prereq.data_used["prerequisite_coreg_status"], "VALID_WITH_EXCEPTION")
        target_result = next(item for item in prereq.data_used["candidate_course_results"] if item["course_code"] == "EGCO2210")
        self.assertTrue(target_result["same_semester_exception_used"])
        self.assertTrue(target_result["prerequisite_attempt_condition_met"])

    def test_prerequisite_evaluation_rejects_same_semester_exception_when_never_attempted(self):
        student = self._make_profile(
            student_id="12J20062",
            ielts_score="6.0",
            transcript_lines=[
                "Student No : 12J20062 Department : Engineering",
                "Student Name : Never Attempted Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student, target_course_codes=["EGCO2120", "EGCO2210"])

        prereq = next(item for item in evaluation.results if item.rule_code == "prerequisite_coreg")
        self.assertEqual(prereq.data_used["prerequisite_coreg_status"], "BLOCKED")
        target_result = next(item for item in prereq.data_used["candidate_course_results"] if item["course_code"] == "EGCO2210")
        self.assertFalse(target_result["prerequisite_attempt_condition_met"])
        self.assertTrue(target_result["blocking_issue"])

    def test_prerequisite_evaluation_returns_valid_when_prerequisite_is_passed(self):
        student = self._make_profile(
            student_id="12J20063",
            ielts_score="6.0",
            transcript_lines=[
                "Student No : 12J20063 Department : Engineering",
                "Student Name : Passed Prereq Specialization : Computer Engineering",
                "Semester : 2024 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
            ],
        )

        _, evaluation = RuleEvaluationEngine().evaluate(student=student, target_course_codes=["EGCO2210"])

        prereq = next(item for item in evaluation.results if item.rule_code == "prerequisite_coreg")
        self.assertEqual(prereq.status, "PASS")
        self.assertEqual(prereq.data_used["prerequisite_coreg_status"], "VALID")

    def test_prerequisite_evaluation_warns_when_practical_pair_is_missing(self):
        theory_course = Course.objects.create(code="EGCO2300", title="Networks Theory", specialization="Computer Engineering", unit="EECE")
        practical_course = Course.objects.create(code="EGCO2301", title="Networks Lab", specialization="Computer Engineering", unit="EECE")
        CourseAdvisingMeta.objects.create(course=theory_course, theory_practical_pairing_group="NET-PAIR", pairing_role="THEORY")
        CourseAdvisingMeta.objects.create(course=practical_course, theory_practical_pairing_group="NET-PAIR", pairing_role="PRACTICAL")
        row = self.policy_version.rule_values.get(rule_definition__group__code="prerequisite_coreg")
        row.json_value.update(
            {
                "theory_practical_pairing_required": True,
                "pairing_enforcement_mode": "soft_warning",
                "warn_on_missing_theory_practical_pair": True,
            }
        )
        row.save(update_fields=["json_value", "updated_at"])
        student = self._make_profile(student_id="12J20064", ielts_score="6.0", transcript_lines=["Semester : 2025 Fall", "EGCO2110 PROGRAMMING 2 3 B 3.0 P"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student, target_course_codes=["EGCO2301"])

        prereq = next(item for item in evaluation.results if item.rule_code == "prerequisite_coreg")
        self.assertEqual(prereq.status, "WARN")
        self.assertEqual(prereq.data_used["prerequisite_coreg_status"], "WARNING")
        target_result = prereq.data_used["candidate_course_results"][0]
        self.assertEqual(target_result["pairing_status"], "WARNING")
        self.assertIn("EGCO2300", target_result["missing_pair_course_codes"])

    def test_prerequisite_evaluation_accepts_present_pair(self):
        theory_course = Course.objects.create(code="EGCO2400", title="Signals Theory", specialization="Computer Engineering", unit="EECE")
        practical_course = Course.objects.create(code="EGCO2401", title="Signals Lab", specialization="Computer Engineering", unit="EECE")
        CourseAdvisingMeta.objects.create(course=theory_course, theory_practical_pairing_group="SIG-PAIR", pairing_role="THEORY")
        CourseAdvisingMeta.objects.create(course=practical_course, theory_practical_pairing_group="SIG-PAIR", pairing_role="PRACTICAL")
        row = self.policy_version.rule_values.get(rule_definition__group__code="prerequisite_coreg")
        row.json_value.update(
            {
                "theory_practical_pairing_required": True,
                "pairing_enforcement_mode": "soft_warning",
                "warn_on_missing_theory_practical_pair": True,
            }
        )
        row.save(update_fields=["json_value", "updated_at"])
        student = self._make_profile(student_id="12J20065", ielts_score="6.0", transcript_lines=["Semester : 2025 Fall", "EGCO2110 PROGRAMMING 2 3 B 3.0 P"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student, target_course_codes=["EGCO2400", "EGCO2401"])

        prereq = next(item for item in evaluation.results if item.rule_code == "prerequisite_coreg")
        self.assertIn(prereq.status, {"PASS", "WARN"})
        target_result = next(item for item in prereq.data_used["candidate_course_results"] if item["course_code"] == "EGCO2401")
        self.assertEqual(target_result["pairing_status"], "SATISFIED")

    def test_prerequisite_evaluation_returns_no_rule_when_policy_row_missing(self):
        self.policy_version.rule_values.filter(rule_definition__group__code="prerequisite_coreg").delete()
        student = self._make_profile(student_id="12J20066", ielts_score="6.0", transcript_lines=["Semester : 2025 Fall", "EGCO2110 PROGRAMMING 2 3 B 3.0 P"])

        _, evaluation = RuleEvaluationEngine().evaluate(student=student, target_course_codes=["EGCO2210"])

        prereq = next(item for item in evaluation.results if item.rule_code == "prerequisite_coreg")
        self.assertEqual(prereq.status, "INFO")
        self.assertEqual(prereq.data_used["prerequisite_coreg_status"], "NO_RULE")

    def test_evaluation_persistence_and_cache_invalidation(self):
        student = self._make_profile(
            student_id="12J2007",
            ielts_score="6.0",
            transcript_lines=[
                "Student No : 12J2007 Department : Engineering",
                "Student Name : Persisted Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )

        run1, evaluation1 = evaluate_student_profile(student=student, persist=True)
        run2, evaluation2 = evaluate_student_profile(student=student, persist=True)

        self.assertIsNotNone(run1)
        self.assertEqual(run1.pk, run2.pk)
        self.assertEqual(StudentRuleEvaluationRun.objects.filter(student=student).count(), 1)

        student.cumulative_gpa = "2.00"
        student.save(update_fields=["cumulative_gpa", "updated_at"])
        self.assertTrue(is_evaluation_stale(student=student))

    def test_simulation_mode_does_not_persist_truth(self):
        student = self._make_profile(
            student_id="12J2008",
            ielts_score="4.0",
            transcript_lines=[
                "Student No : 12J2008 Department : Engineering",
                "Student Name : Simulation Student Specialization : Computer Engineering",
                "Semester : 2025 Fall",
                "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                "EGCO2110 PROGRAMMING 2 3 B+ 3.3 P",
            ],
        )

        run, evaluation = evaluate_student_profile(student=student, persist=False, simulation_overrides={"ielts_score": "6.0"})

        self.assertIsNone(run)
        self.assertTrue(evaluation.simulation_mode)
        self.assertEqual(next(item for item in evaluation.results if item.rule_code == "english_requirement").status, "PASS")
        self.assertEqual(StudentRuleEvaluationRun.objects.filter(student=student).count(), 0)
