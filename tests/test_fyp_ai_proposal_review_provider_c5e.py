"""FYP Phase C5E — platform_ai provider integration for AI-assisted proposal review."""

from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import ai_review_provider as provider
from apps.final_year_projects import ai_review_services as ai_services
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import title_bank_services as bank_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPPreviousTitleSourceType,
    FYPProposal,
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


def _run_queued_platform_ai_review(review):
    from apps.final_year_projects.ai_review_tasks import run_fyp_proposal_ai_review_task

    run_fyp_proposal_ai_review_task(review.pk)
    review.refresh_from_db()
    return review


def _slot(n: int) -> dict:
    return {
        "title": f"C5E Title {n}",
        "description": f"C5E Abstract {n}",
        "objectives": f"C5E Obj {n}",
        "expected_outcomes": f"C5E Out {n}",
        "nature_of_project": f"C5E Nat {n}",
        "software_used": f"C5E Sw {n}",
        "idea_source": f"C5E Idea {n}",
    }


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


@override_settings(**_BASE_FLAGS)
class FYPAIProposalReviewProviderC5ETests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.pc = User.objects.create_user("c5e_pc", "c5e_pc@test.edu", "pass")
        cls.coord = User.objects.create_user("c5e_coord", "c5e_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c5e_sup", "c5e_sup@test.edu", "pass")
        _staff(
            cls.pc,
            unit="C5E FYP Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        _staff(
            cls.coord,
            unit="C5E FYP Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_lec,
        )
        _staff(
            cls.sup,
            unit="C5E FYP Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_lec,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit="C5E FYP Unit",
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

    def test_mock_provider_preserves_c5b_completion_behavior(self):
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.proposal.refresh_from_db()
        self.assertEqual(review.status, FYPProposalAIReviewStatus.COMPLETED)
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION)
        self.assertIn("mock", review.model_used.lower())
        self.assertIn(
            "No previous completed project records are available for comparison.",
            review.similarity_summary,
        )
        self.assertIn("Current-cycle approved proposals:", review.similarity_summary)

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_platform_ai_provider_maps_valid_output(self, mock_call):
        mock_call.return_value = (
            {
                "summary": "Advisory summary for coordinator review.",
                "similarity_summary": "Similarity check: potentially similar completed projects were found.",
                "originality_risk": "MEDIUM",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "HIGH",
                "suggested_improvements": ["Clarify milestones."],
                "suggested_title_revision": "",
                "recommendation": "COORDINATOR_ATTENTION",
                "ethics_or_safety_notes": "",
            },
            "gpt-test-model",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.assertEqual(review.status, FYPProposalAIReviewStatus.PENDING)
        mock_call.assert_not_called()
        _run_queued_platform_ai_review(review)
        self.proposal.refresh_from_db()
        self.assertEqual(review.status, FYPProposalAIReviewStatus.COMPLETED)
        self.assertEqual(review.model_used, "gpt-test-model")
        self.assertEqual(review.originality_risk, FYPProposalAIReviewRisk.MEDIUM)
        self.assertEqual(
            review.recommendation, FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION
        )
        self.assertEqual(review.suggested_improvements, ["Clarify milestones."])
        mock_call.assert_called_once()

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_platform_ai_failure_marks_review_failed_without_state_corruption(self, mock_call):
        mock_call.side_effect = PlatformAIError(
            code=AIErrorCode.AI_NOT_CONFIGURED,
            user_message="not configured",
            admin_message="missing key",
            correlation_id="corr-fail-1",
        )
        before_status = self.proposal.status
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.assertEqual(review.status, FYPProposalAIReviewStatus.PENDING)
        mock_call.assert_not_called()
        _run_queued_platform_ai_review(review)
        self.proposal.refresh_from_db()
        review.refresh_from_db()
        self.assertEqual(review.status, FYPProposalAIReviewStatus.FAILED)
        self.assertEqual(self.proposal.status, before_status)
        self.assertIn("retry", review.user_message.lower())
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_AI_PROPOSAL_REVIEW_FAILED", entity_id=review.pk
            ).exists()
        )

    def test_provider_payload_includes_similarity_context_and_excludes_students(self):
        FYPProposalStudent.objects.create(
            proposal=self.proposal,
            student_id="C5E-STU",
            student_name="Hidden Student",
        )
        from apps.final_year_projects.models import FYPPreviousTitle

        FYPPreviousTitle.objects.create(
            title="Completed Attendance Project",
            normalized_title=bank_services.normalize_project_title("Completed Attendance Project"),
            specialization="Computer Engineering",
            level=ProjectCoordinatorLevel.BTECH_B,
            unit="C5E FYP Unit",
            branch=UtasBranch.MUSCAT,
            academic_year="2025-26",
            semester="S2",
            semester_number=SPRING_2026_SEMESTER_NUMBER,
            student_count=2,
            source_type=FYPPreviousTitleSourceType.MANUAL,
        )
        payload, matches, _current_cycle_matches, _hash, _summary = ai_services.build_provider_review_context(
            self.proposal
        )
        blob = str(payload).lower() + str(matches).lower()
        self.assertNotIn("hidden student", blob)
        self.assertNotIn("c5e-stu", blob)
        self.assertIn("title", payload)
        messages = provider.build_provider_messages(
            payload=payload,
            similarity_matches=matches,
            current_cycle_matches=_current_cycle_matches,
        )
        message_blob = str(messages).lower()
        self.assertIn("previous_completed_projects", message_blob)
        self.assertIn("current_cycle_approved_proposals", message_blob)
        self.assertNotIn("openai", message_blob)
        self.assertNotIn("supervisor", message_blob)

    def test_provider_similarity_summary_always_uses_deterministic_fallback(self):
        normalized = provider.normalize_provider_output(
            {
                "summary": "Advisory summary.",
                "similarity_summary": (
                    "No previous completed projects were identified for comparison."
                ),
                "originality_risk": "LOW",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
                "suggested_improvements": [],
                "suggested_title_revision": "",
                "recommendation": "PROCEED",
                "ethics_or_safety_notes": "",
            },
            fallback_similarity_summary=(
                "No previous completed project records are available for comparison."
            ),
        )
        self.assertEqual(
            normalized["similarity_summary"],
            "No previous completed project records are available for comparison.",
        )

    def test_invalid_provider_values_normalize_safely(self):
        normalized = provider.normalize_provider_output(
            {
                "summary": '{"hidden": "json"}',
                "similarity_summary": "",
                "originality_risk": "EXTREME",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
                "suggested_improvements": "not-a-list",
                "suggested_title_revision": "",
                "recommendation": "AUTO_REJECT",
                "ethics_or_safety_notes": "",
            },
            fallback_similarity_summary="Similarity check: fallback summary.",
        )
        self.assertEqual(normalized["originality_risk"], FYPProposalAIReviewRisk.UNKNOWN)
        self.assertEqual(
            normalized["recommendation"], FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION
        )
        self.assertEqual(normalized["similarity_summary"], "Similarity check: fallback summary.")
        self.assertEqual(normalized["suggested_improvements"], [])

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_pre_decision_rerun_is_blocked_for_same_version(self, mock_call):
        mock_call.return_value = (
            {
                "summary": "First review.",
                "similarity_summary": "Similarity check: none.",
                "originality_risk": "LOW",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
                "suggested_improvements": [],
                "suggested_title_revision": "",
                "recommendation": "PROCEED",
                "ethics_or_safety_notes": "",
            },
            "gpt-test-model",
        )
        first = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_queued_platform_ai_review(first)
        second = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.assertEqual(second.pk, first.pk)
        self.assertEqual(mock_call.call_count, 1)

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_failed_review_can_be_retried(self, mock_call):
        mock_call.side_effect = PlatformAIError(
            code=AIErrorCode.AI_TIMEOUT,
            user_message="timeout",
            admin_message="timeout",
            correlation_id="corr-timeout",
        )
        failed = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_queued_platform_ai_review(failed)
        self.assertEqual(failed.status, FYPProposalAIReviewStatus.FAILED)
        mock_call.side_effect = None
        mock_call.return_value = (
            {
                "summary": "Retry succeeded.",
                "similarity_summary": "Similarity check: none.",
                "originality_risk": "LOW",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
                "suggested_improvements": [],
                "suggested_title_revision": "",
                "recommendation": "PROCEED",
                "ethics_or_safety_notes": "",
            },
            "gpt-test-model",
        )
        retry = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.assertNotEqual(failed.pk, retry.pk)
        self.assertEqual(retry.status, FYPProposalAIReviewStatus.PENDING)
        _run_queued_platform_ai_review(retry)
        self.assertEqual(retry.status, FYPProposalAIReviewStatus.COMPLETED)

    @override_settings(
        **_PLATFORM_AI_FLAGS,
        FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=True,
    )
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_strict_mode_accepts_completed_platform_ai_review(self, mock_call):
        mock_call.return_value = (
            {
                "summary": "Ready for coordinator.",
                "similarity_summary": "Similarity check: none.",
                "originality_risk": "LOW",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
                "suggested_improvements": [],
                "suggested_title_revision": "",
                "recommendation": "PROCEED",
                "ethics_or_safety_notes": "",
            },
            "gpt-test-model",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_queued_platform_ai_review(review)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord,
        )
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)

    @override_settings(
        **_PLATFORM_AI_FLAGS,
        FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=True,
    )
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_strict_mode_blocks_failed_review(self, mock_call):
        mock_call.side_effect = PlatformAIError(
            code=AIErrorCode.AI_NOT_CONFIGURED,
            user_message="missing",
            admin_message="missing",
            correlation_id="corr-strict",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_queued_platform_ai_review(review)
        with self.assertRaises(ValueError):
            coord_services.record_coordinator_proposal_decision(
                proposal=self.proposal,
                decision=CoordinatorProposalDecision.APPROVED,
                decided_by=self.coord,
            )

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_ui_does_not_expose_raw_json(self, mock_call):
        mock_call.return_value = (
            {
                "summary": "Plain staff summary.",
                "similarity_summary": (
                    "Similarity check: no close matches were found in the previous "
                    "completed FYP projects bank for the last 4 FYP semesters."
                ),
                "originality_risk": "LOW",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
                "suggested_improvements": [],
                "suggested_title_revision": "",
                "recommendation": "PROCEED",
                "ethics_or_safety_notes": "",
            },
            "gpt-test-model",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_queued_platform_ai_review(review)
        client = Client()
        client.force_login(self.pc)
        url = reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[self.tpl.unit_cycle.pk, self.tpl.pk, self.proposal.pk],
        )
        response = client.get(url)
        self.assertContains(response, "Similarity check")
        self.assertNotContains(response, '"originality_risk"')
        self.assertNotContains(response, "gpt-test-model")

    def test_supervisor_cannot_request_ai_review(self):
        self.assertFalse(fyp_perm.user_may_request_ai_proposal_review(self.sup, self.proposal))

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_success_creates_coordinator_decision_task(self, mock_call):
        mock_call.return_value = (
            {
                "summary": "Ready.",
                "similarity_summary": "Similarity check: none.",
                "originality_risk": "LOW",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
                "suggested_improvements": [],
                "suggested_title_revision": "",
                "recommendation": "PROCEED",
                "ethics_or_safety_notes": "",
            },
            "gpt-test-model",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        self.assertFalse(
            Task.objects.filter(
                assigned_to=self.coord,
                task_type="FYP_COORDINATOR_PROPOSAL_DECISION",
                status__in=("TODO", "DOING"),
            ).exists()
        )
        _run_queued_platform_ai_review(review)
        self.assertTrue(
            Task.objects.filter(
                assigned_to=self.coord,
                task_type="FYP_COORDINATOR_PROPOSAL_DECISION",
                status__in=("TODO", "DOING"),
            ).exists()
        )

    @override_settings(FYP_AI_REVIEW_PROVIDER="platform_ai", OPENAI_API_KEY="")
    def test_platform_ai_missing_api_key_fails_before_provider_call(self):
        before_count = self.proposal.ai_reviews.count()
        before_status = self.proposal.status
        with self.assertRaises(ValueError) as ctx:
            ai_services.request_proposal_ai_review(
                proposal=self.proposal, requested_by=self.coord
            )
        self.assertIn("retry", str(ctx.exception).lower())
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.ai_reviews.count(), before_count)
        self.assertEqual(self.proposal.status, before_status)
        self.assertFalse(
            Task.objects.filter(
                task_type="FYP_COORDINATOR_PROPOSAL_DECISION",
                status__in=("TODO", "DOING"),
            ).exists()
        )

    @override_settings(FYP_AI_REVIEW_PROVIDER="openrouter")
    def test_invalid_provider_does_not_generate_mock_guidance(self):
        with self.assertRaises(ValueError):
            ai_services.request_proposal_ai_review(
                proposal=self.proposal, requested_by=self.coord
            )
        self.assertFalse(self.proposal.ai_reviews.filter(status="COMPLETED").exists())
        self.proposal.refresh_from_db()
        self.assertNotEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)
        self.assertNotEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_REJECTED)

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_ai_never_sets_coordinator_approved_or_rejected_status(self, mock_call):
        mock_call.return_value = (
            {
                "summary": "Advisory only.",
                "similarity_summary": "Similarity check: none.",
                "originality_risk": "LOW",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
                "suggested_improvements": [],
                "suggested_title_revision": "",
                "recommendation": "PROCEED",
                "ethics_or_safety_notes": "",
            },
            "gpt-test-model",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_queued_platform_ai_review(review)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION)
        self.assertNotEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)
        self.assertNotEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_REJECTED)

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_audit_payload_includes_metadata_without_raw_content(self, mock_call):
        mock_call.return_value = (
            {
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
            },
            "gpt-test-model",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_queued_platform_ai_review(review)
        completed = AuditLog.objects.filter(action="FYP_AI_PROPOSAL_REVIEW_COMPLETED").latest(
            "created_at"
        )
        after_blob = str(completed.after).lower()
        self.assertEqual(completed.after.get("proposal_id"), self.proposal.pk)
        self.assertEqual(completed.after.get("cycle_id"), self.tpl.unit_cycle_id)
        self.assertEqual(completed.after.get("specialization"), self.tpl.specialization)
        self.assertEqual(completed.after.get("level"), self.assignment.level)
        self.assertEqual(completed.after.get("requested_by_id"), self.coord.pk)
        self.assertEqual(completed.after.get("provider"), "platform_ai")
        self.assertEqual(completed.after.get("status"), "COMPLETED")
        self.assertNotIn(self.proposal.description.lower(), after_blob)
        self.assertNotIn("previous_completed_projects", after_blob)
        self.assertNotIn("correlation", after_blob)

    def test_optional_guidance_fields_fold_into_normalized_output(self):
        normalized = provider.normalize_provider_output(
            {
                "summary": "Overview.",
                "similarity_summary": "Similarity check: none.",
                "originality_risk": "LOW",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
                "suggested_improvements": ["Tighten milestones."],
                "suggested_title_revision": "",
                "recommendation": "COORDINATOR_ATTENTION",
                "ethics_or_safety_notes": "Check lab safety.",
                "feasibility_guidance": "Timeline may be tight.",
                "coordinator_focus_areas": "Confirm originality wording.",
            },
            fallback_similarity_summary="Similarity check: fallback.",
        )
        self.assertIn("Feasibility guidance:", normalized["summary"])
        self.assertIn("Coordinator focus areas:", normalized["suggested_improvements"][0])
        self.assertEqual(normalized["ethics_or_safety_notes"], "Check lab safety.")

    def test_insufficient_depth_guardrail_rejects_weak_web_proposal(self):
        proposal_payload = {
            "title": "Online Library Website for Downloading Engineering Notes",
            "description": (
                "A basic web application for file-sharing with login, upload and download. "
                "Limited algorithmic complexity and limited technical innovation. "
                "No hardware integration. Does not demonstrate sufficient engineering design depth."
            ),
            "nature_of_project": "Basic web application",
        }
        normalized = provider.normalize_provider_output(
            {
                "suggested_action": "REQUEST_MODIFICATIONS",
                "action_reason": "Add engineering analysis.",
                "summary": "Overview.",
                "concerns": ["Limited engineering design depth."],
                "risk_levels": {
                    "originality_risk": "LOW",
                    "feasibility_risk": "LOW",
                    "scope_risk": "MEDIUM",
                    "clarity_risk": "LOW",
                    "engineering_depth_risk": "HIGH",
                },
            },
            fallback_similarity_summary=(
                "No previous completed project records are available for comparison."
            ),
            proposal_payload=proposal_payload,
        )
        self.assertEqual(normalized["suggested_action"], "REJECT")

    def test_insufficient_depth_guardrail_does_not_reject_valid_software_project(self):
        proposal_payload = {
            "title": "Cyber-Physical Anomaly Detection for Industrial PLC Networks",
            "description": (
                "Benchmark machine-learning models for protocol-aware anomaly detection with "
                "measurable detection accuracy and latency testing."
            ),
            "nature_of_project": "Software/systems engineering",
        }
        normalized = provider.normalize_provider_output(
            {
                "suggested_action": "REQUEST_MODIFICATIONS",
                "action_reason": "Clarify benchmark dataset.",
                "summary": "Overview.",
                "concerns": ["Testing plan needs more detail."],
                "risk_levels": {
                    "originality_risk": "LOW",
                    "feasibility_risk": "MEDIUM",
                    "scope_risk": "LOW",
                    "clarity_risk": "MEDIUM",
                },
            },
            fallback_similarity_summary=(
                "No previous completed project records are available for comparison."
            ),
            proposal_payload=proposal_payload,
        )
        self.assertEqual(normalized["suggested_action"], "REQUEST_MODIFICATIONS")

    @override_settings(**_PLATFORM_AI_FLAGS)
    @patch("apps.final_year_projects.ai_review_provider.call_openai_chat_json")
    def test_ethics_or_safety_notes_render_on_detail_page(self, mock_call):
        mock_call.return_value = (
            {
                "summary": "Advisory summary.",
                "similarity_summary": "Similarity check: none.",
                "originality_risk": "LOW",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
                "suggested_improvements": [],
                "suggested_title_revision": "",
                "recommendation": "PROCEED",
                "ethics_or_safety_notes": "Confirm ethics approval if human subjects are involved.",
            },
            "gpt-test-model",
        )
        review = ai_services.request_proposal_ai_review(
            proposal=self.proposal, requested_by=self.coord
        )
        _run_queued_platform_ai_review(review)
        client = Client()
        client.force_login(self.pc)
        url = reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[self.tpl.unit_cycle.pk, self.tpl.pk, self.proposal.pk],
        )
        response = client.get(url)
        self.assertContains(response, "Ethics or safety notes")
        self.assertContains(response, "human subjects")
