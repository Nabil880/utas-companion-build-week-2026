"""FYP H2 — coordinator decision task labels and dashboard display."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.views import _merge_dashboard_my_tasks, _workflow_task_dashboard_item
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPProposal,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.tasks import TASK_COORDINATOR_DECISION
from apps.workflows.models import Task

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


@override_settings(**_C5C_FLAGS)
class FYPCoordinatorTaskDisplayH2Tests(TestCase):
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
        cls.upc = User.objects.create_user("h2_upc", "h2_upc@test.edu", "pass")
        cls.sup = User.objects.create_user("h2_sup", "h2_sup@test.edu", "pass")
        for u in (cls.pc, cls.coord, cls.sup, cls.upc):
            _staff(
                u,
                unit="H2 FYP Unit",
                spec="Computer Engineering",
                branch=UtasBranch.MUSCAT,
                role=cls.role_lec,
            )
        cls.pc.staff_profile.role = cls.role_pc
        cls.pc.staff_profile.name = "Demo Coordinator Rowan"
        cls.pc.staff_profile.save()
        cls.upc.staff_profile.name = "Mohammed UPC"
        cls.upc.staff_profile.save()

        cls.tpl = FYPTemplate.objects.create(
            unit="H2 FYP Unit",
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2064-65",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=25),
            created_by=cls.upc,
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
        cls.proposal = FYPProposal.objects.get(assignment=cls.assignment, slot=1)
        cls.proposal.title = "Smart Campus IoT"
        cls.proposal.status = FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR
        cls.proposal.save()

    def _request_ai_url(self):
        return reverse(
            "final_year_projects:request_ai_proposal_review",
            args=[self.proposal.pk],
        )

    def test_task_payload_includes_title_and_requester(self):
        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        task = Task.objects.get(
            task_type=TASK_COORDINATOR_DECISION,
            assigned_to=self.coord,
            payload__fyp_proposal_id=self.proposal.pk,
        )
        self.assertEqual(task.payload.get("proposal_title"), "Smart Campus IoT")
        self.assertEqual(task.payload.get("ai_requested_by_id"), self.pc.pk)
        self.assertIn("Demo Coordinator", task.payload.get("ai_requested_by_name", ""))
        self.assertIn("Computer Engineering", task.payload.get("description", ""))

    def test_dashboard_item_shows_proposal_context_not_workflow_id(self):
        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        task = Task.objects.get(
            task_type=TASK_COORDINATOR_DECISION,
            assigned_to=self.coord,
            payload__fyp_proposal_id=self.proposal.pk,
        )
        item = _workflow_task_dashboard_item(task)
        self.assertEqual(item["fyp_object_label"], "Smart Campus IoT")
        self.assertIn("Computer Engineering", item["fyp_context_line"])
        self.assertIn("Demo Coordinator", item["fyp_requester_line"])
        self.assertNotIn("Final Year Projects #", item["fyp_context_line"])

    def test_dashboard_home_lists_coordinator_task_for_lpc(self):
        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        c.force_login(self.coord)
        r = c.get(reverse("dashboard_home"))
        self.assertContains(r, "Smart Campus IoT")
        self.assertContains(r, "AI review requested by:")
        self.assertContains(r, "Demo Coordinator")
        self.assertNotContains(r, f"Final Year Projects #{self.tpl.workflow_id}")

    def test_coordinator_task_visible_without_advanced_workflow(self):
        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        items = _merge_dashboard_my_tasks(self.coord)
        self.assertTrue(
            any(i.get("task") and i["task"].task_type == TASK_COORDINATOR_DECISION for i in items)
        )

    def test_task_deep_link_opens_proposal_detail(self):
        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        task = Task.objects.get(
            task_type=TASK_COORDINATOR_DECISION,
            assigned_to=self.coord,
            payload__fyp_proposal_id=self.proposal.pk,
        )
        c.force_login(self.coord)
        r = c.get(reverse("task_detail", args=[task.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertIn(str(self.proposal.pk), r.url)

    def test_hou_return_rereview_task_dashboard_labels(self):
        from apps.final_year_projects import hou_package_services as hou_pkg
        from apps.final_year_projects import hou_return_routing_services as hou_route
        from apps.final_year_projects import coordinator_review_services as coord_services
        from apps.final_year_projects.models import CoordinatorProposalDecision

        c = Client()
        c.force_login(self.pc)
        c.post(self._request_ai_url())
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.APPROVED,
            decided_by=self.coord,
        )
        fyp_services.set_proposal_selected_for_hou_phase4(
            proposal=self.proposal, user=self.pc, selected=True
        )
        fyp_services.submit_template_hou_package_phase4(template=self.tpl, user=self.pc)
        hou = User.objects.create_user("h2_hou", "h2_hou@test.edu", "pass")
        _staff(
            hou,
            unit="H2 FYP Unit",
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})[0],
        )
        hou_pkg.hou_return_proposal_phase4(
            template=self.tpl,
            proposal=self.proposal,
            actor=hou,
            remarks="Needs another LPC review.",
        )
        hou_route.route_hou_return_to_lpc_phase4(
            proposal=self.proposal,
            actor=self.pc,
            routing_note="Re-review please.",
        )
        task = Task.objects.get(
            task_type=TASK_COORDINATOR_DECISION,
            assigned_to=self.coord,
            payload__hou_return_rereview=True,
        )
        item = _workflow_task_dashboard_item(task)
        self.assertEqual(item["fyp_display_title"], "Review HoU-returned FYP proposal")
        self.assertEqual(item["fyp_object_label"], "Smart Campus IoT")
        self.assertEqual(item["fyp_requester_line"], "HoU remarks available")
