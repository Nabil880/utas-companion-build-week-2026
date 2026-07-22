"""FYP Phase C5C — AI-assisted review and coordinator decision UI."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.tasks import TASK_COORDINATOR_DECISION
from apps.workflows.models import Task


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
        "title": f"C5C Title {n}",
        "description": f"C5C Abstract {n}",
        "objectives": f"C5C Obj {n}",
        "expected_outcomes": f"C5C Out {n}",
        "nature_of_project": f"C5C Nat {n}",
        "software_used": f"C5C Sw {n}",
        "idea_source": f"C5C Idea {n}",
    }


_C5C_FLAGS = dict(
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


@override_settings(**_C5C_FLAGS)
class FYPAIProposalReviewUIC5CTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.pc = User.objects.create_user("c5c_pc", "c5c_pc@test.edu", "pass")
        cls.coord_b = User.objects.create_user("c5c_coord_b", "c5c_coord_b@test.edu", "pass")
        cls.coord_a = User.objects.create_user("c5c_coord_a", "c5c_coord_a@test.edu", "pass")
        cls.sup = User.objects.create_user("c5c_sup", "c5c_sup@test.edu", "pass")
        cls.upc = User.objects.create_user("c5c_upc", "c5c_upc@test.edu", "pass")
        cls.pc_sohar = User.objects.create_user("c5c_pc_s", "c5c_pc_s@test.edu", "pass")
        for u in (cls.pc, cls.coord_b, cls.coord_a, cls.sup, cls.upc, cls.pc_sohar):
            _staff(
                u,
                unit="C5C FYP Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=cls.role_lec,
            )
        cls.pc.staff_profile.role = cls.role_pc
        cls.pc.staff_profile.save()
        cls.pc_sohar.staff_profile.role = cls.role_pc
        cls.pc_sohar.staff_profile.branch = UtasBranch.SOHAR
        cls.pc_sohar.staff_profile.save()
        cls.upc.staff_profile.role = cls.role_upc
        cls.upc.staff_profile.save()

        cls.tpl = FYPTemplate.objects.create(
            unit="C5C FYP Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2063-64",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=25),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_B, user=cls.coord_b
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl, level=ProjectCoordinatorLevel.BTECH_A, user=cls.coord_a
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

    def _proposals_url(self):
        return reverse(
            "final_year_projects:specialization_proposals",
            args=[self.cycle.pk, self.tpl.pk],
        )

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

    def test_proposals_page_shows_not_requested(self):
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._proposals_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "AI-assisted review: Not requested")

    def test_draft_proposal_card_hides_ai_coordinator_lines(self):
        from apps.final_year_projects import proposal_review_display as review_display
        from apps.final_year_projects.models import FYPProposal

        fyp_services.update_supervisor_required_proposal_count(
            assignment=self.assignment, new_count=2, actor=self.pc
        )
        draft = FYPProposal.objects.get(assignment=self.assignment, slot=2)
        self.assertEqual(draft.status, FYPProposal.STATUS_DRAFT)
        fields = review_display.build_proposal_card_review_fields(
            self.coord_b,
            proposal=draft,
            read_only=False,
            template=self.tpl,
        )
        self.assertFalse(fields["show_review_columns"])
        self.assertEqual(fields["ai_review_label"], "")
        self.assertEqual(fields["coordinator_label"], "")

    def test_proposals_page_shows_review_guidance_ready_after_request(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        r = c.get(self._proposals_url())
        self.assertContains(r, "Review guidance ready")
        self.assertContains(r, "Awaiting coordinator decision")

    def test_coordinator_approved_label_not_panel(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord_b,
        )
        r = c.get(self._proposals_url())
        self.assertContains(r, "Coordinator approved")
        self.assertNotContains(r, "Panel approved")

    def test_flags_off_hides_ai_controls(self):
        c = Client()
        c.force_login(self.coord_b)
        with override_settings(
            FYP_ENABLE_AI_PROPOSAL_REVIEW=False,
            FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=False,
        ):
            r = c.get(self._proposals_url())
        self.assertContains(r, "Review workflow is not enabled for this cycle.")
        self.assertNotContains(r, "AI review: Not enabled")
        self.assertNotContains(r, "Request AI-assisted review")

    def test_draft_template_allows_request_ai_immediately(self):
        self.tpl.status = FYPTemplate.STATUS_DRAFT
        self.tpl.save(update_fields=["status"])
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertNotContains(r, "Open template")
        self.assertNotContains(r, "Open the FYP template")
        self.assertContains(r, "Request AI-assisted review")
        post = c.post(self._request_ai_url())
        self.assertEqual(post.status_code, 302)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION)
        follow = c.get(self._detail_url())
        self.assertContains(follow, "Your Level Project Coordinator decision")

    def test_level_pc_can_post_request_ai(self):
        c = Client()
        c.force_login(self.coord_b)
        r = c.post(self._request_ai_url())
        self.assertEqual(r.status_code, 302)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION)
        follow = c.get(self._detail_url())
        self.assertContains(follow, "AI Proposal Review: Ready")

    def test_supervisor_cannot_post_request_ai(self):
        c = Client()
        c.force_login(self.sup)
        before = self.proposal.ai_reviews.count()
        r = c.post(self._request_ai_url())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.proposal.ai_reviews.count(), before)

    def test_cross_branch_denied_request_ai(self):
        c = Client()
        c.force_login(self.pc_sohar)
        r = c.post(self._request_ai_url())
        self.assertEqual(r.status_code, 403)

    def test_get_request_ai_does_not_mutate(self):
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._request_ai_url())
        self.assertEqual(r.status_code, 405)
        self.assertFalse(self.proposal.ai_reviews.exists())

    def test_detail_shows_ai_review_summary(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "AI-assisted review")
        self.assertContains(r, "This guidance supports your review")
        self.assertContains(r, "Similarity check")
        self.assertNotContains(r, "output_json")

    def test_detail_hides_panel_send_when_ai_coordinator_path_active(self):
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertNotContains(r, "Send to panel")

    def test_supervisor_sees_completed_review_guidance(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        c.force_login(self.sup)
        r = c.get(self._detail_url())
        self.assertContains(r, "AI Proposal Review: Ready")

    def test_unauthorized_user_cannot_view_ai_section(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        c.force_login(self.pc_sohar)
        r = c.get(self._detail_url())
        self.assertEqual(r.status_code, 403)

    def test_stale_warning_on_detail(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        self.proposal.title = "Edited after AI review"
        self.proposal.save()
        from apps.final_year_projects import ai_review_services

        ai_review_services.mark_ai_review_stale_if_content_changed(
            proposal=self.proposal, actor=self.coord_b
        )
        r = c.get(self._detail_url())
        self.assertContains(r, "Proposal content changed after this review")

    def test_level_pc_sees_coordinator_decision_form(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "Your Level Project Coordinator decision")

    def test_pc_cannot_see_coordinator_decision_form(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        c.force_login(self.pc)
        r = c.get(self._detail_url())
        self.assertNotContains(r, "Your Level Project Coordinator decision")

    def test_coordinator_approve_via_form(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        r = c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": CoordinatorProposalDecision.APPROVED,
                "remarks": "",
                "approved_title": "",
            },
        )
        self.assertEqual(r.status_code, 302)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)
        follow = c.get(self._detail_url())
        self.assertContains(follow, "Coordinator approved")

    def test_modifications_requires_remarks(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        r = c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": CoordinatorProposalDecision.RETURNED_FOR_REVISION,
                "remarks": "",
                "approved_title": "New Title",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Decision remarks are required")

    def test_modifications_via_form_returns_to_supervisor(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": CoordinatorProposalDecision.RETURNED_FOR_REVISION,
                "remarks": "Clarify scope.",
                "approved_title": "Revised title",
            },
        )
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_REVISION_REQUESTED)
        self.assertNotEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)

    def test_dropdown_hides_return_for_revision_label(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "Approve with modifications")
        self.assertNotContains(r, "Return for revision")

    def test_lpc_decision_requires_explicit_selection(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertContains(r, "Select decision")
        self.assertNotContains(r, '<option value="APPROVED" selected>')
        post = c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": "",
                "remarks": "",
                "approved_title": "",
            },
        )
        self.assertEqual(post.status_code, 200)
        self.assertContains(post, "This field is required.")

    def test_reject_reopens_slot_and_keeps_rejected_record(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        original_slot = self.proposal.slot
        rejected_pk = self.proposal.pk
        c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": CoordinatorProposalDecision.REJECTED,
                "remarks": "Not suitable.",
                "approved_title": "",
            },
        )
        rejected = FYPProposal.objects.get(pk=rejected_pk)
        self.assertEqual(rejected.status, FYPProposal.STATUS_COORDINATOR_REJECTED)
        self.assertGreaterEqual(rejected.slot, 9000)
        replacement = FYPProposal.objects.get(assignment=self.assignment, slot=original_slot)
        self.assertEqual(replacement.status, FYPProposal.STATUS_DRAFT)
        self.assertNotEqual(replacement.pk, rejected_pk)

    def test_return_for_revision_creates_supervisor_task(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": CoordinatorProposalDecision.RETURNED_FOR_REVISION,
                "remarks": "Clarify scope.",
                "approved_title": "",
            },
        )
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_REVISION_REQUESTED)
        self.assertTrue(
            Task.objects.filter(
                task_type="FYP_SUPERVISOR_PROPOSAL_REVISION",
                assigned_to=self.sup,
                status="TODO",
                payload__fyp_proposal_id=self.proposal.pk,
            ).exists()
        )

    def test_coordinator_decision_task_created_for_level_pc(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_COORDINATOR_DECISION,
                assigned_to=self.coord_b,
                status="TODO",
                payload__fyp_proposal_id=self.proposal.pk,
            ).exists()
        )

    def test_coordinator_task_links_to_proposal_detail(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        task = Task.objects.get(
            task_type=TASK_COORDINATOR_DECISION,
            assigned_to=self.coord_b,
            payload__fyp_proposal_id=self.proposal.pk,
        )
        r = c.get(reverse("task_detail", args=[task.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertIn(str(self.proposal.pk), r.url)

    def test_hou_selectable_after_coordinator_approve(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord_b,
        )
        self.assertTrue(fyp_perm.user_may_toggle_select_for_hou_phase4(self.pc, self.proposal))

    def test_rejected_not_hou_selectable(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.REJECTED,
            decided_by=self.coord_b,
            remarks="No.",
        )
        self.assertFalse(fyp_perm.user_may_toggle_select_for_hou_phase4(self.pc, self.proposal))

    @override_settings(FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=True)
    def test_strict_mode_blocks_decision_without_ai(self):
        c = Client()
        c.force_login(self.coord_b)
        r = c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": CoordinatorProposalDecision.APPROVED,
                "remarks": "",
                "approved_title": "",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(
            r,
            "AI-assisted guidance must be prepared before the Level Project Coordinator decision.",
        )

    @override_settings(FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION=False)
    def test_ai_lpc_path_blocks_decision_without_completed_ai(self):
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertNotContains(r, 'name="decision"')
        self.assertContains(
            r,
            "AI-assisted guidance must be prepared before the Level Project Coordinator decision.",
        )
        r = c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision",
                "decision": CoordinatorProposalDecision.APPROVED,
                "remarks": "",
                "approved_title": "",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.proposal.refresh_from_db()
        self.assertNotEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)

    def test_pending_ai_review_hides_lpc_decision_form(self):
        from apps.final_year_projects.models import FYPProposalAIReview, FYPProposalAIReviewStatus

        FYPProposalAIReview.objects.create(
            proposal=self.proposal,
            status=FYPProposalAIReviewStatus.PENDING,
            requested_by=self.coord_b,
        )
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertNotContains(r, 'name="decision"')
        self.assertContains(r, "AI-assisted review is being prepared.")

    def test_failed_ai_review_hides_lpc_form_and_allows_retry(self):
        from apps.final_year_projects.models import FYPProposalAIReview, FYPProposalAIReviewStatus

        FYPProposalAIReview.objects.create(
            proposal=self.proposal,
            status=FYPProposalAIReviewStatus.FAILED,
            requested_by=self.coord_b,
            user_message="Could not complete.",
        )
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertNotContains(r, 'name="decision"')
        self.assertContains(r, "Request AI-assisted review")

    def test_completed_ai_review_hides_rerun_before_lpc_decision(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        r = c.get(self._detail_url())
        self.assertNotContains(r, "Request updated AI-assisted review")
        self.assertNotContains(r, "Request AI-assisted review again")
        self.assertContains(r, 'name="decision"')

    def test_rerun_hidden_after_lpc_decision_recorded(self):
        c = Client()
        c.force_login(self.coord_b)
        c.post(self._request_ai_url())
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord_b,
        )
        r = c.get(self._detail_url())
        self.assertNotContains(r, "Request updated AI-assisted review")
        self.assertNotContains(r, "Request AI-assisted review")


@override_settings(
    FYP_ENABLE_SUPERVISOR_PROPOSALS=True,
    FYP_ENABLE_PANEL_REVIEW=True,
    FYP_ENABLE_AI_PROPOSAL_REVIEW=False,
    FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW=False,
    FYP_ENABLE_HOU_APPROVAL=True,
    FYP_ENABLE_STUDENT_ASSIGNMENT=True,
)
class FYPC5CPanelLegacyCompatibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.pc = User.objects.create_user("c5c_legacy_pc", "c5c_legacy_pc@test.edu", "pass")
        _staff(
            cls.pc,
            unit="Legacy Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit="Legacy Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2064-65",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=20),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
        assignment = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.pc,
            assigned_by=cls.pc,
        )
        cls.proposal = FYPProposal.objects.create(
            assignment=assignment,
            slot=1,
            title="Panel path title",
            status=FYPProposal.STATUS_PANEL_APPROVED,
        )

    def test_panel_approved_still_shows_on_proposals_page(self):
        c = Client()
        c.force_login(self.pc)
        url = reverse(
            "final_year_projects:specialization_proposals",
            args=[self.cycle.pk, self.tpl.pk],
        )
        r = c.get(url)
        self.assertContains(r, "Panel approved")
