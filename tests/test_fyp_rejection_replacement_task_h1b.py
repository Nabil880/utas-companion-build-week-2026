"""FYP-REJECTION-REPLACEMENT-H1B — dashboard display and stale supervisor task cleanup."""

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
from apps.final_year_projects.task_display import (
    resolve_supervisor_proposal_task_display,
    supervisor_proposal_task_display_title,
)
from apps.final_year_projects.tasks import TASK_SUPERVISOR
from apps.workflows.models import Task

EECE_UNIT = "Electrical, Electronics & Computer Engineering"

_H1B_FLAGS = dict(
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


@override_settings(**_H1B_FLAGS)
class FYPRejectionReplacementTaskH1BTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.pc = User.objects.create_user("h1b_pc", "h1b_pc@test.edu", "pass")
        cls.coord = User.objects.create_user("h1b_coord", "h1b_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("h1b_sup", "h1b_sup@test.edu", "pass")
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
            role=cls.role_lec,
        )
        cls.coord.staff_profile.name = "Bernard Guzman Cruz"
        cls.coord.staff_profile.save()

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
                    "title": "Original proposal",
                    "description": "Desc",
                    "objectives": "Obj",
                    "expected_outcomes": "Out",
                    "nature_of_project": "Design",
                    "software_used": "Python",
                    "idea_source": "Industry",
                }
            ],
            submit_final=True,
            bypass_deadline=False,
        )
        cls.proposal = FYPProposal.objects.get(assignment=cls.assignment, slot=1)

    def _reject_proposal(self):
        ai_services.request_proposal_ai_review(proposal=self.proposal, requested_by=self.coord)
        self.proposal.refresh_from_db()
        from apps.final_year_projects import coordinator_review_services as coord_services

        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.REJECTED,
            decided_by=self.coord,
            remarks="Reject for replacement.",
        )
        self.proposal.refresh_from_db()

    def test_initial_supervisor_task_completed_after_submit(self):
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR,
                assigned_to=self.sup,
                status="TODO",
                payload__fyp_supervisor_assignment_id=self.assignment.pk,
            ).exists()
        )

    def test_rejection_creates_exactly_one_open_replacement_task(self):
        self._reject_proposal()
        open_tasks = Task.objects.filter(
            task_type=TASK_SUPERVISOR,
            assigned_to=self.sup,
            status="TODO",
            payload__fyp_supervisor_assignment_id=self.assignment.pk,
        )
        self.assertEqual(open_tasks.count(), 1)
        self.assertTrue(open_tasks.first().payload.get("is_replacement"))

    def test_dashboard_renders_replacement_title_and_context(self):
        self._reject_proposal()
        task = Task.objects.get(
            task_type=TASK_SUPERVISOR,
            assigned_to=self.sup,
            status="TODO",
        )
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Submit replacement FYP proposal")
        self.assertContains(r, "Replacement proposal · slot 1")
        self.assertContains(r, "Computer Engineering")
        self.assertContains(r, "FYP Spring 2026")
        self.assertContains(r, "Requested by: Bernard Guzman Cruz")
        self.assertNotContains(r, "Final Year Projects #")
        self.assertNotContains(r, "By: Mohammed")
        item = _workflow_task_dashboard_item(task)
        self.assertEqual(item["fyp_display_title"], "Submit replacement FYP proposal")

    def test_legacy_generic_task_displays_as_replacement_after_reopen(self):
        self._reject_proposal()
        task = Task.objects.get(
            task_type=TASK_SUPERVISOR,
            assigned_to=self.sup,
            status="TODO",
        )
        task.title = "Submit FYP proposals · Computer Engineering · S2"
        task.payload = {"fyp_template_id": self.tpl.pk}
        task.save(update_fields=["title", "payload"])
        state = resolve_supervisor_proposal_task_display(task)
        self.assertTrue(state.is_replacement)
        self.assertEqual(state.slot_number, 1)
        self.assertEqual(supervisor_proposal_task_display_title(task), "Submit replacement FYP proposal")

    def test_replacement_task_deep_link_opens_form(self):
        self._reject_proposal()
        task = Task.objects.get(task_type=TASK_SUPERVISOR, assigned_to=self.sup, status="TODO")
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("task_detail", args=[task.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/assignment/", r.url)

    def test_submitting_replacement_completes_task(self):
        self._reject_proposal()
        c = Client()
        c.force_login(self.sup)
        url = reverse("final_year_projects:supervisor_proposals", args=[self.assignment.pk])
        r = c.post(url, _joint_proposal_post(slots=1, title_prefix="Replacement"))
        self.assertEqual(r.status_code, 302)
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR,
                assigned_to=self.sup,
                status="TODO",
                payload__fyp_supervisor_assignment_id=self.assignment.pk,
            ).exists()
        )

    def test_no_duplicate_tasks_when_stale_generic_left_open(self):
        wf = self.tpl.workflow
        stale = Task.objects.create(
            workflow=wf,
            task_type=TASK_SUPERVISOR,
            title="Submit FYP proposals · Computer Engineering · S2",
            status="TODO",
            assigned_to=self.sup,
            payload={"fyp_template_id": self.tpl.pk},
        )
        self._reject_proposal()
        open_tasks = Task.objects.filter(
            task_type=TASK_SUPERVISOR,
            assigned_to=self.sup,
            status="TODO",
        )
        self.assertEqual(open_tasks.count(), 1)
        self.assertEqual(open_tasks.first().pk, stale.pk)
        self.assertEqual(open_tasks.first().title, "Submit replacement FYP proposal")
        self.assertTrue(open_tasks.first().payload.get("is_replacement"))

    def test_dashboard_merge_shows_single_replacement_item(self):
        self._reject_proposal()
        items = _merge_dashboard_my_tasks(self.sup)
        supervisor_items = [
            i for i in items if i.get("task") and i["task"].task_type == TASK_SUPERVISOR
        ]
        self.assertEqual(len(supervisor_items), 1)
        self.assertEqual(
            supervisor_items[0]["fyp_display_title"], "Submit replacement FYP proposal"
        )
