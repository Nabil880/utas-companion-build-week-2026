"""FYP-SUPERVISOR-REVISION-UX-H1 — supervisor revision task display and revision page."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.views import _merge_dashboard_my_tasks, _workflow_task_dashboard_item
from apps.final_year_projects import ai_review_services as ai_services
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPProposal,
    FYPProposalAIReviewStatus,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects.tasks import TASK_SUPERVISOR_REVISION
from apps.workflows.models import Task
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


def _revision_body(*, title="Revised Smart Campus Title"):
    return {
        "title": title,
        "description": "Updated abstract.",
        "objectives": "Updated objectives.",
        "expected_outcomes": "Updated outcomes.",
        "nature_of_project": "Design",
        "software_used": "Arduino",
        "idea_source": "Students",
    }


@override_settings(**_H1_FLAGS)
class FYPSupervisorRevisionUXH1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.pc = User.objects.create_user("rev_pc", "rev_pc@test.edu", "pass")
        cls.coord = User.objects.create_user("rev_coord", "rev_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("rev_sup", "rev_sup@test.edu", "pass")
        _staff(
            cls.pc,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_pc,
            name="Demo Program Coordinator Rowan",
        )
        _staff(
            cls.coord,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_lec,
            name="Bernard Guzman Cruz",
        )
        _staff(
            cls.sup,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=cls.role_lec,
            name="Yasir Supervisor",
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
                    "title": "Smart Campus System Using Arduino, AI, IoT, Mobile App, Solar Power, and Cloud Dashboard",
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
        cls.proposal.slot = 2
        cls.proposal.save(update_fields=["slot", "updated_at"])

    def _request_modifications(self, *, remarks="Adjust scope and outcomes.", suggested_title=""):
        ensure_completed_ai_review_for_proposal(self.proposal, requested_by=self.pc)
        coord_services.record_coordinator_proposal_decision(
            proposal=self.proposal,
            decision=CoordinatorProposalDecision.RETURNED_FOR_REVISION,
            decided_by=self.coord,
            remarks=remarks,
            approved_title=suggested_title,
        )
        self.proposal.refresh_from_db()

    def _revision_task(self):
        return Task.objects.get(
            task_type=TASK_SUPERVISOR_REVISION,
            assigned_to=self.sup,
            payload__fyp_proposal_id=self.proposal.pk,
        )

    def _revision_url(self):
        return reverse("final_year_projects:proposal_revision", args=[self.proposal.pk])

    def _proposals_url(self):
        return reverse(
            "final_year_projects:specialization_proposals",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def test_lpc_modifications_create_enriched_supervisor_revision_task(self):
        self._request_modifications(
            suggested_title="Smart Campus System — Revised Scope",
        )
        task = self._revision_task()
        payload = task.payload
        self.assertEqual(task.title, "Revise FYP proposal")
        self.assertEqual(
            payload["proposal_title"],
            "Smart Campus System Using Arduino, AI, IoT, Mobile App, Solar Power, and Cloud Dashboard",
        )
        self.assertEqual(payload["slot_number"], 2)
        self.assertEqual(payload["cycle_display_name"], "FYP Spring 2026")
        self.assertEqual(payload["lpc_name"], "Bernard Guzman Cruz")
        self.assertEqual(payload["decision_remarks"], "Adjust scope and outcomes.")
        self.assertEqual(payload["suggested_updated_title"], "Smart Campus System — Revised Scope")
        self.assertTrue(payload["is_lpc_revision"])

    def test_dashboard_task_shows_lpc_not_template_creator(self):
        self._request_modifications()
        task = self._revision_task()
        item = _workflow_task_dashboard_item(task)
        self.assertEqual(item["fyp_display_title"], "Revise FYP proposal")
        self.assertIn("Smart Campus System Using Arduino", item["fyp_object_label"])
        self.assertIn("Computer Engineering", item["fyp_context_line"])
        self.assertIn("Slot 2", item["fyp_context_line"])
        self.assertIn("FYP Spring 2026", item["fyp_context_line"])
        self.assertEqual(item["fyp_requester_line"], "Requested by: Bernard Guzman Cruz")
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("dashboard_home"))
        self.assertNotContains(r, "By: Mohammed")
        self.assertNotContains(r, f"Final Year Projects #{self.tpl.workflow_id}")
        self.assertContains(r, "Requested by: Bernard Guzman Cruz")
        self.assertContains(r, "Smart Campus System Using Arduino")

    def test_revision_page_copy_navigation_and_feedback(self):
        self._request_modifications(
            remarks="Clarify IoT integration.",
            suggested_title="Smart Campus — IoT Focus",
        )
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._revision_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Revise FYP proposal")
        self.assertContains(r, "Back to proposals")
        self.assertContains(r, "Level Project Coordinator feedback")
        self.assertContains(r, "Bernard Guzman Cruz")
        self.assertContains(r, "Approve with modifications")
        self.assertContains(r, "Clarify IoT integration.")
        self.assertContains(r, "Smart Campus — IoT Focus")
        self.assertContains(r, "Level Project Coordinator feedback, then submit your revision.")
        self.assertContains(r, "Suggested revised title: Smart Campus — IoT Focus")
        self.assertNotContains(r, "panel")
        self.assertNotContains(r, "Back to template")

    def test_revision_page_shows_no_suggested_title_message_when_blank(self):
        self._request_modifications(suggested_title="")
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._revision_url())
        self.assertContains(r, "No revised title was suggested.")

    def test_submit_revision_completes_task_and_redirects_cycle_first(self):
        self._request_modifications()
        c = Client()
        c.force_login(self.sup)
        r = c.post(self._revision_url(), _revision_body())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, self._proposals_url())
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, FYPProposal.STATUS_REVISION_SUBMITTED)
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_SUPERVISOR_REVISION,
                payload__fyp_proposal_id=self.proposal.pk,
                status="TODO",
            ).exists()
        )

    def test_ai_stale_marking_after_revision_content_change(self):
        self._request_modifications()
        c = Client()
        c.force_login(self.sup)
        c.post(self._revision_url(), _revision_body(title="Changed title after LPC feedback"))
        latest = ai_services.get_latest_ai_review(self.proposal)
        self.assertEqual(latest.status, FYPProposalAIReviewStatus.STALE)

    def test_legacy_revision_route_still_works(self):
        self._request_modifications()
        c = Client()
        c.force_login(self.sup)
        self.assertEqual(c.get(self._revision_url()).status_code, 200)

    def test_revision_task_visible_without_panel_flag(self):
        self._request_modifications()
        items = _merge_dashboard_my_tasks(self.sup)
        self.assertTrue(
            any(
                i.get("task")
                and i["task"].task_type == TASK_SUPERVISOR_REVISION
                for i in items
            )
        )

    def test_maybe_refresh_backfills_legacy_task_payload(self):
        self._request_modifications()
        task = self._revision_task()
        task.payload = {
            "fyp_template_id": self.tpl.pk,
            "fyp_proposal_id": self.proposal.pk,
            "fyp_supervisor_assignment_id": self.assignment.pk,
            "level": self.assignment.level,
        }
        task.title = "Revise FYP proposal · slot 2 · Computer Engineering"
        task.save(update_fields=["title", "payload"])
        from apps.final_year_projects.task_display import maybe_refresh_supervisor_revision_task_record

        maybe_refresh_supervisor_revision_task_record(task)
        task.refresh_from_db()
        self.assertEqual(task.title, "Revise FYP proposal")
        self.assertEqual(task.payload.get("lpc_name"), "Bernard Guzman Cruz")
        self.assertIn("Smart Campus System Using Arduino", task.payload.get("proposal_title", ""))
