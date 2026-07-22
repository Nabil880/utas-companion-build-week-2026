"""FYP-REJECTION-REPLACEMENT-H1A — supervisor replacement task and form access."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.views import _merge_dashboard_my_tasks, _workflow_task_dashboard_item
from apps.final_year_projects import ai_review_services as ai_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.tasks import TASK_SUPERVISOR
from apps.workflows.models import Task

EECE_UNIT = "Electrical, Electronics & Computer Engineering"

_H1A_FLAGS = dict(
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


def _joint_proposal_post(*, slots: int = 1, title_prefix: str = "Proposal"):
    data = {}
    for i in range(1, slots + 1):
        prefix = f"s{i}"
        data[f"{prefix}-title"] = f"{title_prefix} {i}"
        data[f"{prefix}-description"] = "Description text."
        data[f"{prefix}-objectives"] = "Objective one."
        data[f"{prefix}-expected_outcomes"] = "Outcome one."
        data[f"{prefix}-nature_of_project"] = "Design"
        data[f"{prefix}-software_used"] = "Python"
        data[f"{prefix}-idea_source"] = "Industry"
    data["submit_final"] = "1"
    return data


@override_settings(**_H1A_FLAGS)
class FYPRejectionReplacementTaskH1ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_ops, _ = Role.objects.get_or_create(
            key="OPERATIONS_COORDINATOR", defaults={"name": "Operations Coordinator"}
        )
        cls.pc = User.objects.create_user("h1a_pc", "h1a_pc@test.edu", "pass")
        cls.coord = User.objects.create_user("h1a_coord", "h1a_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("h1a_sup", "h1a_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("h1a_other_sup", "h1a_other_sup@test.edu", "pass")
        cls.cross_pc = User.objects.create_user("h1a_pc_s", "h1a_pc_s@test.edu", "pass")
        _staff(cls.pc, unit=EECE_UNIT, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=cls.role_pc)
        _staff(
            cls.coord,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_lec,
        )
        _staff(
            cls.sup,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_ops,
        )
        _staff(
            cls.other_sup,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_lec,
        )
        _staff(
            cls.cross_pc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_pc,
        )
        cls.coord.staff_profile.name = "Bernard Guzman Cruz"
        cls.coord.staff_profile.save()
        cls.pc.staff_profile.name = "Demo Program Coordinator Rowan"
        cls.pc.staff_profile.save()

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
        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.ADVANCED_DIPLOMA,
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
            slots=[
                {
                    "title": "Miad Smart Campus Proposal",
                    "description": "Smart campus monitoring.",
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

    def _request_ai_and_reject(self):
        ai_services.request_proposal_ai_review(proposal=self.proposal, requested_by=self.coord)
        self.proposal.refresh_from_db()
        from apps.final_year_projects import coordinator_review_services as coord_services

        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.REJECTED,
            decided_by=self.coord,
            remarks="Not suitable.",
        )
        self.proposal.refresh_from_db()

    def _supervisor_form_url(self):
        return reverse("final_year_projects:supervisor_proposals", args=[self.assignment.pk])

    def test_reject_archives_and_creates_replacement_draft(self):
        original_pk = self.proposal.pk
        original_slot = self.proposal.slot
        self._request_ai_and_reject()
        rejected = FYPProposal.objects.get(pk=original_pk)
        self.assertEqual(rejected.status, FYPProposal.STATUS_COORDINATOR_REJECTED)
        self.assertGreaterEqual(rejected.slot, 9000)
        replacement = FYPProposal.objects.get(assignment=self.assignment, slot=original_slot)
        self.assertEqual(replacement.status, FYPProposal.STATUS_DRAFT)
        self.assertNotEqual(replacement.pk, original_pk)

    def test_replacement_task_payload_and_title(self):
        self._request_ai_and_reject()
        task = Task.objects.get(
            task_type=TASK_SUPERVISOR,
            assigned_to=self.sup,
            status="TODO",
            payload__fyp_supervisor_assignment_id=self.assignment.pk,
        )
        self.assertEqual(task.title, "Submit replacement FYP proposal")
        payload = task.payload
        self.assertTrue(payload.get("is_replacement"))
        self.assertEqual(payload.get("fyp_supervisor_assignment_id"), self.assignment.pk)
        self.assertEqual(payload.get("fyp_template_id"), self.tpl.pk)
        self.assertEqual(payload.get("fyp_cycle_id"), self.cycle.pk)
        self.assertEqual(payload.get("level"), ProjectCoordinatorLevel.ADVANCED_DIPLOMA)
        self.assertEqual(payload.get("slot_number"), 1)
        self.assertIn("replacement_proposal_id", payload)
        self.assertIn("rejected_proposal_id", payload)
        self.assertEqual(payload.get("requested_by_name"), "Bernard Guzman Cruz")

    def test_dashboard_task_display_uses_replacement_context(self):
        self._request_ai_and_reject()
        task = Task.objects.get(
            task_type=TASK_SUPERVISOR,
            assigned_to=self.sup,
            status="TODO",
        )
        item = _workflow_task_dashboard_item(task)
        self.assertEqual(item["fyp_display_title"], "Submit replacement FYP proposal")
        self.assertEqual(item["fyp_object_label"], "Replacement proposal · slot 1")
        self.assertIn("Computer Engineering", item["fyp_context_line"])
        self.assertIn("Slot 1", item["fyp_context_line"])
        self.assertEqual(item["fyp_requester_line"], "Requested by: Bernard Guzman Cruz")
        rows = _merge_dashboard_my_tasks(self.sup)
        self.assertTrue(any(i.get("task") and i["task"].pk == task.pk for i in rows))

    def test_assigned_supervisor_can_open_replacement_form_on_locked_template(self):
        self._request_ai_and_reject()
        self.tpl.status = FYPTemplate.STATUS_LOCKED
        self.tpl.save(update_fields=["status", "updated_at"])
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._supervisor_form_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Submit replacement FYP proposal")
        self.assertNotContains(r, "You cannot access this proposal form")

    def test_unrelated_supervisor_denied_with_layout(self):
        self._request_ai_and_reject()
        c = Client()
        c.force_login(self.other_sup)
        r = c.get(self._supervisor_form_url())
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "Access denied", status_code=403)
        self.assertContains(r, "You cannot view this template.", status_code=403)

    def test_cross_branch_user_denied(self):
        self._request_ai_and_reject()
        c = Client()
        c.force_login(self.cross_pc)
        r = c.get(self._supervisor_form_url())
        self.assertEqual(r.status_code, 403)

    def test_supervisor_can_submit_replacement_proposal(self):
        self._request_ai_and_reject()
        replacement = FYPProposal.objects.get(
            assignment=self.assignment, slot=1, status=FYPProposal.STATUS_DRAFT
        )
        c = Client()
        c.force_login(self.sup)
        data = _joint_proposal_post(slots=1, title_prefix="Replacement Smart Campus")
        r = c.post(self._supervisor_form_url(), data)
        self.assertEqual(r.status_code, 302)
        replacement.refresh_from_db()
        self.assertEqual(replacement.status, FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR)
        self.assertEqual(replacement.title, "Replacement Smart Campus 1")

    def test_partial_replacement_when_other_slot_already_submitted(self):
        assignment2 = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.other_sup,
            assigned_by=self.pc,
            required_proposal_count=2,
        )
        fyp_services.ensure_proposal_slots_for_assignment(assignment2)
        fyp_services.submit_supervisor_proposals_joint(
            assignment=assignment2,
            user=self.other_sup,
            slots=[
                {
                    "title": "Slot one proposal",
                    "description": "Desc",
                    "objectives": "Obj",
                    "expected_outcomes": "Out",
                    "nature_of_project": "Design",
                    "software_used": "Python",
                    "idea_source": "Industry",
                },
                {
                    "title": "Slot two proposal",
                    "description": "Desc",
                    "objectives": "Obj",
                    "expected_outcomes": "Out",
                    "nature_of_project": "Design",
                    "software_used": "Python",
                    "idea_source": "Industry",
                },
            ],
            submit_final=True,
            bypass_deadline=False,
        )
        proposal1 = FYPProposal.objects.get(assignment=assignment2, slot=1)
        proposal2 = FYPProposal.objects.get(assignment=assignment2, slot=2)
        FYPTemplateProjectCoordinator.objects.get_or_create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            defaults={"user": self.coord},
        )
        ai_services.request_proposal_ai_review(proposal=proposal1, requested_by=self.coord)
        from apps.final_year_projects import coordinator_review_services as coord_services

        coord_services.record_coordinator_proposal_decision(
            proposal=proposal1,
            decision=CoordinatorProposalDecision.REJECTED,
            decided_by=self.coord,
            remarks="Reject slot 1 only.",
        )
        form_url = reverse("final_year_projects:supervisor_proposals", args=[assignment2.pk])
        c = Client()
        c.force_login(self.other_sup)
        r = c.get(form_url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Proposal slot 1")
        self.assertNotContains(r, "Proposal slot 2")
        data = _joint_proposal_post(slots=1, title_prefix="Replacement slot one")
        post = c.post(form_url, data)
        self.assertEqual(post.status_code, 302)
        replacement = FYPProposal.objects.get(assignment=assignment2, slot=1)
        self.assertEqual(replacement.status, FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR)
        proposal2.refresh_from_db()
        self.assertEqual(proposal2.status, FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR)

    def test_pc_can_still_view_proposals_page_after_rejection(self):
        self._request_ai_and_reject()
        c = Client()
        c.force_login(self.coord)
        url = reverse(
            "final_year_projects:specialization_proposals",
            args=[self.cycle.pk, self.tpl.pk],
        )
        r = c.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Untitled")
