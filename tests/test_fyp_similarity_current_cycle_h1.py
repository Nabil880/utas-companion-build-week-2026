"""FYP-SIMILARITY-CURRENT-CYCLE-H1 — current-cycle HoU-approved proposal similarity."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import ai_review_provider as provider
from apps.final_year_projects import ai_review_services as ai_services
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import current_cycle_similarity_services as cc_sim
from apps.final_year_projects import hou_package_services as hou_pkg
from apps.final_year_projects import proposal_review_display as review_display
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import title_bank_services as bank_services
from apps.final_year_projects.fyp_ai_prompts import build_provider_messages
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    FYPPreviousTitle,
    FYPProjectWorkspace,
    FYPHoUProposalDecision,
    FYPProposal,
    FYPProposalAIReviewRisk,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from tests.fyp_ai_review_test_helpers import ensure_completed_ai_review_for_proposal

_H1_FLAGS = dict(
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

EECE_UNIT = "H1 Similarity FYP Unit"

SMART_CART_TITLE = "Smart E-Cart RFID Shopping System"
SMART_CART_DESC = (
    "An RFID-enabled smart shopping cart for campus stores with automated checkout."
)
SIMILAR_CART_TITLE = "Smart E-Cart with RFID for campus shopping"
SIMILAR_CART_DESC = (
    "RFID smart cart prototype for automated campus store checkout and billing."
)


def _staff(user, *, unit, spec, branch, role):
    StaffProfile.objects.create(
        user=user,
        name=user.username.replace("_", " ").title(),
        email=user.email,
        unit=unit,
        specialization=spec,
        branch=branch,
        role=role,
    )


def _slot(title, description, *, objectives="Measure checkout time reduction.", outcomes="Working RFID cart prototype."):
    return {
        "title": title,
        "description": description,
        "objectives": objectives,
        "expected_outcomes": outcomes,
        "nature_of_project": "Hardware and software integration",
        "software_used": "Python, Arduino",
        "idea_source": "Industry need",
    }


@override_settings(**_H1_FLAGS)
class FYPCurrentCycleSimilarityH1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("h1_pc", "h1_pc@test.edu", "pass")
        cls.coord = User.objects.create_user("h1_coord", "h1_coord@test.edu", "pass")
        cls.hou = User.objects.create_user("h1_hou", "h1_hou@test.edu", "pass")
        cls.sup1 = User.objects.create_user("h1_sup1", "h1_sup1@test.edu", "pass")
        cls.sup2 = User.objects.create_user("h1_sup2", "h1_sup2@test.edu", "pass")
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.coord, cls.role_lec),
            (cls.hou, cls.role_hou),
            (cls.sup1, cls.role_lec),
            (cls.sup2, cls.role_lec),
        ):
            _staff(u, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        cls.tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=cls.coord,
        )
        for sup in (cls.sup1, cls.sup2):
            fyp_services.assign_supervisor(
                template=cls.tpl,
                level=ProjectCoordinatorLevel.BTECH_B,
                supervisor=sup,
                assigned_by=cls.pc,
            )
        cls.assign1 = FYPSupervisorAssignment.objects.get(template=cls.tpl, supervisor=cls.sup1)
        cls.assign2 = FYPSupervisorAssignment.objects.get(template=cls.tpl, supervisor=cls.sup2)
        fyp_services.update_supervisor_required_proposal_count(
            assignment=cls.assign1, new_count=1, actor=cls.pc
        )
        fyp_services.update_supervisor_required_proposal_count(
            assignment=cls.assign2, new_count=1, actor=cls.pc
        )

    def setUp(self):
        self.tpl.refresh_from_db()
        self.tpl.status = FYPTemplate.STATUS_OPEN
        self.tpl.hou_package_state = ""
        self.tpl.hou_package_round = 1
        self.tpl.save(
            update_fields=["status", "hou_package_state", "hou_package_round", "updated_at"]
        )
        fyp_services.submit_supervisor_proposals_joint(
            assignment=self.assign1,
            user=self.sup1,
            slots=[_slot(SMART_CART_TITLE, SMART_CART_DESC)],
            submit_final=True,
            bypass_deadline=False,
        )
        fyp_services.submit_supervisor_proposals_joint(
            assignment=self.assign2,
            user=self.sup2,
            slots=[_slot(SIMILAR_CART_TITLE, SIMILAR_CART_DESC)],
            submit_final=True,
            bypass_deadline=False,
        )
        self.approved_proposal = FYPProposal.objects.get(assignment=self.assign1, slot=1)
        self.subject_proposal = FYPProposal.objects.get(assignment=self.assign2, slot=1)

    def _lpc_approve(self, proposal):
        ensure_completed_ai_review_for_proposal(proposal, requested_by=self.coord)
        coord_services.record_coordinator_proposal_decision(
            proposal=proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord,
        )
        proposal.refresh_from_db()

    def _hou_approve(self, proposal):
        self._lpc_approve(proposal)
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        hou_pkg.hou_approve_proposal_phase4(
            template=self.tpl, proposal=proposal, actor=self.hou
        )
        proposal.refresh_from_db()

    def test_hou_approved_proposal_included_in_ai_review_context(self):
        self._hou_approve(self.approved_proposal)
        records = cc_sim.build_current_cycle_approved_similarity_records(self.subject_proposal)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["source_type"], "current_cycle_approved_proposal")
        self.assertEqual(records[0]["title"], SMART_CART_TITLE)
        self.assertEqual(records[0]["proposal_id"], self.approved_proposal.pk)

    def test_workspace_created_hou_approved_proposal_included(self):
        self._hou_approve(self.approved_proposal)
        FYPProjectWorkspace.objects.create(
            proposal=self.approved_proposal,
            template=self.tpl,
            unit_cycle=self.cycle,
            title=self.approved_proposal.title,
            level=ProjectCoordinatorLevel.BTECH_B,
            specialization=self.tpl.specialization,
            unit=self.tpl.unit,
            branch=self.tpl.branch,
            supervisor=self.sup1,
            supervisor_name="Supervisor One",
        )
        records = cc_sim.build_current_cycle_approved_similarity_records(self.subject_proposal)
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0]["workspace_status"])

    def test_same_proposal_excluded_from_own_review(self):
        self._hou_approve(self.approved_proposal)
        records = cc_sim.build_current_cycle_approved_similarity_records(self.approved_proposal)
        self.assertEqual(records, [])

    def test_lpc_approved_not_hou_approved_excluded(self):
        self._lpc_approve(self.approved_proposal)
        self.approved_proposal.selected_for_hou = True
        self.approved_proposal.save(update_fields=["selected_for_hou", "updated_at"])
        records = cc_sim.build_current_cycle_approved_similarity_records(self.subject_proposal)
        self.assertEqual(records, [])

    def test_hou_returned_proposal_excluded(self):
        self._lpc_approve(self.approved_proposal)
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.approved_proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.approved_proposal,
            actor=self.hou,
            remarks="Revise scope.",
        )
        records = cc_sim.build_current_cycle_approved_similarity_records(self.subject_proposal)
        self.assertEqual(records, [])

    def test_revision_requested_proposal_excluded(self):
        self._hou_approve(self.approved_proposal)
        self.approved_proposal.status = FYPProposal.STATUS_REVISION_REQUESTED
        self.approved_proposal.save(update_fields=["status", "updated_at"])
        records = cc_sim.build_current_cycle_approved_similarity_records(self.subject_proposal)
        self.assertEqual(records, [])

    def test_archived_slot_proposal_excluded(self):
        self._hou_approve(self.approved_proposal)
        self.approved_proposal.slot = FYP_ARCHIVED_PROPOSAL_SLOT_BASE + self.approved_proposal.pk
        self.approved_proposal.save(update_fields=["slot", "updated_at"])
        records = cc_sim.build_current_cycle_approved_similarity_records(self.subject_proposal)
        self.assertEqual(records, [])

    def test_cross_branch_approved_proposal_excluded(self):
        self._hou_approve(self.approved_proposal)
        tpl_sohar = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.SOHAR,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        tpl_sohar.refresh_from_db()
        assign_s = FYPSupervisorAssignment.objects.create(
            template=tpl_sohar,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup1,
            assigned_by=self.pc,
            required_proposal_count=1,
        )
        other = FYPProposal.objects.create(
            assignment=assign_s,
            slot=1,
            title=SMART_CART_TITLE,
            description=SMART_CART_DESC,
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        FYPHoUProposalDecision.objects.create(
            proposal=other,
            template=tpl_sohar,
            package_round=1,
            decision=FYPHoUProposalDecision.DECISION_APPROVED,
            decided_by=self.hou,
            decided_at=timezone.now(),
        )
        records = cc_sim.build_current_cycle_approved_similarity_records(self.subject_proposal)
        ids = {row["proposal_id"] for row in records}
        self.assertNotIn(other.pk, ids)
        self.assertIn(self.approved_proposal.pk, ids)

    def test_different_cycle_approved_proposal_excluded(self):
        self._hou_approve(self.approved_proposal)
        tpl_other = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2025-26",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        tpl_other.refresh_from_db()
        self.assertNotEqual(tpl_other.unit_cycle_id, self.tpl.unit_cycle_id)
        assign_o = FYPSupervisorAssignment.objects.create(
            template=tpl_other,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup1,
            assigned_by=self.pc,
            required_proposal_count=1,
        )
        other = FYPProposal.objects.create(
            assignment=assign_o,
            slot=1,
            title=SMART_CART_TITLE,
            description=SMART_CART_DESC,
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
            selected_for_hou=True,
        )
        FYPHoUProposalDecision.objects.create(
            proposal=other,
            template=tpl_other,
            package_round=1,
            decision=FYPHoUProposalDecision.DECISION_APPROVED,
            decided_by=self.hou,
            decided_at=timezone.now(),
        )
        records = cc_sim.build_current_cycle_approved_similarity_records(self.subject_proposal)
        ids = {row["proposal_id"] for row in records}
        self.assertNotIn(other.pk, ids)

    def test_same_scope_includes_matching_candidate(self):
        self._hou_approve(self.approved_proposal)
        matches = cc_sim.find_similar_current_cycle_approved_proposals(self.subject_proposal)
        self.assertTrue(matches)
        self.assertEqual(matches[0]["proposal_id"], self.approved_proposal.pk)

    def test_previous_completed_bank_unchanged_by_current_cycle_approval(self):
        self._hou_approve(self.approved_proposal)
        counts = bank_services.sync_previous_titles_from_approved_proposals(all_history=True)
        self.assertEqual(counts["created"], 0)
        self.assertFalse(
            FYPPreviousTitle.objects.filter(source_proposal=self.approved_proposal).exists()
        )

    def test_current_cycle_approved_not_on_previous_completed_browse_page(self):
        self._hou_approve(self.approved_proposal)
        client = Client()
        client.force_login(self.pc)
        url = reverse("final_year_projects:previous_completed_projects")
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, SMART_CART_TITLE)

    def test_provider_context_has_separate_similarity_sources(self):
        self._hou_approve(self.approved_proposal)
        payload, previous_matches, current_cycle_matches, _hash, _summary = (
            ai_services.build_provider_review_context(self.subject_proposal)
        )
        messages = build_provider_messages(
            payload=payload,
            similarity_matches=previous_matches,
            current_cycle_matches=current_cycle_matches,
        )
        blob = str(messages)
        self.assertIn("previous_completed_projects", blob)
        self.assertIn("current_cycle_approved_proposals", blob)
        self.assertTrue(current_cycle_matches)

    def test_mock_provider_warns_on_current_cycle_match_with_empty_bank(self):
        self._hou_approve(self.approved_proposal)
        current_matches = cc_sim.find_similar_current_cycle_approved_proposals(self.subject_proposal)
        payload, _prev, _cc, content_hash, fallback = ai_services.build_provider_review_context(
            self.subject_proposal
        )
        result = provider.run_mock_proposal_review(
            payload=payload,
            similarity_matches=[],
            current_cycle_matches=current_matches,
            content_hash=content_hash,
            fallback_similarity_summary=fallback,
        )
        self.assertIn(result["originality_risk"], (FYPProposalAIReviewRisk.HIGH, FYPProposalAIReviewRisk.MEDIUM))
        self.assertIn("Current-cycle approved proposals:", result["similarity_summary"])
        self.assertIn(
            "Potential similarity with current-cycle approved proposal",
            result["similarity_summary"],
        )

    def test_ui_displays_current_cycle_match_separately(self):
        self._hou_approve(self.approved_proposal)
        review = ai_services.request_proposal_ai_review(
            proposal=self.subject_proposal, requested_by=self.coord
        )
        self.assertEqual(review.status, "COMPLETED")
        ctx = review_display.build_ai_review_card_context(self.coord, proposal=self.subject_proposal)
        sources = ctx["similarity_check"]["sources"]
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0]["key"], "previous_completed")
        self.assertEqual(sources[1]["key"], "current_cycle_approved")
        self.assertIn(
            "Potential similarity with current-cycle approved proposal",
            sources[1]["message"],
        )

    def test_empty_bank_plus_current_cycle_match_not_only_bank_empty(self):
        self._hou_approve(self.approved_proposal)
        review = ai_services.request_proposal_ai_review(
            proposal=self.subject_proposal, requested_by=self.coord
        )
        self.assertIn("Previous completed projects:", review.similarity_summary)
        self.assertIn(
            "No previous completed project records are available for comparison.",
            review.similarity_summary,
        )
        self.assertIn(
            "Potential similarity with current-cycle approved proposal",
            review.similarity_summary,
        )
        self.assertNotEqual(
            review.similarity_summary.strip(),
            "No previous completed project records are available for comparison.",
        )

    def test_no_current_cycle_matches_clear_wording(self):
        ctx = cc_sim.resolve_current_cycle_similarity_check_context(self.subject_proposal, [])
        self.assertEqual(
            ctx["message"],
            "No current-cycle approved proposals are available for comparison.",
        )

    def test_branch_isolation_preserved(self):
        self._hou_approve(self.approved_proposal)
        tpl_nizwa = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.NIZWA,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=self.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        tpl_nizwa.refresh_from_db()
        assign_n = FYPSupervisorAssignment.objects.create(
            template=tpl_nizwa,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.sup1,
            assigned_by=self.pc,
            required_proposal_count=1,
        )
        subject_n = FYPProposal.objects.create(
            assignment=assign_n,
            slot=1,
            title=SIMILAR_CART_TITLE,
            description=SIMILAR_CART_DESC,
            status=FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        )
        records = cc_sim.build_current_cycle_approved_similarity_records(subject_n)
        self.assertEqual(records, [])

    def test_archived_slot_9000_and_above_excluded(self):
        self._hou_approve(self.approved_proposal)
        self.approved_proposal.slot = FYP_ARCHIVED_PROPOSAL_SLOT_BASE
        self.approved_proposal.save(update_fields=["slot", "updated_at"])
        records = cc_sim.build_current_cycle_approved_similarity_records(self.subject_proposal)
        self.assertEqual(records, [])

    def test_detail_page_shows_separate_similarity_sources(self):
        self._hou_approve(self.approved_proposal)
        ai_services.request_proposal_ai_review(
            proposal=self.subject_proposal, requested_by=self.coord
        )
        client = Client()
        client.force_login(self.coord)
        url = reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[self.cycle.pk, self.tpl.pk, self.subject_proposal.pk],
        )
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Previous completed projects")
        self.assertContains(response, "Current-cycle approved proposals")
        self.assertContains(response, "Potential similarity with current-cycle approved proposal")

    def test_existing_previous_title_bank_tests_remain_compatible(self):
        entry = bank_services.normalize_project_title("IoT Attendance Tracker")
        self.assertEqual(entry, "iot attendance tracker")
        matches = bank_services.find_similar_previous_titles(self.subject_proposal)
        self.assertIsInstance(matches, list)
