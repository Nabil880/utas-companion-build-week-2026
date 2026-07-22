"""FYP-AI-REAL-H3 — rigorous prompt contract, display, polling, decision form."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.fyp_ai_prompts import (
    SUGGESTED_ACTION_APPROVE,
    SUGGESTED_ACTION_REJECT,
    SUGGESTED_ACTION_REQUEST_MODIFICATIONS,
    fyp_proposal_review_calibration_examples,
    fyp_proposal_review_system_prompt,
    infer_mock_suggested_action,
    infer_mock_suggested_action_from_payload,
    pack_review_summary_for_storage,
    unpack_review_metadata_from_summary,
)
from apps.final_year_projects.ai_review_provider import normalize_provider_output
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPProposal,
    FYPProposalAIReview,
    FYPProposalAIReviewRecommendation,
    FYPProposalAIReviewStatus,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)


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


def _fill_proposal(proposal: FYPProposal, title: str) -> None:
    data = _slot(title)
    for field, value in data.items():
        setattr(proposal, field, value)
    proposal.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
    proposal.save()


def _slot(title: str) -> dict:
    return {
        "title": title,
        "description": f"Description for {title}",
        "objectives": "Primary objective",
        "expected_outcomes": "Measurable outcome",
        "nature_of_project": "Hardware/software",
        "software_used": "Arduino IDE",
        "idea_source": "Coursework",
    }


_H3_FLAGS = dict(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=False,
    FYP_ENABLE_AI_PROPOSAL_REVIEW=True,
    FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=True,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
    FYP_ENABLE_HOU_APPROVAL=True,
    FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=False,
    FYP_ENABLE_ADVANCED_WORKFLOW=False,
    FYP_AI_REVIEW_PROVIDER="mock",
)


class FYPAIPromptQualityH3PromptTests(TestCase):
    def setUp(self):
        self.prompt = fyp_proposal_review_system_prompt()

    def test_system_prompt_advisory_only(self):
        self.assertIn("advisory", self.prompt.lower())
        self.assertIn("You are not approving or rejecting", self.prompt)

    def test_system_prompt_lpc_official_decision(self):
        self.assertIn("Level Project Coordinator makes the official decision", self.prompt)

    def test_system_prompt_no_official_approval_rejection(self):
        self.assertIn("Do not assign official approval or rejection", self.prompt)

    def test_system_prompt_rigorous_not_yes_man(self):
        self.assertIn("not a yes-man", self.prompt.lower())

    def test_system_prompt_includes_evaluation_criteria(self):
        for phrase in (
            "Engineering depth",
            "Feasibility within one FYP cycle",
            "Scope focus",
            "Measurable outcomes",
            "Technical contribution",
        ):
            self.assertIn(phrase, self.prompt)

    def test_system_prompt_instructs_reject_for_insufficient_depth(self):
        self.assertIn("Recommend rejection when the proposal lacks sufficient engineering depth", self.prompt)

    def test_system_prompt_instructs_modifications_for_over_scoped(self):
        self.assertIn("too broad", self.prompt.lower())

    def test_system_prompt_reject_criteria_for_simple_websites(self):
        for phrase in (
            "simple website",
            "file-sharing",
            "basic crud",
            "login/upload/download/search",
        ):
            self.assertIn(phrase, self.prompt.lower())

    def test_system_prompt_reject_when_insufficient_depth(self):
        self.assertIn(
            "recommend REJECT rather than APPROVE WITH MODIFICATIONS",
            self.prompt,
        )

    def test_calibration_examples_include_smart_campus_modifications(self):
        examples = fyp_proposal_review_calibration_examples()
        self.assertIn("REQUEST_MODIFICATIONS", examples)
        self.assertIn("smart campus", examples.lower())

    def test_calibration_examples_include_online_library_reject(self):
        examples = fyp_proposal_review_calibration_examples()
        self.assertIn("REJECT", examples)
        self.assertIn("online notes library", examples.lower())
        self.assertIn("file-sharing", examples.lower())


class FYPAIPromptQualityH3NormalizationTests(TestCase):
    def test_suggested_action_approve_maps_to_staff_display(self):
        from apps.final_year_projects.proposal_review_display import suggested_coordinator_action_label
        from apps.final_year_projects.models import FYPProposalAIReview

        out = normalize_provider_output(
            {
                "suggested_action": "APPROVE",
                "action_reason": "Feasible scope.",
                "summary": "Overview text.",
                "risk_levels": {
                    "originality_risk": "LOW",
                    "feasibility_risk": "LOW",
                    "scope_risk": "LOW",
                    "clarity_risk": "LOW",
                },
            },
            fallback_similarity_summary="No matches.",
        )
        self.assertEqual(out["recommendation"], FYPProposalAIReviewRecommendation.PROCEED)
        review = FYPProposalAIReview(
            status=FYPProposalAIReviewStatus.COMPLETED,
            recommendation=out["recommendation"],
            summary=out["summary"],
        )
        self.assertEqual(suggested_coordinator_action_label(review), "Approve")

    def test_suggested_action_modifications_maps_to_staff_display(self):
        from apps.final_year_projects.proposal_review_display import suggested_coordinator_action_label
        from apps.final_year_projects.models import FYPProposalAIReview

        out = normalize_provider_output(
            {
                "suggested_action": "REQUEST_MODIFICATIONS",
                "action_reason": "Too broad.",
                "summary": "Overview.",
                "risk_levels": {
                    "originality_risk": "LOW",
                    "feasibility_risk": "MEDIUM",
                    "scope_risk": "HIGH",
                    "clarity_risk": "MEDIUM",
                },
            },
            fallback_similarity_summary="No matches.",
        )
        self.assertEqual(out["recommendation"], FYPProposalAIReviewRecommendation.REVISE)
        review = FYPProposalAIReview(
            status=FYPProposalAIReviewStatus.COMPLETED,
            recommendation=out["recommendation"],
            summary=out["summary"],
        )
        self.assertEqual(suggested_coordinator_action_label(review), "Approve with modifications")

    def test_suggested_action_reject_maps_to_staff_display(self):
        from apps.final_year_projects.proposal_review_display import suggested_coordinator_action_label
        from apps.final_year_projects.models import FYPProposalAIReview

        out = normalize_provider_output(
            {
                "suggested_action": "REJECT",
                "action_reason": "Insufficient engineering depth.",
                "summary": "Overview.",
                "risk_levels": {
                    "originality_risk": "LOW",
                    "feasibility_risk": "LOW",
                    "scope_risk": "MEDIUM",
                    "clarity_risk": "LOW",
                    "engineering_depth_risk": "HIGH",
                },
            },
            fallback_similarity_summary="No matches.",
        )
        self.assertEqual(out["recommendation"], FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION)
        review = FYPProposalAIReview(
            status=FYPProposalAIReviewStatus.COMPLETED,
            recommendation=out["recommendation"],
            summary=out["summary"],
        )
        self.assertEqual(suggested_coordinator_action_label(review), "Reject")

    def test_old_provider_response_without_suggested_action_still_works(self):
        out = normalize_provider_output(
            {
                "summary": "Legacy summary.",
                "recommendation": "PROCEED",
                "originality_risk": "LOW",
                "feasibility_risk": "LOW",
                "scope_risk": "LOW",
                "clarity_risk": "LOW",
            },
            fallback_similarity_summary="No matches.",
        )
        self.assertEqual(out["recommendation"], FYPProposalAIReviewRecommendation.PROCEED)
        self.assertIn("Legacy summary", out["summary"])

    def test_action_reason_packed_and_unpacked(self):
        packed = pack_review_summary_for_storage(
            summary="Overview only.",
            action_reason="Needs narrower scope.",
            suggested_action=SUGGESTED_ACTION_REQUEST_MODIFICATIONS,
        )
        overview, reason, suggested_action = unpack_review_metadata_from_summary(packed)
        self.assertEqual(overview, "Overview only.")
        self.assertEqual(reason, "Needs narrower scope.")
        self.assertEqual(suggested_action, SUGGESTED_ACTION_REQUEST_MODIFICATIONS)
        self.assertNotIn(reason, overview)

    def test_legacy_coordinator_attention_without_suggested_action(self):
        from apps.final_year_projects.proposal_review_display import suggested_coordinator_action_label
        from apps.final_year_projects.models import FYPProposalAIReview

        review = FYPProposalAIReview(
            status=FYPProposalAIReviewStatus.COMPLETED,
            recommendation=FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION,
            summary="Legacy advisory overview without suggested_action metadata.",
        )
        label = suggested_coordinator_action_label(review)
        self.assertEqual(label, "Coordinator attention needed")
        self.assertNotEqual(label, "Reject")

    def test_calibration_proposals_mock_actions(self):
        cases = [
            (
                "Smart E-Cart Using Arduino and RFID",
                SUGGESTED_ACTION_APPROVE,
            ),
            (
                "Smart Traffic Light System Using Arduino to Reduce Congestion",
                SUGGESTED_ACTION_APPROVE,
            ),
            (
                "Smart Campus System Using Arduino, AI, IoT, Mobile App, Solar Power, and Cloud Dashboard",
                SUGGESTED_ACTION_REQUEST_MODIFICATIONS,
            ),
            (
                "Online Library Website for Downloading Engineering Notes",
                SUGGESTED_ACTION_REJECT,
            ),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(
                    infer_mock_suggested_action(title=title, description=""),
                    expected,
                )

    def test_online_library_payload_rejects_with_full_proposal_text(self):
        payload = {
            "title": "Online Library Website for Downloading Engineering Notes",
            "description": (
                "A basic web application for file-sharing with login, upload and download. "
                "Limited algorithmic complexity and limited technical innovation. "
                "No hardware integration. Does not demonstrate sufficient engineering design depth."
            ),
            "objectives": "Provide note downloads.",
            "expected_outcomes": "Working website.",
            "nature_of_project": "Weak engineering prototype",
            "software_used": "HTML, PHP",
            "idea_source": "Students",
        }
        self.assertEqual(
            infer_mock_suggested_action_from_payload(payload),
            SUGGESTED_ACTION_REJECT,
        )


ONLINE_LIBRARY_PROPOSAL_PAYLOAD = {
    "title": "Online Library Website for Downloading Engineering Notes",
    "description": (
        "A basic web application for file-sharing with login, upload and download, categories, "
        "and search. Limited algorithmic complexity and limited technical innovation. "
        "No hardware integration. Does not demonstrate sufficient engineering design depth."
    ),
    "objectives": "Provide downloadable engineering notes.",
    "expected_outcomes": "Working note portal.",
    "nature_of_project": "Basic web application",
    "software_used": "HTML, CSS, PHP, MySQL",
    "idea_source": "Students",
}

SMART_CAMPUS_PROPOSAL_PAYLOAD = {
    "title": "Smart Campus System Using Arduino, AI, IoT, Mobile App, Solar Power, and Cloud Dashboard",
    "description": (
        "Combine attendance, energy monitoring, security cameras, RFID, AI analytics, mobile app, "
        "and solar power into one campus platform."
    ),
    "objectives": "Build integrated smart campus.",
    "expected_outcomes": "Multiple subsystems deployed.",
    "nature_of_project": "Systems integration",
    "software_used": "Arduino, Python, cloud",
    "idea_source": "Industry",
}

VALID_SOFTWARE_ENGINEERING_PAYLOAD = {
    "title": "Cyber-Physical Anomaly Detection for Industrial PLC Networks",
    "description": (
        "Design and benchmark machine-learning models for protocol-aware anomaly detection with "
        "measurable detection accuracy, false-positive rate, and latency testing on a simulated OT "
        "network testbed."
    ),
    "objectives": "Detect anomalies in PLC traffic.",
    "expected_outcomes": "Benchmarked detection metrics.",
    "nature_of_project": "Software/systems engineering",
    "software_used": "Python, SCADA simulator",
    "idea_source": "Industry",
}


class FYPAIPromptQualityH4NormalizationTests(TestCase):
    def _normalize(self, raw: dict, *, proposal_payload: dict | None = None):
        return normalize_provider_output(
            raw,
            fallback_similarity_summary=(
                "No previous completed project records are available for comparison."
            ),
            proposal_payload=proposal_payload,
        )

    def test_online_library_provider_modifications_normalizes_to_reject(self):
        out = self._normalize(
            {
                "suggested_action": "REQUEST_MODIFICATIONS",
                "action_reason": "Add more detail.",
                "summary": "Advisory overview.",
                "concerns": ["Limited engineering design depth."],
                "risk_levels": {
                    "originality_risk": "LOW",
                    "feasibility_risk": "LOW",
                    "scope_risk": "MEDIUM",
                    "clarity_risk": "LOW",
                    "engineering_depth_risk": "HIGH",
                },
            },
            proposal_payload=ONLINE_LIBRARY_PROPOSAL_PAYLOAD,
        )
        self.assertEqual(out["suggested_action"], SUGGESTED_ACTION_REJECT)
        self.assertIn("engineering design depth", out["action_reason"].lower())

    def test_smart_campus_stays_request_modifications(self):
        out = self._normalize(
            {
                "suggested_action": "REQUEST_MODIFICATIONS",
                "action_reason": "Too many subsystems for one cycle.",
                "summary": "Advisory overview.",
                "concerns": ["Scope combines multiple unrelated subsystems."],
                "risk_levels": {
                    "originality_risk": "LOW",
                    "feasibility_risk": "MEDIUM",
                    "scope_risk": "HIGH",
                    "clarity_risk": "MEDIUM",
                },
            },
            proposal_payload=SMART_CAMPUS_PROPOSAL_PAYLOAD,
        )
        self.assertEqual(out["suggested_action"], SUGGESTED_ACTION_REQUEST_MODIFICATIONS)

    def test_smart_e_cart_stays_approve(self):
        out = self._normalize(
            {
                "suggested_action": "APPROVE",
                "action_reason": "Feasible prototype scope.",
                "summary": "Advisory overview.",
                "risk_levels": {
                    "originality_risk": "LOW",
                    "feasibility_risk": "LOW",
                    "scope_risk": "LOW",
                    "clarity_risk": "LOW",
                },
            },
            proposal_payload={
                "title": "Smart E-Cart Using Arduino and RFID",
                "description": "RFID cart prototype with measurable checkout testing.",
            },
        )
        self.assertEqual(out["suggested_action"], SUGGESTED_ACTION_APPROVE)

    def test_valid_software_engineering_not_auto_rejected(self):
        out = self._normalize(
            {
                "suggested_action": "REQUEST_MODIFICATIONS",
                "action_reason": "Clarify benchmark dataset size.",
                "summary": "Advisory overview.",
                "concerns": ["Testing plan needs more detail."],
                "risk_levels": {
                    "originality_risk": "LOW",
                    "feasibility_risk": "MEDIUM",
                    "scope_risk": "LOW",
                    "clarity_risk": "MEDIUM",
                },
            },
            proposal_payload=VALID_SOFTWARE_ENGINEERING_PAYLOAD,
        )
        self.assertEqual(out["suggested_action"], SUGGESTED_ACTION_REQUEST_MODIFICATIONS)

    def test_reject_displays_reject_label(self):
        from apps.final_year_projects.proposal_review_display import suggested_coordinator_action_label
        from apps.final_year_projects.models import FYPProposalAIReview, FYPProposalAIReviewStatus

        out = self._normalize(
            {
                "suggested_action": "REJECT",
                "action_reason": "Insufficient engineering depth.",
                "summary": "Overview.",
                "risk_levels": {
                    "originality_risk": "LOW",
                    "feasibility_risk": "LOW",
                    "scope_risk": "MEDIUM",
                    "clarity_risk": "LOW",
                    "engineering_depth_risk": "HIGH",
                },
            },
            proposal_payload=ONLINE_LIBRARY_PROPOSAL_PAYLOAD,
        )
        review = FYPProposalAIReview(
            status=FYPProposalAIReviewStatus.COMPLETED,
            recommendation=out["recommendation"],
            summary=out["summary"],
        )
        self.assertEqual(suggested_coordinator_action_label(review), "Reject")


@override_settings(**_H3_FLAGS)
class FYPAIPromptQualityH3UITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.pc = User.objects.create_user("h3_pc", "h3_pc@test.edu", "pass")
        cls.coord = User.objects.create_user("h3_coord", "h3_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("h3_sup", "h3_sup@test.edu", "pass")
        for u in (cls.pc, cls.coord, cls.sup):
            _staff(
                u,
                unit="H3 FYP Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=cls.role_lec,
            )
        cls.pc.staff_profile.role = cls.role_pc
        cls.pc.staff_profile.save()
        cls.tpl = FYPTemplate.objects.create(
            unit="H3 FYP Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2065-66",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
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
            slots=[_slot("Smart E-Cart Using Arduino and RFID")],
            submit_final=True,
            bypass_deadline=False,
        )
        cls.proposal = FYPProposal.objects.get(assignment=cls.assignment, slot=1)

    def _detail_url(self):
        return reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[self.cycle.pk, self.tpl.pk, self.proposal.pk],
        )

    def _request_ai_url(self):
        return reverse(
            "final_year_projects:request_ai_proposal_review",
            args=[self.proposal.pk],
        )

    def test_ai_card_shows_approve_with_modifications_wording(self):
        fyp_services.update_supervisor_required_proposal_count(
            assignment=self.assignment, new_count=2, actor=self.pc
        )
        mod_proposal = FYPProposal.objects.get(assignment=self.assignment, slot=2)
        _fill_proposal(
            mod_proposal,
            "Smart Campus System Using Arduino, AI, IoT, Mobile App, Solar Power, and Cloud Dashboard",
        )
        c = Client()
        c.force_login(self.coord)
        c.post(
            reverse(
                "final_year_projects:request_ai_proposal_review",
                args=[mod_proposal.pk],
            )
        )
        r = c.get(
            reverse(
                "final_year_projects:specialization_proposal_detail",
                args=[self.cycle.pk, self.tpl.pk, mod_proposal.pk],
            )
        )
        self.assertContains(r, "Approve with modifications")
        self.assertNotContains(r, ">Request modifications<")

    def test_overview_separate_from_action_reason(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "Reason for suggested action")
        self.assertContains(r, "Overview")
        self.assertContains(r, "Clear engineering problem with feasible scope")

    def test_lpc_dropdown_unchanged(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "Select decision")
        self.assertContains(r, ">Approve</option>")
        self.assertContains(r, "Approve with modifications")
        self.assertContains(r, ">Reject</option>")

    def test_ai_card_shows_suggested_coordinator_action(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "Suggested coordinator action")
        self.assertContains(r, "fyp-ai-action-panel")
        self.assertContains(r, "Approve")

    def test_ai_card_shows_reason_for_suggested_action(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "Reason for suggested action")

    def test_risk_labels_include_risk_word(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "Originality risk")
        self.assertContains(r, "Feasibility risk")
        self.assertNotContains(r, ">Originality: Low<")

    def test_pending_includes_auto_refresh_marker(self):
        FYPProposalAIReview.objects.create(
            proposal=self.proposal,
            status=FYPProposalAIReviewStatus.PENDING,
            requested_by=self.coord,
        )
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._detail_url())
        self.assertContains(r, 'data-fyp-ai-live="polling"')
        self.assertContains(r, "This page will update automatically")

    def test_completed_does_not_auto_refresh(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertNotContains(r, 'data-fyp-ai-live="polling"')

    def test_no_auto_refresh_after_lpc_decision(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord,
        )
        FYPProposalAIReview.objects.filter(proposal=self.proposal).update(
            status=FYPProposalAIReviewStatus.PROCESSING
        )
        r = c.get(self._detail_url())
        self.assertNotContains(r, 'data-fyp-ai-live="polling"')

    def test_decision_form_requires_explicit_selection(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": "",
                "remarks": "",
                "approved_title": "",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "This field is required.")

    def test_decision_form_no_default_approve_selected(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "Select decision")
        self.assertNotContains(r, '<option value="APPROVED" selected>')

    def test_approve_still_works_after_explicit_selection(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        post = c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": CoordinatorProposalDecision.APPROVED,
                "remarks": "",
                "approved_title": "",
            },
        )
        self.assertEqual(post.status_code, 302)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)

    def test_modifications_and_reject_still_work(self):
        from apps.final_year_projects import ai_review_services as ai_services

        fyp_services.update_supervisor_required_proposal_count(
            assignment=self.assignment, new_count=2, actor=self.pc
        )
        mod_proposal = FYPProposal.objects.get(assignment=self.assignment, slot=2)
        _fill_proposal(mod_proposal, "H3 modifications candidate")
        fyp_services.update_supervisor_required_proposal_count(
            assignment=self.assignment, new_count=3, actor=self.pc
        )
        rej_proposal = FYPProposal.objects.get(assignment=self.assignment, slot=3)
        _fill_proposal(rej_proposal, "H3 reject candidate")
        ai_services.request_proposal_ai_review(proposal=mod_proposal, requested_by=self.coord)
        ai_services.request_proposal_ai_review(proposal=rej_proposal, requested_by=self.coord)
        coord_services.record_coordinator_proposal_decision(
            proposal=mod_proposal,
            decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            decided_by=self.coord,
            remarks="Narrow scope",
        )
        coord_services.record_coordinator_proposal_decision(
            proposal=rej_proposal,
            decision=CoordinatorProposalDecision.REJECTED,
            decided_by=self.coord,
            remarks="Insufficient depth",
        )
        mod_proposal.refresh_from_db()
        rej_proposal.refresh_from_db()
        self.assertEqual(mod_proposal.status, FYPProposal.STATUS_REVISION_REQUESTED)
        self.assertEqual(rej_proposal.status, FYPProposal.STATUS_COORDINATOR_REJECTED)

    def test_no_raw_json_in_ui(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertNotContains(r, "output_json")
        self.assertNotContains(r, "suggested_action")

    def test_poll_endpoint_returns_json(self):
        review = FYPProposalAIReview.objects.create(
            proposal=self.proposal,
            status=FYPProposalAIReviewStatus.PROCESSING,
            requested_by=self.coord,
        )
        c = Client()
        c.force_login(self.coord)
        url = reverse(
            "final_year_projects:proposal_ai_review_poll",
            args=[self.proposal.pk],
        )
        r = c.get(url)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["status"], FYPProposalAIReviewStatus.PROCESSING)
        self.assertTrue(data["should_poll"])
        review.status = FYPProposalAIReviewStatus.COMPLETED
        review.save(update_fields=["status"])
        r2 = c.get(url)
        self.assertFalse(r2.json()["should_poll"])


@override_settings(**_H3_FLAGS)
class FYPProposalDetailUIH3CTests(FYPAIPromptQualityH3UITests):
    def test_proposal_content_appears_before_ai_proposal_review(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        html = r.content.decode()
        self.assertLess(html.find('<h2>Proposal content</h2>'), html.find('id="ai-review-guidance"'))

    def test_ai_proposal_review_card_title(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "AI Proposal Review")
        self.assertNotContains(r, "AI-assisted guidance")

    def test_summary_shows_ai_proposal_review_ready(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "AI Proposal Review: Ready")
        self.assertNotContains(r, "AI-assisted review: Review guidance ready")

    def test_summary_shows_lpc_decision_awaiting(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "LPC Decision: Awaiting decision")
        self.assertNotContains(r, "Coordinator: Awaiting coordinator decision")

    def test_main_badge_avoids_repeated_awaiting_coordinator(self):
        c = Client()
        c.force_login(self.coord)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "In review")
        self.assertNotContains(r, "Awaiting coordinator decision")

    def test_proposal_content_sections_render(self):
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._detail_url())
        self.assertContains(r, "fyp-proposal-content__section")
        self.assertContains(r, "Description")
        self.assertContains(r, "Objectives")
        self.assertContains(r, "Software/tools")

    def test_decision_form_hidden_until_ai_completed(self):
        FYPProposalAIReview.objects.create(
            proposal=self.proposal,
            status=FYPProposalAIReviewStatus.PENDING,
            requested_by=self.coord,
        )
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._detail_url())
        self.assertNotContains(r, 'name="decision"')
        self.assertContains(r, "AI-assisted review is being prepared")
