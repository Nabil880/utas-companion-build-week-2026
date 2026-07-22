"""Release-contract tests for the fictional OpenAI Build Week judging dataset."""

from __future__ import annotations

from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import StaffProfile, UserRole
from apps.advising.models import (
    AdvisingAIJob,
    AdvisingAIOutput,
    AdvisingImportBatch,
    AdvisingStudentProfile,
)
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument
from apps.course_audit.models import CourseAuditAIJob, CourseAuditRequest
from apps.course_workspace.models import (
    CourseAttendanceSelfAssessment,
    CourseElearningVerification,
    CourseFileAudit,
    CourseReviewVerificationEntry,
    CourseStaffAssignment,
)
from apps.exam_moderation.models import ExamModerationRequest
from apps.final_results.models import FinalResultsOffering
from apps.final_year_projects.models import FYPProjectWorkspace
from apps.observatory.models import ObservatoryAnalysisRun, ObservatorySynthesis
from apps.platform_ai.client import call_openai_chat_json
from apps.platform_ai.demo_provider import DEMO_MODEL
from apps.platform_ai.errors import AIErrorCode, PlatformAIError


User = get_user_model()

DEMO_USERNAMES = ("faculty_demo", "coordinator_demo", "leader_demo")
DEMO_COURSES = ("DEMO1101", "DEMO2202", "DEMO3303")
DEMO_STUDENTS = ("DEMO-STU-001", "DEMO-STU-002", "DEMO-STU-003")
DEMO_MEDIA = (
    "build_week_demo/course_audit/demo1101_theory_current.txt",
    "build_week_demo/course_audit/demo1101_theory_previous.txt",
    "build_week_demo/course_audit/demo1101_lab_current.txt",
    "build_week_demo/course_audit/demo1101_lab_previous.txt",
)


class BuildWeekDemoSeedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_build_week_demo", stdout=StringIO())

    def _counts(self):
        request = CourseAuditRequest.objects.get(course__code="DEMO1101")
        run = ObservatoryAnalysisRun.objects.get(
            model_profile__demo_namespace="build_week_2026_demo"
        )
        return {
            "users": User.objects.filter(username__in=DEMO_USERNAMES).count(),
            "terms": AcademicTermSequence.objects.filter(
                term_label="Build Week 2026 Demo"
            ).count(),
            "courses": Course.objects.filter(code__in=DEMO_COURSES).count(),
            "assignments": CourseStaffAssignment.objects.filter(
                offering__course__code__in=DEMO_COURSES,
                offering__term__term_label="Build Week 2026 Demo",
            ).count(),
            "students": AdvisingStudentProfile.objects.filter(
                student_id__in=DEMO_STUDENTS
            ).count(),
            "audit_uploads": request.uploads.count(),
            "observatory_pillars": run.pillar_analyses.count(),
        }

    def test_seed_is_idempotent(self):
        before = self._counts()
        call_command("seed_build_week_demo", stdout=StringIO())
        self.assertEqual(self._counts(), before)
        self.assertEqual(
            before,
            {
                "users": 3,
                "terms": 1,
                "courses": 3,
                "assignments": 6,
                "students": 3,
                "audit_uploads": 4,
                "observatory_pillars": 5,
            },
        )

    def test_reset_reseeds_only_demo_namespace(self):
        sentinel = User.objects.create_user(
            username="build_week_reset_sentinel", password="test-only-password"
        )
        call_command("seed_build_week_demo", reset=True, stdout=StringIO())
        self.assertTrue(User.objects.filter(pk=sentinel.pk).exists())
        self.assertEqual(self._counts()["users"], 3)
        self.assertEqual(self._counts()["courses"], 3)

    def test_accounts_authenticate_with_expected_roles_and_profiles(self):
        expected = {
            "faculty_demo": ("FacultyDemo2026!", "LECTURER", False),
            "coordinator_demo": (
                "CoordinatorDemo2026!",
                "PROGRAM_COORDINATOR",
                False,
            ),
            "leader_demo": ("LeaderDemo2026!", "HOD", True),
        }
        for username, (password, role_key, superuser) in expected.items():
            with self.subTest(username=username):
                user = authenticate(username=username, password=password)
                self.assertIsNotNone(user)
                self.assertEqual(user.is_superuser, superuser)
                profile = StaffProfile.objects.get(user=user)
                self.assertEqual(profile.role.key, role_key)
                self.assertEqual(profile.branch, "Muscat")
                self.assertTrue(
                    UserRole.objects.filter(user=user, role__key=role_key).exists()
                )

    def test_reference_data_and_committed_media_exist(self):
        term = AcademicTermSequence.objects.get(term_label="Build Week 2026 Demo")
        self.assertTrue(term.is_active)
        self.assertEqual(
            set(Course.objects.filter(code__in=DEMO_COURSES).values_list("code", flat=True)),
            set(DEMO_COURSES),
        )
        request = CourseAuditRequest.objects.get(course__code="DEMO1101")
        linked_names = set(request.uploads.values_list("artifact__file", flat=True))
        self.assertEqual(linked_names, set(DEMO_MEDIA))
        for relative in DEMO_MEDIA:
            with self.subTest(relative=relative):
                self.assertTrue((Path(settings.MEDIA_ROOT) / relative).is_file())

    def test_cdp_has_substantial_approved_plan_and_demo_ai_reviews(self):
        cdp = CDPDocument.objects.get(
            course_code="DEMO1101", academic_year="Build Week 2026 Demo"
        )
        self.assertEqual(cdp.status, "APPROVED")
        self.assertGreaterEqual(len(cdp.data["weekly_theory"]), 12)
        self.assertGreaterEqual(len(cdp.data["weekly_practical"]), 12)
        self.assertEqual(len(cdp.data["clos"]), 3)
        jobs = CDPAIReviewJob.objects.filter(cdp_document=cdp)
        self.assertEqual(jobs.count(), 2)
        self.assertFalse(jobs.exclude(status="COMPLETED").exists())
        self.assertFalse(jobs.exclude(model_used=DEMO_MODEL).exists())
        self.assertTrue(
            all(job.output_json.get("schema_version") == "cdp_ai_review_v3_bundle" for job in jobs)
        )

    def test_advising_profiles_import_and_ai_outputs_are_ready(self):
        profiles = AdvisingStudentProfile.objects.filter(student_id__in=DEMO_STUDENTS)
        self.assertEqual(profiles.count(), 3)
        self.assertEqual(
            AdvisingImportBatch.objects.filter(
                summary_json__demo_namespace="build_week_2026_demo", status="IMPORTED"
            ).count(),
            1,
        )
        self.assertEqual(
            AdvisingAIJob.objects.filter(profile__in=profiles, status="COMPLETED").count(),
            3,
        )
        self.assertEqual(
            AdvisingAIOutput.objects.filter(student__in=profiles, status="READY").count(),
            6,
        )
        self.assertTrue(profiles.get(student_id="DEMO-STU-003").is_on_probation)

    def test_course_audit_and_qa_evidence_are_connected(self):
        request = CourseAuditRequest.objects.get(course__code="DEMO1101")
        self.assertEqual(request.status, "SENT_TO_PC")
        self.assertEqual(request.uploads.count(), 4)
        self.assertEqual(len(request.audit_result_json["pc_review"]), 4)
        self.assertEqual(len(request.audit_result_json["cc_review"]), 8)
        self.assertTrue(
            CourseAuditAIJob.objects.filter(
                request=request, status="COMPLETED", model_used=DEMO_MODEL
            ).exists()
        )
        qa = CourseFileAudit.objects.get(course__code="DEMO1101")
        self.assertEqual(qa.items.count(), 16)
        self.assertGreater(qa.items.values("system_status").distinct().count(), 3)
        self.assertTrue(
            CourseAttendanceSelfAssessment.objects.filter(course__code="DEMO1101").exists()
        )
        self.assertTrue(
            CourseElearningVerification.objects.filter(
                course__code="DEMO1101", status="CLOSED"
            ).exists()
        )
        self.assertTrue(
            CourseReviewVerificationEntry.objects.filter(
                course_offering__course__code="DEMO1101", status="CONFIRMED"
            ).exists()
        )

    def test_moderation_grade_analysis_fyp_and_observatory_render_data_exist(self):
        self.assertTrue(
            ExamModerationRequest.objects.filter(
                course_code="DEMO1101", status="MODERATION_APPROVED"
            ).exists()
        )
        grade = FinalResultsOffering.objects.get(
            course__code="DEMO1101", academic_year="Build Week 2026 Demo"
        )
        self.assertEqual(grade.approval_status, "APPROVED")
        self.assertEqual(grade.roster_entries.count(), 3)
        self.assertTrue(
            FYPProjectWorkspace.objects.filter(reference_code="BW26-FYP-001").exists()
        )
        run = ObservatoryAnalysisRun.objects.get(
            model_profile__demo_namespace="build_week_2026_demo"
        )
        self.assertEqual(run.status, "COMPLETED")
        self.assertEqual(run.pillar_analyses.filter(status="COMPLETED").count(), 5)
        self.assertTrue(
            ObservatorySynthesis.objects.filter(run=run, status="COMPLETED").exists()
        )
        research = run.pillar_analyses.get(pillar_key="research_knowledge")
        self.assertEqual(research.output_json["confidence_level"], "low")

    def test_recommended_judge_pages_load_for_each_persona(self):
        cdp = CDPDocument.objects.get(
            course_code="DEMO1101", academic_year="Build Week 2026 Demo"
        )
        owner_job = cdp.ai_review_jobs.get(purpose="OWNER_REVIEW")
        audit = CourseAuditRequest.objects.get(course__code="DEMO1101")
        moderation = ExamModerationRequest.objects.get(
            course_code="DEMO1101", academic_year="Build Week 2026 Demo"
        )
        results = FinalResultsOffering.objects.get(
            course__code="DEMO1101", academic_year="Build Week 2026 Demo"
        )
        workspace = FYPProjectWorkspace.objects.get(reference_code="BW26-FYP-001")
        routes = {
            "faculty_demo": (
                reverse("dashboard_home"),
                reverse("cdp_preview", args=[cdp.pk]),
                reverse("cdp_ai_review_job_status", args=[cdp.pk, owner_job.pk]),
                reverse("course_audit_detail", args=[audit.pk]),
                reverse("course_workspace:semester_qa_compliance"),
                reverse("exam_moderation_edit", args=[moderation.pk]),
                reverse("final_results_offering_detail", args=[results.pk]),
                reverse(
                    "final_year_projects:project_workspace_detail",
                    args=[workspace.pk],
                ),
            ),
            "coordinator_demo": (
                reverse("dashboard_home"),
                reverse("cdp_list"),
                reverse("course_audit_detail", args=[audit.pk]),
                reverse("advising_list"),
                reverse("course_workspace:course_review_reports"),
                reverse("course_workspace:course_review_reports_verify_queue"),
                reverse("exam_moderation_list"),
                reverse("final_results_list"),
                reverse("final_year_projects:home"),
            ),
            "leader_demo": (
                reverse("dashboard_home"),
                reverse("advising_list"),
                reverse("course_audit_list"),
                reverse("course_workspace:course_review_reports"),
                reverse("exam_moderation_list"),
                reverse("final_results_offering_detail", args=[results.pk]),
                reverse(
                    "final_year_projects:project_workspace_detail",
                    args=[workspace.pk],
                ),
                reverse("observatory:overview"),
            ),
        }
        for username, urls in routes.items():
            self.client.force_login(User.objects.get(username=username))
            for url in urls:
                with self.subTest(username=username, url=url):
                    response = self.client.get(url, HTTP_HOST="localhost")
                    self.assertEqual(response.status_code, 200)
            self.client.logout()


class BuildWeekDemoAISelectionTests(TestCase):
    @override_settings(AI_DEMO_MODE=True, OPENAI_API_KEY="")
    @patch("apps.platform_ai.client.requests.post")
    def test_demo_mode_is_deterministic_and_never_calls_network(self, mock_post):
        first, model_1 = call_openai_chat_json(
            [], purpose="advising_student_insight"
        )
        second, model_2 = call_openai_chat_json(
            [], purpose="advising_student_insight"
        )
        self.assertEqual(first, second)
        self.assertEqual(model_1, DEMO_MODEL)
        self.assertEqual(model_2, DEMO_MODEL)
        mock_post.assert_not_called()

    @override_settings(AI_DEMO_MODE=False, OPENAI_API_KEY="")
    @patch("apps.platform_ai.client.requests.post")
    def test_live_mode_without_key_fails_without_demo_fallback(self, mock_post):
        with self.assertRaises(PlatformAIError) as caught:
            call_openai_chat_json([], purpose="advising_student_insight")
        self.assertEqual(caught.exception.code, AIErrorCode.AI_NOT_CONFIGURED)
        mock_post.assert_not_called()
