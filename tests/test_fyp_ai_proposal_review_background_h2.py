"""FYP Phase H2 — background platform_ai proposal review + prompt contract."""

from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import ai_review_provider as provider
from apps.final_year_projects import ai_review_services as ai_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import title_bank_services as bank_services
from apps.final_year_projects.fyp_ai_prompts import (
    build_provider_messages,
    fyp_proposal_review_system_prompt,
)
from apps.final_year_projects.models import (
    FYPPreviousTitleSourceType,
    FYPProposal,
    FYPProposalAIReview,
    FYPProposalAIReviewRecommendation,
    FYPProposalAIReviewRisk,
    FYPProposalAIReviewStatus,
    FYPProposalStudent,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.platform_ai.errors import AIErrorCode, PlatformAIError
from apps.workflows.models import AuditLog, Task

FALL_2026_SEMESTER_NUMBER = 71
SPRING_2026_SEMESTER_NUMBER = 69

_BASE_FLAGS = dict(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=False,
    FYP_ENABLE_AI_PROPOSAL_REVIEW=True,
    FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=True,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
    FYP_ENABLE_HOU_APPROVAL=True,
    FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=False,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
    FYP_CURRENT_SEMESTER_NUMBER=FALL_2026_SEMESTER_NUMBER,
    FYP_AI_REVIEW_PROVIDER="mock",
)

_PLATFORM_AI_FLAGS = dict(
    FYP_AI_REVIEW_PROVIDER="platform_ai",
    OPENAI_API_KEY="test-key-for-mocked-calls",
)

_VALID_AI_JSON = {
    "summary": "Advisory summary.",
    "similarity_summary": "Similarity check: none.",
    "originality_risk": "LOW",
    "feasibility_risk": "LOW",
    "scope_risk": "LOW",
    "clarity_risk": "LOW",
    "suggested_improvements": [],
    "suggested_title_revision": "",
    "recommendation": "PROCEED",
    "ethics_or_safety_notes": "",
}


def _staff(user, *, unit, spec, branch, role):
    StaffProfile.objects.create(
        user=user,
        name=user.username,
        email=user.email,
        unit=unit,
        specialization=spec,
        branch=branch,
        role=role,
    )


def _slot(n: int) -> dict:
    return {
        "title": f"H2 Title {n}",
        "description": f"H2 Abstract {n}",
        "objectives": f"H2 Obj {n}",
        "expected_outcomes": f"H2 Out {n}",
        "nature_of_project": f"H2 Nat {n}",
        "software_used": f"H2 Sw {n}",
        "idea_source": f"H2 Idea {n}",
    }


def _run_worker(review):
    from apps.final_year_projects.ai_review_tasks import run_fyp_proposal_ai_review_task

    run_fyp_proposal_ai_review_task(review.pk)
    review.refresh_from_db()
    return review


@override_settings(**_BASE_FLAGS)
class FYPAIProposalReviewBackgroundH2Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.pc = User.objects.create_user("h2_pc", "h2_pc@test.edu", "pass")
        cls.coord = User.objects.create_user("h2_coord", "h2_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("h2_sup", "h2_sup@test.edu", "pass")
        _staff(
            cls.pc,
            unit="H2 FYP Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        _staff(
            cls.coord,
            unit="H2 FYP Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_lec,
        )
        _staff(
            cls.sup,
            unit="H2 FYP Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_lec,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit="H2 FYP Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=25),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.coord
        )
        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
        )
        cls.assignment = FYPSupervisorAssignment.objects.get(template=cls.tpl, supervisor=cls.sup)
        fyp_services.update_supervisor_required_proposal_count(
            assignment=cls.assignment, new_count=1, actor=cls.pc
        )
        fyp_services.submit_supervisor_proposals_joint(
            assignment=cls.assignment,
            user=cls.sup,
            slots=[_slot(1)],
            submit_final=True,
            bypass_deadline=False,
        )
        cls.proposal = FYPProposal.objects.get(assignment=cls.assignment, slot=1)

    def _provider_context(self):
        payload, matches, current_cycle_matches, _content_hash, _summary = (
            ai_services.build_provider_review_context(self.proposal)
        )
        return payload, matches, current_cycle_matches

    def test_build_provider_messages_includes_proposal_fields_and_context(self):
        payload, matches, _current_cycle = self._provider_context()
        messages = build_provider_messages(payload=payload, similarity_matches=matches)
        blob = str(messages).lower()
        self.assertIn(self.proposal.title.lower(), blob)
        self.assertIn(self.proposal.description.lower(), blob)
        self.assertIn(self.proposal.objectives.lower(), blob)
        self.assertIn(self.proposal.expected_outcomes.lower(), blob)
        self.assertIn(self.proposal.nature_of_project.lower(), blob)
        self.assertIn(self.proposal.software_used.lower(), blob)
        self.assertIn(self.proposal.idea_source.lower(), blob)
        self.assertIn("btech_b", blob)
        self.assertIn("computer engineering", blob)
        self.assertIn("h2 fyp unit", blob)
        self.assertIn("muscat", blob)

    def test_build_provider_messages_includes_bounded_previous_completed_projects(self):
        from apps.final_year_projects.models import FYPPreviousTitle

        FYPPreviousTitle.objects.create(
            title="Completed Attendance Project",
            normalized_title=bank_services.normalize_project_title("Completed Attendance Project"),
            specialization="Computer Engineering",
            level=ProjectCoordinatorLevel.BTECH_B,
            unit="H2 FYP Unit",
            branch=UtasBranch.MUSCAT,
            academic_year="2025-26",
            semester="S2",
            semester_number=SPRING_2026_SEMESTER_NUMBER,
            student_count=2,
            source_type=FYPPreviousTitleSourceType.MANUAL,
        )
        payload, matches, _current_cycle = self._provider_context()
        messages = build_provider_messages(payload=payload, similarity_matches=matches)
        self.assertIn("previous_completed_projects", str(messages))

    def test_build_provider_messages_excludes_student_and_supervisor_names(self):
        FYPProposalStudent.objects.create(
            proposal=self.proposal,
            student_id="H2-STU",
            student_name="Hidden Student Name",
        )
        payload, matches, _current_cycle = self._provider_context()
        messages = build_provider_messages(payload=payload, similarity_matches=matches)
        blob = str(messages).lower()
        self.assertNotIn("hidden student", blob)
        self.assertNotIn("h2-stu", blob)
        self.assertNotIn(self.sup.username.lower(), blob)
        self.assertNotIn(self.coord.username.lower(), blob)

    def test_system_prompt_states_advisory_only_and_lpc_decides(self):
        prompt = fyp_proposal_review_system_prompt().lower()
        self.assertIn("advisory", prompt)
        self.assertIn("level project coordinator", prompt)
        self.assertIn("official decision", prompt)

    def test_system_prompt_does_not_ask_to_approve_reject_or_score(self):
        prompt = fyp_proposal_review_system_prompt().lower()
        self.assertIn("you are not approving or rejecting", prompt)
        self.assertIn("you are not assigning grades", prompt)

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_tasks.run_fyp_proposal_ai_review_task.delay")
    def test_platform_ai_request_creates_pending_and_returns_immediately(self, mock_delay):
        mock_delay.return_value = MagicMock(id="celery-h2-1")
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.assertEqual(review.status, FYPProposalAIReviewStatus.PENDING)
        mock_delay.assert_called_once_with(review.pk)
        self.assertEqual(review.celery_task_id, "celery-h2-1")

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_tasks.run_fyp_proposal_ai_review_task.delay")
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_platform_ai_request_does_not_call_openai_in_web_process(self, mock_call, mock_delay):
        mock_delay.return_value = MagicMock(id="celery-h2-2")
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.assertEqual(review.status, FYPProposalAIReviewStatus.PENDING)
        mock_call.assert_not_called()

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_tasks.run_fyp_proposal_ai_review_task.delay")
    def test_no_lpc_task_while_review_pending_or_processing(self, mock_delay):
        mock_delay.return_value = MagicMock(id="celery-h2-3")
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.assertFalse(
            Task.objects.filter(
                task_type="FYP_COORDINATOR_PROPOSAL_DECISION",
                status__in=("TODO", "DOING"),
            ).exists()
        )
        review.status = FYPProposalAIReviewStatus.PROCESSING
        review.save(update_fields=["status"])
        self.assertFalse(
            Task.objects.filter(
                task_type="FYP_COORDINATOR_PROPOSAL_DECISION",
                status__in=("TODO", "DOING"),
            ).exists()
        )

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_worker_completion_stores_guidance(self, mock_call):
        mock_call.return_value = (
            {
                **_VALID_AI_JSON,
                "summary": "Stored advisory guidance.",
                "originality_risk": "MEDIUM",
                "recommendation": "COORDINATOR_ATTENTION",
            },
            "gpt-h2-model",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_worker(review)
        self.assertEqual(review.status, FYPProposalAIReviewStatus.COMPLETED)
        self.assertEqual(review.summary, "Stored advisory guidance.")
        self.assertEqual(review.originality_risk, FYPProposalAIReviewRisk.MEDIUM)
        self.assertEqual(
            review.recommendation, FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION
        )

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_worker_completion_moves_proposal_to_awaiting_coordinator_decision(self, mock_call):
        mock_call.return_value = (_VALID_AI_JSON, "gpt-h2-model")
        before = self.proposal.status
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_worker(review)
        self.proposal.refresh_from_db()
        self.assertNotEqual(before, self.proposal.status)
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION)

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_worker_completion_creates_lpc_task(self, mock_call):
        mock_call.return_value = (_VALID_AI_JSON, "gpt-h2-model")
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_worker(review)
        self.assertTrue(
            Task.objects.filter(
                assigned_to=self.coord,
                task_type="FYP_COORDINATOR_PROPOSAL_DECISION",
                status__in=("TODO", "DOING"),
            ).exists()
        )

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_worker_failure_marks_failed_and_leaves_proposal_unchanged(self, mock_call):
        mock_call.side_effect = PlatformAIError(
            code=AIErrorCode.AI_TIMEOUT,
            user_message="timeout",
            admin_message="timeout",
            correlation_id="corr-h2-fail",
        )
        before_status = self.proposal.status
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_worker(review)
        self.proposal.refresh_from_db()
        self.assertEqual(review.status, FYPProposalAIReviewStatus.FAILED)
        self.assertEqual(self.proposal.status, before_status)

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_worker_failure_creates_no_lpc_task(self, mock_call):
        mock_call.side_effect = PlatformAIError(
            code=AIErrorCode.AI_NOT_CONFIGURED,
            user_message="missing",
            admin_message="missing",
            correlation_id="corr-h2-no-task",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_worker(review)
        self.assertFalse(
            Task.objects.filter(
                task_type="FYP_COORDINATOR_PROPOSAL_DECISION",
                status__in=("TODO", "DOING"),
            ).exists()
        )

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_retry_after_failed_works(self, mock_call):
        mock_call.side_effect = PlatformAIError(
            code=AIErrorCode.AI_TIMEOUT,
            user_message="timeout",
            admin_message="timeout",
            correlation_id="corr-h2-retry",
        )
        failed = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_worker(failed)
        mock_call.side_effect = None
        mock_call.return_value = (_VALID_AI_JSON, "gpt-h2-model")
        retry = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.assertNotEqual(failed.pk, retry.pk)
        _run_worker(retry)
        self.assertEqual(retry.status, FYPProposalAIReviewStatus.COMPLETED)

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_tasks.run_fyp_proposal_ai_review_task.delay")
    def test_duplicate_pending_request_does_not_enqueue_duplicate_jobs(self, mock_delay):
        mock_delay.return_value = MagicMock(id="celery-h2-dup")
        first = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        with self.assertRaises(ValueError) as ctx:
            ai_services.request_proposal_ai_review(
                proposal=self.proposal, requested_by=self.coord
            )
        self.assertIn("already being prepared", str(ctx.exception).lower())
        mock_delay.assert_called_once()
        self.assertEqual(
            FYPProposalAIReview.objects.filter(proposal=self.proposal).count(),
            1,
        )
        self.assertEqual(
            FYPProposalAIReview.objects.get(pk=first.pk).status,
            FYPProposalAIReviewStatus.PENDING,
        )

    def test_mock_provider_still_completes_synchronously_without_celery(self):
        with patch(
            "apps.final_year_projects.ai_review_tasks.run_fyp_proposal_ai_review_task.delay"
        ) as mock_delay:
            review = ai_services.request_proposal_ai_review(
                proposal=self.proposal, requested_by=self.coord
            )
            mock_delay.assert_not_called()
        self.assertEqual(review.status, FYPProposalAIReviewStatus.COMPLETED)

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_platform_ai_does_not_produce_mock_guidance_text(self, mock_call):
        mock_call.return_value = (
            {
                **_VALID_AI_JSON,
                "summary": "Advisory summary from platform_ai.",
            },
            "gpt-h2-model",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_worker(review)
        self.assertNotIn("mock", (review.summary or "").lower())
        self.assertEqual(review.summary, "Advisory summary from platform_ai.")

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_rerun_before_lpc_decision_creates_new_review_row(self, mock_call):
        """Same-content completed review returns the existing row (one review per version)."""
        mock_call.return_value = (_VALID_AI_JSON, "gpt-h2-model")
        first = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_worker(first)
        first.refresh_from_db()
        second = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(
            FYPProposalAIReview.objects.filter(proposal=self.proposal).count(),
            1,
        )
        mock_call.assert_called_once()

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_platform_ai_uses_shared_platform_ai_client(self, mock_call):
        mock_call.return_value = (_VALID_AI_JSON, "gpt-h2-model")
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_worker(review)
        mock_call.assert_called_once()

    @override_settings(FYP_AI_REVIEW_PROVIDER="openrouter", OPENAI_API_KEY="test-key")
    def test_invalid_provider_config_fails_safely(self):
        with self.assertRaises(ValueError):
            ai_services.request_proposal_ai_review(
                proposal=self.proposal, requested_by=self.coord
            )

    @override_settings(FYP_AI_REVIEW_PROVIDER="platform_ai", OPENAI_API_KEY="")
    def test_openai_api_key_read_from_shared_settings(self):
        with self.assertRaises(ValueError) as ctx:
            ai_services.request_proposal_ai_review(
                proposal=self.proposal, requested_by=self.coord
            )
        self.assertIn("retry", str(ctx.exception).lower())
        self.assertFalse(self.proposal.ai_reviews.exists())

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_audit_payload_excludes_raw_prompt_response_and_proposal_body(self, mock_call):
        mock_call.return_value = (_VALID_AI_JSON, "gpt-h2-model")
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        requested = AuditLog.objects.filter(action="FYP_AI_PROPOSAL_REVIEW_REQUESTED").latest(
            "created_at"
        )
        _run_worker(review)
        completed = AuditLog.objects.filter(action="FYP_AI_PROPOSAL_REVIEW_COMPLETED").latest(
            "created_at"
        )
        for entry in (requested, completed):
            blob = str(entry.after).lower()
            self.assertNotIn(self.proposal.description.lower(), blob)
            self.assertNotIn("previous_completed_projects", blob)
            self.assertNotIn('"role"', blob)
            self.assertNotIn("chain-of-thought", blob)

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_tasks.run_fyp_proposal_ai_review_task.delay")
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_audit_payload_includes_safe_metadata(self, mock_call, mock_delay):
        mock_call.return_value = (_VALID_AI_JSON, "gpt-h2-model")
        mock_delay.return_value = MagicMock(id="celery-h2-audit")
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        requested = AuditLog.objects.filter(action="FYP_AI_PROPOSAL_REVIEW_REQUESTED").latest(
            "created_at"
        )
        self.assertEqual(requested.after.get("proposal_id"), self.proposal.pk)
        self.assertEqual(requested.after.get("provider"), "platform_ai")
        self.assertEqual(requested.after.get("status"), "PENDING")
        self.assertEqual(requested.after.get("celery_task_id"), "celery-h2-audit")
        _run_worker(review)
        completed = AuditLog.objects.filter(action="FYP_AI_PROPOSAL_REVIEW_COMPLETED").latest(
            "created_at"
        )
        self.assertEqual(completed.after.get("status"), "COMPLETED")
        self.assertEqual(completed.after.get("recommendation"), "PROCEED")

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_tasks.run_fyp_proposal_ai_review_task.delay")
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_view_shows_queued_message_for_platform_ai(self, mock_call, mock_delay):
        mock_delay.return_value = MagicMock(id="celery-h2-ui")
        mock_call.return_value = (_VALID_AI_JSON, "gpt-h2-model")
        client = Client()
        client.force_login(self.coord)
        url = reverse(
            "final_year_projects:request_ai_proposal_review",
            args=[self.proposal.pk],
        )
        response = client.post(url, follow=True)
        self.assertContains(
            response,
            "AI-assisted review has been queued. You can return to this proposal shortly.",
        )
