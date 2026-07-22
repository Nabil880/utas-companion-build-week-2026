"""FYP-LPC-DECISION-CORRECTION-H1 — audited LPC decision correction."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPProjectWorkspace,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPProposalStudent,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.tasks import TASK_SUPERVISOR_REVISION
from apps.workflows.models import AuditLog, Task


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
        "title": f"H1 Title {n}",
        "description": f"H1 Abstract {n}",
        "objectives": f"H1 Obj {n}",
        "expected_outcomes": f"H1 Out {n}",
        "nature_of_project": f"H1 Nat {n}",
        "software_used": f"H1 Sw {n}",
        "idea_source": f"H1 Idea {n}",
    }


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


@override_settings(**_H1_FLAGS)
class FYPLPCDecisionCorrectionH1Tests(TestCase):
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
        cls.pc = User.objects.create_user("h1_pc", "h1_pc@test.edu", "pass")
        cls.coord_b = User.objects.create_user("h1_coord_b", "h1_coord_b@test.edu", "pass")
        cls.coord_a = User.objects.create_user("h1_coord_a", "h1_coord_a@test.edu", "pass")
        cls.sup = User.objects.create_user("h1_sup", "h1_sup@test.edu", "pass")
        cls.upc = User.objects.create_user("h1_upc", "h1_upc@test.edu", "pass")
        for u in (cls.pc, cls.coord_b, cls.coord_a, cls.sup, cls.upc):
            _staff(
                u,
                unit="H1 FYP Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=cls.role_lec,
            )
        cls.pc.staff_profile.role = cls.role_pc
        cls.pc.staff_profile.save()
        cls.upc.staff_profile.role = cls.role_upc
        cls.upc.staff_profile.save()

        cls.tpl = FYPTemplate.objects.create(
            unit="H1 FYP Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2064-65",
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

    def _detail_url(self, proposal=None):
        proposal = proposal or self.proposal
        return reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[self.cycle.pk, self.tpl.pk, proposal.pk],
        )

    def _request_ai_url(self, proposal=None):
        proposal = proposal or self.proposal
        return reverse(
            "final_year_projects:request_ai_proposal_review",
            args=[proposal.pk],
        )

    def _approve_proposal(self, *, actor=None, proposal=None):
        proposal = proposal or self.proposal
        actor = actor or self.coord_b
        c = Client()
        c.force_login(actor)
        c.post(self._request_ai_url(proposal))
        coord_services.record_coordinator_proposal_decision(
            proposal=proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=actor,
        )
        proposal.refresh_from_db()

    def _correction_post(self, client, **fields):
        data = {
            "form_kind": "coordinator_decision_correction",
            "new_decision": fields.get("new_decision", ""),
            "correction_reason": fields.get("correction_reason", ""),
            "remarks": fields.get("remarks", ""),
            "approved_title": fields.get("approved_title", ""),
        }
        return client.post(self._detail_url(), data)

    def test_approved_proposal_shows_correct_decision_to_assigned_lpc(self):
        self._approve_proposal()
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertContains(r, "Correct Level Project Coordinator decision")
        self.assertContains(r, "Correct decision")

    def test_supervisor_does_not_see_correction_card(self):
        self._approve_proposal()
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._detail_url())
        self.assertNotContains(r, "Correct Level Project Coordinator decision")

    def test_other_level_lpc_does_not_see_correction_card(self):
        self._approve_proposal()
        c = Client()
        c.force_login(self.coord_a)
        r = c.get(self._detail_url())
        self.assertEqual(r.status_code, 403)

    def test_pc_upc_can_correct_as_audited_escalation(self):
        self._approve_proposal()
        for user in (self.pc, self.upc):
            with self.subTest(user=user.username):
                c = Client()
                c.force_login(user)
                r = c.get(self._detail_url())
                self.assertContains(r, "Correct decision")
                post = self._correction_post(
                    c,
                    new_decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
                    correction_reason="Entered wrong decision in error",
                    remarks="Please revise objectives",
                )
                self.assertEqual(post.status_code, 302)
                self.proposal.refresh_from_db()
                self.assertEqual(self.proposal.status, FYPProposal.STATUS_REVISION_REQUESTED)
                coord_services.correct_coordinator_proposal_decision(
                    proposal=self.proposal,
                    new_decision=CoordinatorProposalDecision.APPROVED,
                    corrected_by=user,
                    correction_reason="Restore after escalation test",
                )
                self.proposal.refresh_from_db()
                self.assertEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)

    def test_correction_requires_reason(self):
        self._approve_proposal()
        c = Client()
        c.force_login(self.coord_b)
        post = self._correction_post(
            c,
            new_decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            correction_reason="",
            remarks="Please revise",
        )
        self.assertEqual(post.status_code, 200)
        self.assertContains(post, "This field is required.")

    def test_approved_to_modifications_keeps_slot_and_creates_revision_task(self):
        self._approve_proposal()
        original_pk = self.proposal.pk
        original_slot = self.proposal.slot
        c = Client()
        c.force_login(self.coord_b)
        post = self._correction_post(
            c,
            new_decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            correction_reason="Approved in error",
            remarks="Revise scope",
        )
        self.assertEqual(post.status_code, 302)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.pk, original_pk)
        self.assertEqual(self.proposal.slot, original_slot)
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_REVISION_REQUESTED)
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR_REVISION,
                status__in=("TODO", "DOING"),
                payload__fyp_proposal_id=self.proposal.pk,
            ).exists()
        )

    def test_approved_to_reject_archives_and_reopens_slot(self):
        self._approve_proposal()
        original_pk = self.proposal.pk
        original_slot = self.proposal.slot
        c = Client()
        c.force_login(self.coord_b)
        post = self._correction_post(
            c,
            new_decision=CoordinatorProposalDecision.REJECTED,
            correction_reason="Should have been rejected",
            remarks="Out of scope",
        )
        self.assertEqual(post.status_code, 302)
        rejected = FYPProposal.objects.get(pk=original_pk)
        self.assertEqual(rejected.status, FYPProposal.STATUS_COORDINATOR_REJECTED)
        self.assertGreaterEqual(rejected.slot, 9000)
        replacement = FYPProposal.objects.get(assignment=self.assignment, slot=original_slot)
        self.assertEqual(replacement.status, FYPProposal.STATUS_DRAFT)
        self.assertNotEqual(replacement.pk, original_pk)
        c.force_login(self.coord_b)
        archived_view = c.get(self._detail_url(rejected))
        self.assertEqual(archived_view.status_code, 200)

    def test_modifications_to_approve_completes_revision_task(self):
        self._approve_proposal()
        c = Client()
        c.force_login(self.coord_b)
        c.post(
            self._detail_url(),
            {
                "form_kind": "coordinator_decision_correction",
                "new_decision": CoordinatorProposalDecision.RETURNED_FOR_REVISION,
                "correction_reason": "Needs revision",
                "remarks": "Revise",
            },
        )
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_REVISION_REQUESTED)
        post = self._correction_post(
            c,
            new_decision=CoordinatorProposalDecision.APPROVED,
            correction_reason="Revision satisfied",
        )
        self.assertEqual(post.status_code, 302)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_COORDINATOR_APPROVED)
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR_REVISION,
                status__in=("TODO", "DOING"),
                payload__fyp_proposal_id=self.proposal.pk,
            ).exists()
        )

    def test_selected_for_hou_cleared_when_leaving_approved(self):
        self._approve_proposal()
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        self.proposal.refresh_from_db()
        self.assertTrue(self.proposal.selected_for_hou)
        c = Client()
        c.force_login(self.coord_b)
        self._correction_post(
            c,
            new_decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            correction_reason="Approved in error",
            remarks="Revise",
        )
        self.proposal.refresh_from_db()
        self.assertFalse(self.proposal.selected_for_hou)

    def test_blocked_when_hou_package_submitted(self):
        self._approve_proposal()
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU
        self.tpl.save(update_fields=["hou_package_state"])
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertContains(r, "HoU package stage")
        self.assertNotContains(r, "Correct decision")

    def test_blocked_when_hou_package_returned(self):
        self._approve_proposal()
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_RETURNED
        self.tpl.save(update_fields=["hou_package_state"])
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertContains(r, "HoU package stage")

    def test_blocked_when_hou_package_approved(self):
        self._approve_proposal()
        self.tpl.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
        self.tpl.save(update_fields=["hou_package_state"])
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertContains(r, "HoU package stage")

    def test_blocked_when_students_assigned(self):
        self._approve_proposal()
        FYPProposalStudent.objects.create(
            proposal=self.proposal,
            student_name="Student One",
            student_id="S0001",
        )
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertContains(r, "students have been assigned")
        self.assertNotContains(r, "Correct decision")

    def test_blocked_when_workspace_exists(self):
        self._approve_proposal()
        FYPProjectWorkspace.objects.create(
            proposal=self.proposal,
            template=self.tpl,
            unit_cycle=self.cycle,
            title=self.proposal.title,
            level=ProjectCoordinatorLevel.BTECH_B,
            specialization=self.tpl.specialization,
            unit=self.tpl.unit,
            branch=self.tpl.branch,
            supervisor=self.sup,
            supervisor_name="H1 Sup",
        )
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertContains(r, "project workspace has been created")
        self.assertNotContains(r, "Correct decision")

    def test_request_updated_ai_hidden_after_lpc_decision(self):
        self._approve_proposal()
        c = Client()
        c.force_login(self.coord_b)
        r = c.get(self._detail_url())
        self.assertNotContains(r, "Request updated AI-assisted review")

    def test_central_audit_entry_created_for_correction(self):
        self._approve_proposal()
        c = Client()
        c.force_login(self.coord_b)
        self._correction_post(
            c,
            new_decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            correction_reason="Wrong button pressed",
            remarks="Revise",
        )
        log = AuditLog.objects.filter(
            action="FYP_COORDINATOR_PROPOSAL_DECISION_CORRECTED"
        ).latest("created_at")
        self.assertEqual(log.after.get("proposal_id"), self.proposal.pk)
        self.assertEqual(
            log.after.get("previous_decision"), CoordinatorProposalDecision.APPROVED
        )
        self.assertEqual(
            log.after.get("new_decision"), CoordinatorProposalDecision.RETURNED_FOR_REVISION
        )
        self.assertEqual(log.after.get("correction_reason"), "Wrong button pressed")
        self.assertIn("previous_coordinator_review_id", log.after)
        self.assertIn("new_coordinator_review_id", log.after)
