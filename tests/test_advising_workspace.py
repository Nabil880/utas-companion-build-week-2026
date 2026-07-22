from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from reportlab.pdfgen import canvas

from apps.accounts.models import Role, StaffProfile
from apps.advising.cgpa_calculator import cgpa_grade_field_name
from apps.advising.evaluation_resolvers import AdvisingContextBuilder
from apps.advising.models import (
    AdvisingAdvisorNote,
    AdvisingStudentProfile,
    CurriculumPlan,
    CurriculumPlanCourse,
    StudentCurrentRegistration,
    StudentRuleEvaluationItem,
    StudentRuleEvaluationRun,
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


class AdvisingWorkspaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_WORKSPACE", name="Lecturer")
        cls.advisor = User.objects.create_user(
            username="workspace_advisor",
            email="workspace@example.com",
            password="workspace-pass",
            first_name="Workspace",
            last_name="Advisor",
        )
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Workspace Advisor",
            email=cls.advisor.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        cls.course_a = Course.objects.create(code="EGCO2120", title="Digital Logic Design", specialization="Computer Engineering", unit="EECE")
        cls.course_b = Course.objects.create(code="EGCO2210", title="Computer Networks", specialization="Computer Engineering", unit="EECE")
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

    def _login(self):
        self.client.login(username="workspace_advisor", password="workspace-pass")

    def _make_profile(self, *, student_id="12J5001", name="Aisha Advisee", specialization="Computer Engineering", with_transcript=True, partial=False):
        artifact = None
        if with_transcript:
            artifact = Artifact.objects.create(
                artifact_type="ADVISING_TRANSCRIPT_PDF",
                uploaded_by=self.advisor,
                file=ContentFile(
                    _pdf_bytes(
                        [
                            f"Student No : {student_id} Department : Engineering",
                            f"Student Name : {name} Specialization : {specialization}",
                            "Semester : 2025 Fall",
                            "EGCO2120 DIGITAL LOGIC DESIGN 3 B 3.0 P",
                            "EGCO2210 COMPUTER NETWORKS 3 F 0 F",
                            "Semester : 2026 Spring",
                            "EGCO2120 DIGITAL LOGIC DESIGN 3 B+ 3.3 P",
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
            student_name=name,
            specialization=specialization,
            academic_level="Diploma",
            level="Diploma",
            status_code="" if partial else "ACTIVE",
            semester_gpa="2.45" if not partial else None,
            cumulative_gpa="2.55" if not partial else None,
            level_gpa="2.50" if not partial else None,
            eligibility_status="" if partial else "Eligible",
            intake_regime="NEW" if not partial else "OLD",
            probation_status="Probation" if partial else "",
            probation_label="Probation" if partial else "",
            is_on_probation=partial,
            intake_semester="" if partial else "2024 Fall",
            current_semester_label="2026 Spring",
            total_advised_current_sem=None if partial else 12,
            total_registered_current_sem=None if partial else 15,
            fdl4_score=None if partial else "78.00",
            ielts_score=None if partial else "5.5",
            source_freshness_json={"transcript_imported_at": "2026-04-14T10:00:00+04:00"},
            latest_transcript_artifact=artifact,
            transcript_summary_json={
                "latest_semester": "2026 Spring",
                "gender": "Female",
                "birth_date": "01-01-2000",
                "program": specialization,
                "department": "Engineering",
            },
            analysis_json={"summary": "AI summary", "actions": ["Check progression attention items."]},
            analysis_status="READY",
        )

    def _attach_run(self, student, *, items, overall_status="WARNING"):
        builder = AdvisingContextBuilder()
        context = builder.build(student=student)
        run = StudentRuleEvaluationRun.objects.create(
            student=student,
            policy_version=self.policy_version,
            curriculum_plan=context.curriculum_plan,
            snapshot_fingerprint=builder.build_fingerprint(context),
            overall_status=overall_status,
            top_issues=[item[5] for item in items if item[3] in {"BLOCK", "WARN", "UNKNOWN"}][:3],
            top_recommendations=[item[7] for item in items][:3],
            result_count_by_status={},
        )
        StudentRuleEvaluationItem.objects.bulk_create(
            [
                StudentRuleEvaluationItem(
                    run=run,
                    order_index=index,
                    rule_code=item[0],
                    rule_label=item[1],
                    category=item[2],
                    status=item[3],
                    allowed=item[4],
                    severity="high" if item[3] == "BLOCK" else "medium",
                    short_reason=item[5],
                    detailed_reason=item[6],
                    data_used=item[8] if len(item) > 8 else {},
                    source_rule_reference=item[0],
                    recommendation=item[7],
                )
                for index, item in enumerate(items, start=1)
            ]
        )
        return run

    def test_workspace_loads_with_full_data(self):
        student = self._make_profile()
        self._attach_run(
            student,
            items=[
                ("english_requirement", "English requirement (advisory)", "english", "PASS", True, "English requirement is met.", "IELTS score satisfies the rule.", "English advisory: satisfied for evaluation.", {"ielts_score": "5.5"}),
                ("progression_eligibility", "Progression eligibility", "progression", "WARN", True, "Progression requires review.", "Outstanding courses still need attention.", "Review outstanding courses before confirming progression.", {"outstanding_courses": "EGCO2210"}),
                ("probation_undertaking", "Undertaking / probation", "undertaking", "INFO", True, "No undertaking is required.", "The student is not on probation.", "No undertaking action is needed.", {"probation": "No"}),
            ],
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Advisory Actions")
        self.assertContains(response, "CGPA Calculator")
        self.assertContains(response, "This calculator is for advising scenarios only and does not update official grades or transcript records.")
        self.assertContains(response, "Academic Advising Session")
        self.assertContains(response, "Probation Student Undertaking")
        self.assertContains(response, "Mixing Higher Level Courses Undertaking")
        self.assertContains(response, reverse("advising_official_form_start", args=[student.pk, "advising-session"]))
        self.assertNotContains(response, 'disabled title="Coming soon"')
        self.assertContains(response, "Academic Snapshot")
        self.assertContains(response, "Advisor Notes")
        self.assertContains(response, "AI Insight")
        self.assertContains(response, "Cumulative GPA")
        self.assertNotContains(response, "Rule Check")
        self.assertNotContains(response, "Transcript History")
        self.assertNotContains(response, "Curriculum & Progression Context")
        self.assertNotContains(response, "What-if Simulation")
        self.assertNotContains(response, "Quick Actions")
        self.assertNotContains(response, "Student Action Composer")
        self.assertContains(response, "Outstanding courses still need attention.")
        self.assertContains(response, "Progression Summary")
        self.assertContains(response, "Level Mixing Summary")
        self.assertContains(response, "Final progression result")
        self.assertContains(response, "Eligibility")

    def test_workspace_loads_with_partial_data_and_unknown_state(self):
        student = self._make_profile(student_id="12J5002", name="Partial Student", partial=True)
        self._attach_run(
            student,
            items=[
                ("english_requirement", "English requirement (advisory)", "english", "UNKNOWN", None, "English requirement cannot be determined.", "IELTS and FDL4 scores are missing.", "Provide English evidence to complete the check.", {"ielts_score": None, "fdl4_score": None}),
            ],
            overall_status="NEEDS_REVIEW",
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "English (advisory)")
        self.assertContains(response, "Missing")
        self.assertContains(response, "—")

    def test_workspace_shows_progression_breakdown_separate_from_eligibility(self):
        student = self._make_profile(student_id="12J5010", name="Progression Student")
        self._attach_run(
            student,
            items=[
                (
                    "english_requirement",
                    "English requirement (advisory)",
                    "english",
                    "PASS",
                    True,
                    "English requirement is satisfied.",
                    "The available English evidence meets the configured policy threshold.",
                    "English advisory: satisfied for evaluation.",
                    {"english_display": "Satisfied", "english_check_status": "MET"},
                ),
                (
                    "progression_eligibility",
                    "Progression eligibility",
                    "progression",
                    "PASS",
                    True,
                    "Progression requirements are met.",
                    "Credits, GPA, and English checks are all satisfied.",
                    "The student satisfies the active policy rule.",
                    {
                        "rule_scope_label": "Diploma to Advanced Diploma",
                        "current_level": "DIPLOMA",
                        "target_level": "ADVANCED_DIPLOMA",
                        "credit_check_status": "MET",
                        "gpa_check_status": "MET",
                        "english_check_status": "MET",
                        "progression_display": "Eligible",
                        "reasoning_text": "Credits, GPA, and English checks are all satisfied under the active policy row.",
                    },
                ),
            ],
            overall_status="CLEAR",
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Diploma to Advanced Diploma")
        self.assertContains(response, "Eligible")
        self.assertContains(response, "Satisfied")
        self.assertContains(response, "Eligibility")

    def test_workspace_shows_compact_level_mixing_summary(self):
        student = self._make_profile(student_id="12J5011", name="Level Mixing Student")
        self._attach_run(
            student,
            items=[
                (
                    "level_mixing",
                    "Can mix levels?",
                    "mixing",
                    "PASS",
                    True,
                    "Level mixing is allowed.",
                    "The student satisfies the active transition rule from DSY to ADVANCED_DIPLOMA.",
                    "Mixing into the next level is allowed under the active policy.",
                    {
                        "current_level": "DSY",
                        "target_level": "ADVANCED_DIPLOMA",
                        "level_mixing_status": "ALLOWED",
                        "level_mixing_display": "Allowed",
                        "reasoning_text": "The student satisfies the active transition rule from DSY to ADVANCED_DIPLOMA.",
                    },
                ),
            ],
            overall_status="CLEAR",
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Level Mixing Summary")
        self.assertContains(response, "Level Mixing result")
        self.assertContains(response, "Allowed")
        self.assertContains(response, "The student satisfies the active transition rule from DSY to ADVANCED_DIPLOMA.")

    def test_workspace_shows_compact_study_duration_summary(self):
        student = self._make_profile(student_id="12J5012", name="Study Duration Student")
        self._attach_run(
            student,
            items=[
                (
                    "study_duration",
                    "Study duration status",
                    "duration",
                    "WARN",
                    True,
                    "Study duration is approaching its limit.",
                    "The student has used 3 regular semesters and has 1 remaining before the configured maximum.",
                    "Monitor the timeline closely and discuss progression risk.",
                    {
                        "current_level": "DIPLOMA",
                        "start_term": "2024 Fall",
                        "current_term": "2026 Spring",
                        "regular_semesters_used": 3,
                        "regular_semesters_remaining": 1,
                        "study_duration_status": "WARNING",
                        "study_duration_display": "Warning",
                        "study_duration_reasoning": "The student has used 3 regular semesters and has 1 remaining before the configured maximum.",
                    },
                ),
            ],
            overall_status="WARNING",
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Study Duration Summary")
        self.assertContains(response, "Start term")
        self.assertContains(response, "Current term")
        self.assertContains(response, "Regular semesters used")
        self.assertContains(response, "Regular semesters remaining")
        self.assertContains(response, "Study Duration result")
        self.assertContains(response, "Warning")
        self.assertContains(response, "The student has used 3 regular semesters and has 1 remaining before the configured maximum.")

    def test_workspace_shows_repeat_to_improve_summary(self):
        student = self._make_profile(student_id="12J5013", name="Repeat Improve Student")
        self._attach_run(
            student,
            items=[
                (
                    "repeat_to_improve",
                    "Can repeat to improve?",
                    "repeat",
                    "INFO",
                    True,
                    "Repeat-to-improve is allowed under the active policy.",
                    "This is a student-level repeat-to-improve advisory result based on the active policy row. Course-specific approval logic can be evaluated later when target courses are selected.",
                    "Repeat-to-improve is allowed, but approval and an undertaking are both required.",
                    {
                        "repeat_to_improve_status": "ALLOWED_WITH_APPROVAL_AND_UNDERTAKING",
                        "repeat_to_improve_display": "Allowed with approval and undertaking",
                        "repeat_allowed": True,
                        "approval_required": True,
                        "undertaking_required": True,
                        "repeated_passed_course_withdrawal_blocked": True,
                        "reasoning_text": "This is a student-level repeat-to-improve advisory result based on the active policy row. Course-specific approval logic can be evaluated later when target courses are selected.",
                    },
                ),
            ],
            overall_status="CLEAR",
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Repeat to Improve Summary")
        self.assertContains(response, "Repeat to Improve result")
        self.assertContains(response, "Allowed with approval and undertaking")
        self.assertContains(response, "Repeating a passed course allowed")
        self.assertContains(response, "Approval required")
        self.assertContains(response, "Undertaking required")
        self.assertContains(response, "Repeated passed course cannot be withdrawn")
        self.assertContains(response, ">Yes<", html=False)
        self.assertContains(response, "This is a student-level repeat-to-improve advisory result based on the active policy row.")
        self.assertContains(response, "Progression Summary")
        self.assertContains(response, "Level Mixing Summary")
        self.assertContains(response, "Study Duration Summary")

    def test_workspace_shows_withdrawal_summary(self):
        student = self._make_profile(student_id="12J5014", name="Withdrawal Student")
        self._attach_run(
            student,
            items=[
                (
                    "withdrawal_allowance",
                    "Can withdraw another course?",
                    "withdrawal",
                    "WARN",
                    True,
                    "Withdrawal appears available but still needs timing confirmation.",
                    "The student appears to have 1 withdrawal slot remaining under the active scope, but the week-8 timing rule cannot be confirmed because no current academic week is stored in the advising snapshot.",
                    "Confirm the current academic week before finalizing the withdrawal advice.",
                    {
                        "applicable_withdrawal_scope": "Diploma",
                        "maximum_withdrawals_allowed": 2,
                        "withdrawals_used": 1,
                        "withdrawals_remaining": 1,
                        "deadline_applicability": "Week 8 in Fall",
                        "mixed_level_restriction_status": "NOT_APPLICABLE",
                        "withdrawal_status": "LIMITED",
                        "withdrawal_display": "Limited",
                        "reasoning_text": "The student appears to have 1 withdrawal slot remaining under the active scope, but the week-8 timing rule cannot be confirmed because no current academic week is stored in the advising snapshot.",
                    },
                ),
            ],
            overall_status="WARNING",
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Withdrawal Summary")
        self.assertContains(response, "Withdrawal result")
        self.assertContains(response, "Applicable scope")
        self.assertContains(response, "Maximum withdrawals allowed")
        self.assertContains(response, "Withdrawals used")
        self.assertContains(response, "Withdrawals remaining")
        self.assertContains(response, "Deadline and term scope")
        self.assertContains(response, "Mixed-level restriction")
        self.assertContains(response, "Limited")
        self.assertContains(response, "Week 8 in Fall")
        self.assertContains(response, "Not applicable")

    def test_workspace_shows_postponement_summary(self):
        student = self._make_profile(student_id="12J50145", name="Postponement Student")
        self._attach_run(
            student,
            items=[
                (
                    "postponement_allowance",
                    "Can postpone?",
                    "postponement",
                    "WARN",
                    False,
                    "Only the exceptional postponement route remains.",
                    "The student has already used the standard postponement limit of 2, so only the exceptional third-postponement route remains through the Branch Council.",
                    "Escalate the case through the exceptional route if circumstances are exceptional.",
                    {
                        "postponement_status": "EXCEPTION_ROUTE",
                        "postponement_display": "Exception route",
                        "applicable_postponement_scope": "General",
                        "maximum_standard_postponements": 2,
                        "postponements_used": 2,
                        "postponements_remaining": 0,
                        "postponement_deadline_week": 10,
                        "deadline_applicability": "Week 10 window in Fall, Spring; current term 2025 Fall applies.",
                        "exceptional_third_postponement_allowed": True,
                        "exceptional_approval_body": "branch_council",
                        "counts_toward_study_duration": True,
                        "next_semester_status_update_required": True,
                        "allowance_paid_during_postponement": False,
                        "reasoning_text": "The student has already used the standard postponement limit of 2, so only the exceptional third-postponement route remains through the Branch Council.",
                    },
                ),
            ],
            overall_status="WARNING",
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Postponement Summary")
        self.assertContains(response, "Postponement result")
        self.assertContains(response, "Standard postponement limit")
        self.assertContains(response, "Postponements used")
        self.assertContains(response, "Postponements remaining")
        self.assertContains(response, "Deadline and term scope")
        self.assertContains(response, "Exceptional third postponement")
        self.assertContains(response, "Exceptional approval body")
        self.assertContains(response, "Counts toward study duration")
        self.assertContains(response, "Next-semester status update required")
        self.assertContains(response, "Allowance paid during postponement")
        self.assertContains(response, "Exception route")
        self.assertContains(response, "Branch Council")
        self.assertContains(response, ">Yes<", html=False)
        self.assertContains(response, ">No<", html=False)

    def test_workspace_shows_probation_summary(self):
        student = self._make_profile(student_id="12J5015", name="Probation Student")
        self._attach_run(
            student,
            items=[
                (
                    "probation_undertaking",
                    "Probation / undertaking status?",
                    "undertaking",
                    "WARN",
                    False,
                    "The student is on probation and requires structured follow-up.",
                    "The student is on probation. The active policy requires an undertaking (where configured) and monitoring by the Student Progression Committee.",
                    "Collect the required undertaking and continue the configured probation follow-up and monitoring.",
                    {
                        "probation_evaluation_status": "ON_PROBATION",
                        "probation_display": "On probation",
                        "undertaking_required": True,
                        "special_follow_up_required": True,
                        "monitoring_required": True,
                        "monitoring_body": "student_progression_committee",
                        "advisory_severity": "high",
                        "reasoning_text": "The student is on probation. The active policy requires an undertaking (where configured) and monitoring by the Student Progression Committee.",
                    },
                ),
            ],
            overall_status="WARNING",
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Probation Summary")
        self.assertContains(response, "Probation result")
        self.assertContains(response, "Undertaking required")
        self.assertContains(response, "Special follow-up required")
        self.assertContains(response, "Monitoring body")
        self.assertContains(response, "Advisory severity")
        self.assertContains(response, "On probation")
        self.assertContains(response, "Student Progression Committee")
        self.assertContains(response, "High")

    def test_workspace_shows_prerequisite_coreg_summary(self):
        student = self._make_profile(student_id="12J50155", name="Prerequisite Summary Student")
        self._attach_run(
            student,
            items=[
                (
                    "prerequisite_coreg",
                    "Prerequisite / co-registration status?",
                    "prerequisite",
                    "WARN",
                    True,
                    "One or more candidate courses have prerequisite pairing or approval warnings.",
                    "Courses with pairing or advisory warnings: EGCO2301. Same-semester prerequisite exceptions are used for: EGCO2210. 1 candidate course(s) require approval under the active policy.",
                    "Review the warning details and gather any required approval before finalizing the candidate set.",
                    {
                        "prerequisite_coreg_status": "WARNING",
                        "prerequisite_coreg_display": "Warning",
                        "issue_count": 1,
                        "same_semester_exception_count": 1,
                        "pairing_issue_count": 1,
                        "approval_required_count": 1,
                        "reasoning_text": "Courses with pairing or advisory warnings: EGCO2301. Same-semester prerequisite exceptions are used for: EGCO2210. 1 candidate course(s) require approval under the active policy.",
                    },
                ),
            ],
            overall_status="WARNING",
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Prerequisite &amp; Co-registration Summary", html=True)
        self.assertContains(response, "Progression Summary")
        self.assertContains(response, "Probation Summary")

    def test_collapsed_reference_sections_closed_by_default(self):
        student = self._make_profile(student_id="12J5003", name="Order Student")
        self._attach_run(
            student,
            items=[
                ("english_requirement", "English requirement (advisory)", "english", "PASS", True, "English ok.", "English ok.", "None."),
                ("progression_eligibility", "Progression eligibility", "progression", "BLOCK", False, "Blocked progression.", "Blocked progression.", "Review progression."),
                ("study_duration", "Study duration status", "duration", "WARN", True, "Approaching limit.", "Approaching limit.", "Monitor duration."),
            ],
        )

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))
        body = response.content.decode("utf-8")
        self.assertIn('<details class="card workspace-collapse card--accent2" id="academic-snapshot">', body)
        self.assertContains(response, "Progression Summary")
        self.assertContains(response, "Blocked progression.")

    def test_advisor_notes_crud(self):
        student = self._make_profile(student_id="12J5004", name="Notes Student")
        self._attach_run(student, items=[])
        self._login()

        response = self.client.post(
            reverse("advising_workspace", args=[student.pk]),
            {"action": "add_note", "note-body": "Initial note", "note-pinned": "on"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        note = AdvisingAdvisorNote.objects.get(student=student)
        self.assertEqual(note.body, "Initial note")
        self.assertTrue(note.pinned)

        response = self.client.post(
            reverse("advising_workspace", args=[student.pk]),
            {"action": "edit_note", "note_id": note.pk, f"edit-note-{note.pk}-body": "Updated note", f"edit-note-{note.pk}-pinned": ""},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        note.refresh_from_db()
        self.assertEqual(note.body, "Updated note")

        response = self.client.post(
            reverse("advising_workspace", args=[student.pk]),
            {"action": "delete_note", "note_id": note.pk},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(AdvisingAdvisorNote.objects.filter(pk=note.pk).exists())

    def test_simulation_results_are_separate_from_stored_truth(self):
        student = self._make_profile(student_id="12J5005", name="Simulation Student")
        self._attach_run(
            student,
            items=[
                ("english_requirement", "English requirement (advisory)", "english", "BLOCK", False, "English requirement is not met.", "IELTS score is missing.", "Provide IELTS evidence."),
            ],
            overall_status="BLOCKED",
        )
        initial_run_count = StudentRuleEvaluationRun.objects.filter(student=student).count()

        self._login()
        response = self.client.post(
            reverse("advising_workspace", args=[student.pk]),
            {
                "action": "simulate",
                "simulate-simulate_failed_courses": "",
                "simulate-simulate_english_met": "on",
                "simulate-simulate_repeat_course_passed": "",
                "simulate-target_course_codes": "EGCO2210",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Simulation mode is active.")
        self.assertNotContains(response, "What-if Simulation")
        self.assertEqual(StudentRuleEvaluationRun.objects.filter(student=student).count(), initial_run_count)

    def test_workspace_what_if_intro_describes_english_as_advisory(self):
        student = self._make_profile(student_id="12J5016", name="Intro Blurb Student")
        self._attach_run(student, items=[])
        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "What-if Simulation")

    def test_workspace_current_registrations_merge_theory_lab_duplicate_codes(self):
        student = self._make_profile(student_id="12J5020", name="TT Merge Student")
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="EGCO2120",
            course_title="Digital Logic Design",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="EGCO2120P",
            course_title="Digital Logic Design Practical",
            section="2",
            session_slots=1,
            term_label="2026 Spring",
        )
        self._attach_run(student, items=[])
        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertEqual(body.count("<td>EGCO2120</td>"), 1)
        self.assertNotIn("<td>EGCO2120P</td>", body)

    def test_workspace_cgpa_calculator_post_returns_expected_result(self):
        student = self._make_profile(student_id="12J5021", name="CGPA Calc Student")
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="EGCO2120",
            course_title="Digital Logic Design",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        StudentCurrentRegistration.objects.create(
            profile=student,
            course_code="EGCO2210",
            course_title="Computer Networks",
            section="1",
            session_slots=1,
            term_label="2026 Spring",
        )
        self._attach_run(student, items=[])
        self._login()
        response = self.client.post(
            reverse("advising_workspace", args=[student.pk]),
            {
                "action": "cgpa_calculate",
                cgpa_grade_field_name("EGCO2120"): "A",
                cgpa_grade_field_name("EGCO2210"): "B",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Expected Semester GPA")
        self.assertContains(response, "3.50")
        self.assertNotContains(response, "What-if Simulation")
        self.assertNotContains(response, "Rule Check")

    @patch("apps.advising.workspace_services.get_active_policy_version", return_value=None)
    def test_workspace_shows_useful_warnings_without_active_policy_or_curriculum(self, _mock_policy):
        student = self._make_profile(student_id="12J5006", name="No Policy Student", specialization="Unmapped Specialization")
        self._attach_run(student, items=[], overall_status="NEEDS_REVIEW")

        self._login()
        response = self.client.get(reverse("advising_workspace", args=[student.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No active published policy version is available")
        self.assertContains(response, "No active curriculum map is configured")
