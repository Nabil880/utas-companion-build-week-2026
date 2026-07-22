"""FYP-STUDENT-WORKSPACE-H1 — post-HoU student assignment and workspace entry points."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import metrics as fyp_metrics
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPHoUProposalDecision,
    FYPProjectWorkspace,
    FYPProposal,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import hou_package_services as hou_pkg
from tests.fyp_ai_review_test_helpers import ensure_completed_ai_review_for_proposal

EECE_UNIT = "Electrical, Electronics & Computer Engineering"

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


def _staff(user, *, unit, spec, branch, role, name=None):
    StaffProfile.objects.create(
        user=user,
        name=name or user.username.replace("_", " ").title(),
        email=user.email,
        unit=unit,
        specialization=spec,
        branch=branch,
        role=role,
    )


@override_settings(**_H1_FLAGS)
class FYPStudentWorkspaceH1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_upc, _ = Role.objects.get_or_create(
            key="UNIT_PROJECT_COORDINATOR", defaults={"name": "Unit Project Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.pc = User.objects.create_user("sw_pc", "sw_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("sw_upc", "sw_upc@test.edu", "pass")
        cls.hou = User.objects.create_user("sw_hou", "sw_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("sw_hod", "sw_hod@test.edu", "pass")
        cls.coord = User.objects.create_user("sw_coord", "sw_coord@test.edu", "pass")
        cls.other_coord = User.objects.create_user("sw_coord2", "sw_coord2@test.edu", "pass")
        cls.sup = User.objects.create_user("sw_sup", "sw_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("sw_osup", "sw_osup@test.edu", "pass")
        for u, role, name in (
            (cls.pc, cls.role_pc, "Program Coord"),
            (cls.upc, cls.role_upc, "Unit Project Coord"),
            (cls.hou, cls.role_hou, "Head of Unit"),
            (cls.hod, cls.role_hod, "Head of Dept"),
            (cls.coord, cls.role_lec, "Level Coord"),
            (cls.other_coord, cls.role_lec, "Other Level Coord"),
            (cls.sup, cls.role_lec, "Proposal Supervisor"),
            (cls.other_sup, cls.role_lec, "Other Supervisor"),
        ):
            _staff(
                u,
                unit=EECE_UNIT,
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=role,
                name=name,
            )
        cls.tpl = FYPTemplate.objects.create(
            unit=EECE_UNIT,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2025-26",
            semester="S2",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.cycle = cls.tpl.unit_cycle
        cls.cycle.display_name = "FYP Spring 2026"
        cls.cycle.save(update_fields=["display_name", "updated_at"])
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.ADVANCED_DIPLOMA,
            user=cls.coord,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=cls.other_coord,
        )
        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.ADVANCED_DIPLOMA,
            supervisor=cls.sup,
            assigned_by=cls.pc,
        )
        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.other_sup,
            assigned_by=cls.pc,
        )
        cls.assignment = FYPSupervisorAssignment.objects.get(template=cls.tpl, supervisor=cls.sup)
        fyp_services.update_supervisor_required_proposal_count(
            assignment=cls.assignment, new_count=1, actor=cls.pc
        )
        fyp_services.submit_supervisor_proposals_joint(
            assignment=cls.assignment,
            user=cls.sup,
            slots=[
                {
                    "title": "Smart E-Cart",
                    "description": "Smart cart project.",
                    "objectives": "Build prototype.",
                    "expected_outcomes": "Working demo.",
                    "nature_of_project": "Design",
                    "software_used": "Arduino",
                    "idea_source": "Students",
                }
            ],
            submit_final=True,
            bypass_deadline=False,
        )
        cls.proposal = FYPProposal.objects.get(assignment=cls.assignment, slot=1)
        ensure_completed_ai_review_for_proposal(cls.proposal, requested_by=cls.pc)
        coord_services.record_coordinator_proposal_decision(
            proposal=cls.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=cls.coord,
        )
        cls.proposal.refresh_from_db()
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=cls.proposal, user=cls.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=cls.tpl, user=cls.pc)
        hou_pkg.hou_approve_proposal_phase4(
            template=cls.tpl, proposal=cls.proposal, actor=cls.hou
        )
        cls.proposal.refresh_from_db()
        cls.tpl.refresh_from_db()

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

    def _students_url(self):
        return reverse("final_year_projects:student_assignments", args=[self.proposal.pk])

    def test_hou_approved_status_on_proposals_page(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._proposals_url())
        self.assertContains(r, "Smart E-Cart")
        content = r.content.decode()
        card_idx = content.find("Smart E-Cart")
        snippet = content[card_idx : card_idx + 900]
        self.assertIn("Approved by HoU", snippet)
        self.assertNotIn("Coordinator approved", snippet)

    def test_hou_approved_status_on_detail(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._detail_url())
        self.assertContains(r, "Approved by HoU")
        self.assertContains(r, "HoU package: Approved by HoU")
        self.assertContains(r, "Awaiting student assignment")
        self.assertContains(r, "Students assigned: 0")
        self.assertContains(r, "Workspace: Not created")

    def test_prior_route_hidden_after_final_hou_approval(self):
        """Stale LPC route fields must not appear once the proposal is HoU-approved again."""
        from django.utils import timezone

        self.proposal.hou_return_route = FYPProposal.HOU_RETURN_ROUTE_LPC
        self.proposal.hou_return_routed_at = timezone.now()
        self.proposal.save(update_fields=["hou_return_route", "hou_return_routed_at", "updated_at"])
        self.assertTrue(hou_pkg.proposal_hou_approved(self.proposal))
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._detail_url())
        approval_idx = r.content.decode().find("Approval &amp; workspace")
        self.assertGreaterEqual(approval_idx, 0)
        card = r.content.decode()[approval_idx : approval_idx + 1800]
        self.assertIn("HoU package: Approved by HoU", card)
        self.assertIn("Awaiting student assignment", card)
        self.assertNotIn("Routed to Level Project Coordinator", card)
        self.assertContains(r, "Assign students")

    def test_returned_routed_status_still_shown_before_final_approval(self):
        from django.utils import timezone

        from apps.final_year_projects import hou_return_routing_services as hou_route

        FYPHoUProposalDecision.objects.filter(proposal=self.proposal).delete()
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU
        self.tpl.hou_approved_at = None
        self.tpl.save(update_fields=["hou_package_state", "hou_approved_at", "updated_at"])
        self.proposal.selected_for_hou = True
        self.proposal.hou_return_route = ""
        self.proposal.hou_return_routed_at = None
        self.proposal.save(
            update_fields=[
                "selected_for_hou",
                "hou_return_route",
                "hou_return_routed_at",
                "updated_at",
            ]
        )
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal,
            actor=self.hou,
            remarks="Revise methodology.",
        )
        self.proposal.refresh_from_db()
        hou_route.route_hou_return_to_lpc_phase4(
            proposal=self.proposal, actor=self.pc
        )
        self.proposal.refresh_from_db()
        self.assertTrue(hou_pkg.proposal_hou_returned(self.proposal))
        self.assertIsNotNone(self.proposal.hou_return_routed_at)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._detail_url())
        self.assertContains(r, "Routed to Level Project Coordinator")
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.proposal))
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.coord, self.proposal))

    def test_supervisor_sees_assign_students(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._detail_url())
        self.assertContains(r, "Assign students")
        self.assertContains(r, self._students_url())
        r2 = c.get(self._proposals_url())
        self.assertContains(r2, "Assign students")

    def test_lpc_sees_assign_students(self):
        self.assertTrue(fyp_perm.user_may_manage_students_on_proposal_phase4(self.coord, self.proposal))
        c = Client()
        c.force_login(self.coord)
        r = c.get(self._detail_url())
        self.assertContains(r, "Assign students")

    def test_pc_upc_hou_hod_do_not_see_assign_students(self):
        for user in (self.pc, self.upc, self.hou, self.hod):
            self.assertFalse(
                fyp_perm.user_may_manage_students_on_proposal_phase4(user, self.proposal),
                msg=user.username,
            )
            c = Client()
            c.force_login(user)
            r = c.get(self._detail_url())
            self.assertNotContains(r, f'href="{self._students_url()}"')
            if user in (self.pc, self.upc):
                self.assertContains(r, "Awaiting student assignment")

    def test_unrelated_supervisor_and_lpc_cannot_assign(self):
        self.assertFalse(
            fyp_perm.user_may_manage_students_on_proposal_phase4(self.other_sup, self.proposal)
        )
        self.assertFalse(
            fyp_perm.user_may_manage_students_on_proposal_phase4(self.other_coord, self.proposal)
        )

    def test_assign_blocked_without_hou_approval(self):
        assignment = FYPSupervisorAssignment.objects.get(template=self.tpl, supervisor=self.other_sup)
        fyp_services.update_supervisor_required_proposal_count(
            assignment=assignment, new_count=1, actor=self.pc
        )
        fyp_services.submit_supervisor_proposals_joint(
            assignment=assignment,
            user=self.other_sup,
            slots=[
                {
                    "title": "Other Prop",
                    "description": "d",
                    "objectives": "o",
                    "expected_outcomes": "e",
                    "nature_of_project": "n",
                    "software_used": "s",
                    "idea_source": "i",
                }
            ],
            submit_final=True,
            bypass_deadline=False,
        )
        other = FYPProposal.objects.get(assignment=assignment, slot=1)
        ensure_completed_ai_review_for_proposal(other, requested_by=self.pc)
        coord_services.record_coordinator_proposal_decision(
            proposal=other,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.other_coord,
        )
        other.refresh_from_db()
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.other_sup, other))
        with self.assertRaises(ValueError):
            fyp_services.add_student_to_proposal_phase4(
                proposal=other, user=self.other_sup, student_id="X1", student_name="X"
            )

    def test_assign_blocked_when_hou_returned(self):
        returned = self.proposal
        # Create a second selected proposal path: return this one via new round would be complex;
        # use explicit returned decision by resetting package state in unit test helper style.
        FYPHoUProposalDecision.objects.filter(proposal=returned).delete()
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU
        self.tpl.hou_approved_at = None
        self.tpl.save(update_fields=["hou_package_state", "hou_approved_at", "updated_at"])
        returned.selected_for_hou = True
        returned.save(update_fields=["selected_for_hou", "updated_at"])
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=returned,
            actor=self.hou,
            remarks="Fix scope.",
        )
        returned.refresh_from_db()
        self.assertTrue(hou_pkg.proposal_hou_returned(returned))
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, returned))

    def test_adding_student_does_not_auto_create_workspace(self):
        before = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"]["active_workspaces"]
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal,
            user=self.sup,
            student_id="S9001",
            student_name="Student One",
        )
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.students.count(), 1)
        self.assertFalse(FYPProjectWorkspace.objects.filter(proposal=self.proposal).exists())
        after_add = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"]["active_workspaces"]
        self.assertEqual(after_add, before)
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._detail_url())
        self.assertContains(r, "Students assigned: 1")
        self.assertContains(r, "Finalize student group and open workspace")
        self.assertContains(r, "Manage students")
        self.assertNotContains(r, "Open workspace")

    def test_finalize_creates_workspace_and_open_link(self):
        before = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"]["active_workspaces"]
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal,
            user=self.sup,
            student_id="S9001",
            student_name="Student One",
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal, actor=self.sup
        )
        self.proposal.refresh_from_db()
        self.assertTrue(FYPProjectWorkspace.objects.filter(proposal=self.proposal).exists())
        after = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"]["active_workspaces"]
        self.assertGreater(after, before)
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._detail_url())
        self.assertContains(r, "Students assigned: 1")
        self.assertContains(r, "Workspace: Active")
        self.assertContains(r, "Open workspace")
        ws = self.proposal.project_workspace
        self.assertContains(
            r, reverse("final_year_projects:project_workspace_detail", args=[ws.pk])
        )
        c.force_login(self.coord)
        r2 = c.get(self._detail_url())
        self.assertContains(r2, "Open workspace")

    def test_student_page_cycle_first_navigation(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._students_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Back to proposals")
        self.assertContains(r, self._proposals_url())
        self.assertContains(r, "Back to proposal detail")
        self.assertNotContains(r, "Back to template")

    def test_archived_proposal_no_assign_action(self):
        from apps.final_year_projects.models import FYP_ARCHIVED_PROPOSAL_SLOT_BASE

        self.proposal.slot = FYP_ARCHIVED_PROPOSAL_SLOT_BASE + 1
        self.proposal.save(update_fields=["slot", "updated_at"])
        self.assertFalse(fyp_perm.user_may_manage_students_on_proposal_phase4(self.sup, self.proposal))
