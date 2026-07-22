"""FYP-HOU-PACKAGE-H1 — cycle-first HoU package surfacing."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.views import _merge_dashboard_my_tasks, _workflow_task_dashboard_item
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.tasks import TASK_HOU, TASK_HOU_PROPOSAL_RETURNED
from apps.workflows.models import Task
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

EECE_UNIT = "Electrical, Electronics & Computer Engineering"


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


@override_settings(**_H1_FLAGS)
class FYPHouPackageCycleFirstH1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
        cls.pc = User.objects.create_user("houh1_pc", "houh1_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("houh1_upc", "houh1_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("houh1_coord", "houh1_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("houh1_sup", "houh1_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("houh1_hou", "houh1_hou@test.edu", "pass")
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.sup, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            _staff(
                u,
                unit=EECE_UNIT,
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=role,
            )
        cls.tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.upc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=cls.coord,
        )
        cls.assignment = FYPSupervisorAssignment.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
            required_proposal_count=1,
        )
        fyp_services.ensure_proposal_slots_for_assignment(cls.assignment)
        cls.proposal = cls.assignment.proposals.get(slot=1)
        cls.proposal.title = "Smart E-Cart for Campus"
        cls.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        cls.proposal.save(update_fields=["title", "status", "updated_at"])

    def setUp(self):
        self.tpl.refresh_from_db()
        self.tpl.status = FYPTemplate.STATUS_OPEN
        self.tpl.hou_package_state = ""
        self.tpl.hou_approved_at = None
        self.tpl.hou_return_remarks = ""
        self.tpl.save(
            update_fields=[
                "status",
                "hou_package_state",
                "hou_approved_at",
                "hou_return_remarks",
                "updated_at",
            ]
        )
        self.proposal.refresh_from_db()
        self.proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        self.proposal.selected_for_hou = False
        self.proposal.slot = 1
        self.proposal.save(
            update_fields=["status", "selected_for_hou", "slot", "updated_at"]
        )
        Task.objects.filter(
            payload__fyp_template_id=self.tpl.pk,
            task_type__in=(TASK_HOU, TASK_HOU_PROPOSAL_RETURNED),
        ).delete()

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

    def _dashboard_url(self):
        return reverse(
            "final_year_projects:specialization_dashboard",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def _toggle_url(self):
        return reverse("final_year_projects:proposal_toggle_hou", args=[self.proposal.pk])

    def _submit_url(self):
        return reverse("final_year_projects:submit_hou_package", args=[self.tpl.pk])

    def _hou_review_url(self):
        return reverse("final_year_projects:hou_review", args=[self.tpl.pk])

    def _prepare_submitted_package_for_hou_review(self):
        self.pc.staff_profile.name = "Demo Coordinator Rowan"
        self.coord.staff_profile.name = "Bernard Guzman Cruz"
        self.sup.staff_profile.name = "Demo Supervisor Mira"
        self.pc.staff_profile.save(update_fields=["name"])
        self.coord.staff_profile.save(update_fields=["name"])
        self.sup.staff_profile.save(update_fields=["name"])
        self.proposal.title = "Smart E-Cart Using Arduino and RFID"
        self.proposal.status = FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION
        self.proposal.save(update_fields=["title", "status", "updated_at"])
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.coord)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord,
        )
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        self.tpl.refresh_from_db()
        self.proposal.refresh_from_db()

    def test_pc_sees_include_on_cycle_first_proposals_page(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Include in HoU package")
        self.assertContains(r, "Head of Unit package")

    def test_lpc_does_not_see_include_remove_submit(self):
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._proposals_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Head of Unit package")
        self.assertNotContains(r, "Include in HoU package")
        self.assertNotContains(r, "Remove from HoU package")
        self.assertNotContains(r, "Submit HoU package")
        self.assertFalse(fyp_perm.user_may_toggle_select_for_hou_phase4(self.coord, self.proposal))
        self.assertFalse(fyp_perm.user_may_submit_hou_package_phase4(self.coord, self.tpl))

    def test_upc_sees_package_actions_when_scoped(self):
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._proposals_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Include in HoU package")
        self.assertTrue(fyp_perm.user_may_toggle_select_for_hou_phase4(self.upc, self.proposal))
        self.assertTrue(fyp_perm.user_may_submit_hou_package_phase4(self.upc, self.tpl))

    def test_non_approved_proposal_cannot_be_included(self):
        self.proposal.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
        self.proposal.save(update_fields=["status"])
        self.assertFalse(fyp_perm.user_may_toggle_select_for_hou_phase4(self.pc, self.proposal))
        with self.assertRaises(ValueError):
            fyp_services.set_proposal_selected_for_hou_phase4(
                proposal=self.proposal, user=self.pc, selected=True
            )
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertNotContains(r, "Include in HoU package")

    def test_rejected_proposal_cannot_be_included(self):
        self.proposal.status = FYPProposal.STATUS_COORDINATOR_REJECTED
        self.proposal.save(update_fields=["status"])
        self.assertFalse(fyp_perm.user_may_toggle_select_for_hou_phase4(self.pc, self.proposal))
        with self.assertRaises(ValueError):
            fyp_services.set_proposal_selected_for_hou_phase4(
                proposal=self.proposal, user=self.pc, selected=True
            )

    def test_archived_proposal_cannot_be_included(self):
        self.proposal.slot = FYP_ARCHIVED_PROPOSAL_SLOT_BASE + self.proposal.pk
        self.proposal.save(update_fields=["slot"])
        with self.assertRaises(ValueError):
            fyp_services.set_proposal_selected_for_hou_phase4(
                proposal=self.proposal, user=self.pc, selected=True
            )

    def test_revision_requested_proposal_cannot_be_included(self):
        self.proposal.status = FYPProposal.STATUS_REVISION_REQUESTED
        self.proposal.save(update_fields=["status"])
        with self.assertRaises(ValueError):
            fyp_services.set_proposal_selected_for_hou_phase4(
                proposal=self.proposal, user=self.pc, selected=True
            )

    def test_proposal_detail_shows_hou_package_status(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._detail_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "HoU package: Not included")
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        r = c.get(self._detail_url())
        self.assertContains(r, "Included in draft package")

    def test_remove_from_draft_works_before_submit(self):
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        c = Client()
        c.force_login(self.pc)
        r = c.post(
            self._toggle_url(),
            {"selected": "0", "next": self._proposals_url()},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, self._proposals_url())
        self.proposal.refresh_from_db()
        self.assertFalse(self.proposal.selected_for_hou)

    def test_submit_hou_package_creates_hou_approval_task(self):
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        c = Client()
        c.force_login(self.pc)
        c.post(self._submit_url(), {"next": self._proposals_url()})
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_HOU,
                status="TODO",
                payload__fyp_template_id=self.tpl.pk,
            ).exists()
        )

    def test_hou_task_dashboard_label_is_meaningful(self):
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        task = Task.objects.get(
            task_type=TASK_HOU,
            assigned_to=self.hou,
            payload__fyp_template_id=self.tpl.pk,
        )
        item = _workflow_task_dashboard_item(task)
        self.assertEqual(item["fyp_display_title"], "Review FYP proposal package")
        self.assertIn("Computer Engineering", item["fyp_context_line"])
        self.assertIn("1 proposal included", item["fyp_hou_count_line"])
        merged = _merge_dashboard_my_tasks(self.hou)
        hou_items = [
            i for i in merged if i.get("type") == "workflow" and i["task"].pk == task.pk
        ]
        self.assertEqual(len(hou_items), 1)
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("dashboard_home"))
        self.assertContains(r, "Review FYP proposal package")
        self.assertContains(r, "Computer Engineering")
        self.assertNotContains(r, f"Final Year Projects #{task.workflow_id}")

    def test_hou_approval_sets_package_state(self):
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        fyp_services.hou_approve_package_phase4(template=self.tpl, user=self.hou)
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_APPROVED)

    def test_hou_return_makes_package_editable_again(self):
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        fyp_services.hou_return_package_phase4(
            template=self.tpl, user=self.hou, remarks="Please revise selections."
        )
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_RETURNED)
        self.assertIn("revise", self.tpl.hou_return_remarks.lower())
        self.assertTrue(fyp_perm.user_may_toggle_select_for_hou_phase4(self.pc, self.proposal))

    def test_lpc_correction_blocked_after_submit(self):
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        with self.assertRaises(ValueError):
            coord_services.correct_coordinator_proposal_decision(
                proposal=self.proposal,
                new_decision=CoordinatorProposalDecision.REJECTED,
                corrected_by=self.coord,
                correction_reason="Needs change after package submit.",
                remarks="Cannot change now.",
            )

    def test_legacy_detail_still_works_with_advanced_workflow(self):
        with override_settings(FYP_ENABLE_ADVANCED_WORKFLOW=True):
            c = Client()
            c.force_login(self.pc)
            r = c.get(reverse("final_year_projects:detail", args=[self.tpl.pk]))
            self.assertEqual(r.status_code, 200)

    def test_cycle_first_ui_has_no_legacy_hou_wording(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertNotContains(r, "panel-approved")
        self.assertNotContains(r, "Queue for HoU")
        self.assertNotContains(r, "template workspace")
        r = c.get(self._dashboard_url())
        self.assertNotContains(r, "panel-approved")
        self.assertNotContains(r, "Queue for HoU")

    def test_locked_cycle_first_template_can_submit_hou_package(self):
        self.tpl.status = FYPTemplate.STATUS_LOCKED
        self.tpl.save(update_fields=["status"])
        self.assertTrue(fyp_perm.user_may_submit_hou_package_phase4(self.pc, self.tpl))
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        self.tpl.refresh_from_db()
        self.assertEqual(self.tpl.hou_package_state, FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU)

    def test_empty_package_submit_blocked_with_clear_message(self):
        self.assertFalse(self.proposal.selected_for_hou)
        with self.assertRaises(ValueError) as ctx:
            fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        self.assertIn("Select at least one proposal", str(ctx.exception))
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Select at least one coordinator-approved proposal")

    def test_hou_review_page_shows_submitted_by(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "fyp-hou-review__summary")
        self.assertContains(r, "Submitted by:")
        self.assertContains(r, "Demo Coordinator Rowan")

    def test_hou_review_page_shows_submitted_at(self):
        from django.utils import timezone

        self._prepare_submitted_package_for_hou_review()
        self.tpl.refresh_from_db()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Submitted at:")
        submitted_label = timezone.localtime(self.tpl.hou_submitted_at).strftime("%d %b %Y")
        self.assertContains(r, submitted_label)

    def test_hou_review_page_shows_selected_proposal_count(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Proposals included:")
        self.assertContains(r, ">1<")

    def test_hou_review_levels_included_in_compact_summary(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Levels included:")
        self.assertContains(r, self.assignment.get_level_display())

    def test_hou_review_package_status_not_stacked_summary_item(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertNotContains(r, "<dt>Package status</dt>")
        self.assertContains(r, "Submitted to HoU")

    def test_hou_review_proposal_collapsed_shows_title_supervisor_level(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Smart E-Cart Using Arduino and RFID")
        self.assertContains(r, "Supervisor: Demo Supervisor Mira")
        self.assertContains(r, f"Level: {self.assignment.get_level_display()}")

    def test_hou_review_proposal_collapsed_no_ai_review_status(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertNotContains(r, "AI review status:")

    def test_hou_review_proposal_collapsed_no_redundant_lpc_decision_line(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertNotContains(r, "LPC decision: Approved")
        self.assertNotContains(r, "<strong>LPC decision:</strong>")

    def test_hou_review_proposal_expanded_shows_lpc_decision_by_at(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "LPC decision by:")
        self.assertContains(r, "Bernard Guzman Cruz")
        self.assertContains(r, "LPC decision at:")

    def test_hou_review_proposal_expanded_shows_ai_suggested_action(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "AI suggested action:")

    def test_hou_review_proposal_expanded_shows_similarity_status(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Similarity status:")
        self.assertContains(r, "Bank empty")

    def test_hou_review_proposal_card_has_view_details_link(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "View proposal details")
        self.assertContains(r, "from_hou=1")

    def test_hou_can_open_proposal_detail_read_only_from_package_review(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        detail_url = (
            reverse(
                "final_year_projects:specialization_proposal_detail",
                args=[self.cycle.pk, self.tpl.pk, self.proposal.pk],
            )
            + "?from_hou=1"
        )
        r = c.get(detail_url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "HoU package review")
        self.assertContains(r, "Back to HoU package review")
        self.assertContains(r, "Smart E-Cart Using Arduino and RFID")
        self.assertContains(r, "AI Proposal Review")
        self.assertContains(r, "Suggested coordinator action")
        self.assertContains(r, "Recorded Level Project Coordinator decision")
        self.assertNotContains(r, "Your decision")
        self.assertNotContains(r, "Your Level Project Coordinator decision")
        self.assertNotContains(r, "Request updated AI-assisted review")
        self.assertNotContains(r, "Request AI-assisted review")
        self.assertNotContains(r, "Record decision")
        self.assertNotContains(r, "Correct Level Project Coordinator decision")

    def test_hou_may_view_ai_review_for_submitted_package_proposal(self):
        self._prepare_submitted_package_for_hou_review()
        self.assertTrue(
            fyp_perm.user_may_view_ai_proposal_review(self.hou, self.proposal)
        )

    def test_hou_review_package_actions_still_exist(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertContains(r, "Approve package")
        self.assertNotContains(r, "Approve proposal")
        self.assertContains(r, "Return proposal")
        self.assertContains(r, "Return full package for correction")
        self.assertContains(r, "Remarks required")
        self.assertContains(r, "pending ·")

    def test_hou_review_does_not_emphasize_slot_in_main_context(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertNotContains(r, "· slot 1")
        self.assertNotContains(r, ">slot 1<")

    def test_hou_review_has_no_legacy_wording(self):
        self._prepare_submitted_package_for_hou_review()
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._hou_review_url())
        self.assertNotContains(r, "panel-approved")
        self.assertNotContains(r, "Queue for HoU")
        self.assertNotContains(r, "template workspace")
