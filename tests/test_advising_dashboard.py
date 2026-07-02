from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.advising.evaluation_resolvers import AdvisingContextBuilder
from apps.advising.models import AdvisingImportBatch, AdvisingStudentProfile, StudentRuleEvaluationItem, StudentRuleEvaluationRun
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version


User = get_user_model()


class AdvisingDashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER_DASH", name="Lecturer")
        cls.staff = User.objects.create_user(
            username="advising_dashboard_staff",
            email="advisor@example.com",
            password="advising-pass",
            first_name="Advisor",
            last_name="Dashboard",
        )
        StaffProfile.objects.create(
            user=cls.staff,
            name="Advisor Dashboard",
            email=cls.staff.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.batch = AdvisingImportBatch.objects.create(created_by=cls.staff, status="IMPORTED", summary_json={})
        cls.policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        cls.student_ready = AdvisingStudentProfile.objects.create(
            advisor=cls.staff,
            student_id="12J1001",
            student_name="Aisha Ready",
            specialization="Computer Engineering",
            academic_level="Diploma",
            status_code="ACTIVE",
            semester_gpa="3.12",
            cumulative_gpa="3.01",
            level_gpa="3.05",
            eligibility_status="Eligible",
            intake_regime="NEW",
            current_semester_label="2026 Spring",
            fdl4_score="78.00",
            source_freshness_json={
                "transcript_imported_at": timezone.now().isoformat(),
                "advisee_report_imported_at": timezone.now().isoformat(),
            },
            latest_import_batch=cls.batch,
        )
        cls._attach_run(
            cls.student_ready,
            overall_status="CLEAR",
            items=[
                ("english_requirement", "English requirement met?", "english", "PASS", True, "English requirement is met.", "The student meets the configured English gate.", "No English blocker applies."),
                ("progression_eligibility", "Eligible for next level?", "progression", "PASS", True, "Progression requirements are met.", "The student satisfies the configured credit, GPA, and English progression checks.", "The student is eligible to progress under the active policy."),
                ("probation_undertaking", "Undertaking required?", "undertaking", "INFO", True, "No probation undertaking applies.", "The student is not currently marked as on probation.", "No undertaking action is required at this time."),
            ],
        )

        cls.student_attention = AdvisingStudentProfile.objects.create(
            advisor=cls.staff,
            student_id="12J1002",
            student_name="Omar Attention",
            specialization="Network Engineering",
            academic_level="Diploma",
            status_code="HOLD",
            semester_gpa="1.80",
            cumulative_gpa="1.95",
            level_gpa="1.90",
            eligibility_status="",
            intake_regime="OLD",
            probation_status="Probation",
            probation_label="Probation",
            is_on_probation=True,
            current_semester_label="2026 Spring",
            source_freshness_json={
                "transcript_imported_at": timezone.now().isoformat(),
            },
            latest_import_batch=cls.batch,
        )
        cls._attach_run(
            cls.student_attention,
            overall_status="BLOCKED",
            items=[
                ("english_requirement", "English requirement met?", "english", "BLOCK", False, "English requirement is not met.", "The available English score does not satisfy the active policy threshold.", "Advise the student to satisfy the configured English requirement."),
                ("progression_eligibility", "Eligible for next level?", "progression", "BLOCK", False, "Progression is blocked.", "Cumulative GPA 1.95 is below the required 2.00. English requirement is not met.", "Resolve the listed blockers before advising progression."),
                ("probation_undertaking", "Undertaking required?", "undertaking", "WARN", False, "Probation follow-up is required.", "The student is on probation and the active policy requires additional undertaking or follow-up action.", "Collect the probation undertaking and schedule advisor follow-up."),
                ("study_duration", "Study duration status?", "duration", "WARN", True, "Study duration is approaching its limit.", "The student has spent 3 years in the current level, meeting the warning threshold.", "Discuss progression risk and monitor the timeline closely."),
            ],
        )

    @classmethod
    def _attach_run(cls, student, overall_status, items):
        builder = AdvisingContextBuilder()
        context = builder.build(student=student)
        run = StudentRuleEvaluationRun.objects.create(
            student=student,
            policy_version=cls.policy_version,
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
                    source_rule_reference=item[0],
                    recommendation=item[7],
                )
                for index, item in enumerate(items, start=1)
            ]
        )

    def _login(self):
        self.client.login(username="advising_dashboard_staff", password="advising-pass")

    def test_dashboard_summary_and_card_badges_use_advising_snapshot(self):
        self._login()
        response = self.client.get(reverse("advising_list"))

        self.assertEqual(response.status_code, 200)
        summary = response.context["dashboard_summary"]
        self.assertEqual(summary["total_advisees"], 2)
        self.assertEqual(summary["missing_advisee_report_matches"], 1)
        self.assertEqual(summary["missing_eligibility_data"], 1)
        self.assertEqual(summary["english_attention_count"], 1)
        self.assertEqual(summary["ready_for_progression_count"], 1)
        self.assertEqual(summary["needs_projection_review_count"], 1)
        self.assertContains(response, "English advisory")
        self.assertContains(response, "Eligible for next level")
        self.assertContains(response, "Need advisor review before projection export")
        self.assertContains(response, "Network Engineering")
        self.assertContains(response, reverse("advising_workspace", args=[self.student_ready.pk]))
        ready_student = next(student for student in response.context["students"] if student.student_id == "12J1001")
        self.assertTrue(hasattr(ready_student, "display_level_mixing_status"))

    def test_advisee_report_match_counts_dept_sem_classification(self):
        AdvisingStudentProfile.objects.create(
            advisor=self.staff,
            student_id="12J7001",
            student_name="Dept Sem Classified",
            specialization="Computer Engineering",
            academic_level="Diploma",
            status_code="ACTIVE",
            semester_gpa="3.00",
            cumulative_gpa="3.00",
            level_gpa="3.00",
            eligibility_status="Eligible",
            intake_semester="2023 Fall",
            intake_classification_basis="DEPT_SEM_THRESHOLD",
            intake_regime="NEW",
            dept_entry_term_label="2023 Fall",
            source_freshness_json={"transcript_imported_at": timezone.now().isoformat()},
            latest_import_batch=self.batch,
        )
        self._login()
        response = self.client.get(reverse("advising_list"))
        summary = response.context["dashboard_summary"]
        self.assertEqual(summary["total_advisees"], 3)
        self.assertEqual(summary["missing_advisee_report_matches"], 1)

    def test_dashboard_filters_students(self):
        self._login()
        response = self.client.get(
            reverse("advising_list"),
            {
                "specialization": "Network Engineering",
                "probation": "1",
                "unresolved_warnings": "1",
            },
        )

        self.assertEqual(response.status_code, 200)
        students = response.context["students"]
        self.assertEqual(len(students), 1)
        self.assertEqual(students[0].student_id, "12J1002")
        self.assertContains(response, "Omar Attention")
        self.assertNotContains(response, "Aisha Ready")

    def test_workspace_route_renders_advisee_workspace(self):
        self._login()
        response = self.client.get(reverse("advising_workspace", args=[self.student_attention.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Advisory Actions")
        self.assertContains(response, "Academic Advising Session")
        self.assertContains(response, "Advisor Notes")
        self.assertContains(response, "Academic Snapshot")
        self.assertContains(response, "AI Insight")
        self.assertNotContains(response, "Rule Check")
        self.assertNotContains(response, "Quick Actions")

    def test_card_renders_new_mini_info_items_in_stable_order(self):
        self._login()
        response = self.client.get(reverse("advising_list"))

        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertContains(response, "Intake")
        self.assertContains(response, "Progression")
        self.assertContains(response, "English")
        self.assertContains(response, "Level Mixing")
        self.assertContains(response, "Study Duration")
        self.assertContains(response, "New")
        self.assertContains(response, "Old")
        order_anchor = body.find("Eligibility Status")
        intake_index = body.find("Intake", order_anchor)
        progression_index = body.find("Progression", intake_index)
        english_index = body.find("English", progression_index)
        level_mixing_index = body.find("Level Mixing", english_index)
        study_duration_index = body.find("Study Duration", level_mixing_index)
        probation_index = body.find("Probation Status", study_duration_index)
        self.assertLess(order_anchor, intake_index)
        self.assertLess(intake_index, progression_index)
        self.assertLess(progression_index, english_index)
        self.assertLess(english_index, level_mixing_index)
        self.assertLess(level_mixing_index, study_duration_index)
        self.assertLess(study_duration_index, probation_index)

    def test_dashboard_exposes_compact_study_duration_display(self):
        self._login()
        response = self.client.get(reverse("advising_list"))

        self.assertEqual(response.status_code, 200)
        attention_student = next(student for student in response.context["students"] if student.student_id == "12J1002")
        self.assertEqual(attention_student.display_study_duration_status, "Warning")

    def test_superuser_landing_page_stays_scoped_to_own_advisees(self):
        superuser = User.objects.create_superuser(
            username="advising_dashboard_super",
            email="super@example.com",
            password="super-pass",
        )
        StaffProfile.objects.create(
            user=superuser,
            name="Advisor Super",
            email=superuser.email,
            role=Role.objects.create(key="ADMIN_DASH", name="Admin Dash"),
            branch="MUSCAT",
            unit="EECE",
        )
        own_batch = AdvisingImportBatch.objects.create(created_by=superuser, status="IMPORTED", summary_json={})
        own_student = AdvisingStudentProfile.objects.create(
            advisor=superuser,
            student_id="99S0001",
            student_name="Super Owned",
            specialization="Computer Engineering",
            academic_level="Diploma",
            latest_import_batch=own_batch,
        )

        self.client.login(username="advising_dashboard_super", password="super-pass")
        response = self.client.get(reverse("advising_list"))

        self.assertEqual(response.status_code, 200)
        students = response.context["students"]
        self.assertEqual(len(students), 1)
        self.assertEqual(students[0].pk, own_student.pk)
        self.assertContains(response, "Open Cohort Overview")
        self.assertContains(response, "This page shows only advisees uploaded by your account")
        self.assertNotContains(response, "Aisha Ready")

    def test_superuser_can_open_cohort_overview_for_all_advisees(self):
        superuser = User.objects.create_superuser(
            username="advising_dashboard_overview",
            email="overview@example.com",
            password="super-pass",
        )
        StaffProfile.objects.create(
            user=superuser,
            name="Advisor Overview",
            email=superuser.email,
            role=Role.objects.create(key="ADMIN_OVERVIEW", name="Admin Overview"),
            branch="MUSCAT",
            unit="EECE",
        )

        self.client.login(username="advising_dashboard_overview", password="super-pass")
        response = self.client.get(reverse("advising_cohort_overview"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["dashboard_summary"]["total_advisees"], 2)
        self.assertContains(response, "Cross-advisor advising totals")
        self.assertContains(response, "Back to My Advisees")
