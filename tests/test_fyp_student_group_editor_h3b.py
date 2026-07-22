"""FYP-STUDENT-GROUP-CORRECTION-H3B — pre-workspace bulk draft student group editor."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import correction_services
from apps.final_year_projects import metrics as fyp_metrics
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPProjectWorkspace,
    FYPProposal,
    FYPProposalStudent,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    ProjectCoordinatorLevel,
)
from apps.final_year_projects import coordinator_review_services as coord_services
from apps.final_year_projects import hou_package_services as hou_pkg
from apps.workflows.models import AuditLog
from tests.fyp_ai_review_test_helpers import ensure_completed_ai_review_for_proposal

EECE_UNIT = "Electrical, Electronics & Computer Engineering"

_H3B_FLAGS = dict(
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


def _build_group_post(rows, *, action="save_group", total_forms=None):
    if total_forms is None:
        total_forms = max(len(rows), 1)
    post = {
        "action": action,
        "group-TOTAL_FORMS": str(total_forms),
        "group-INITIAL_FORMS": "0",
        "group-MIN_NUM_FORMS": "0",
        "group-MAX_NUM_FORMS": "1000",
    }
    for i in range(total_forms):
        row = rows[i] if i < len(rows) else {}
        post[f"group-{i}-student_pk"] = str(row.get("student_pk") or "")
        post[f"group-{i}-student_id"] = row.get("student_id", "")
        post[f"group-{i}-student_name"] = row.get("student_name", "")
        if row.get("DELETE"):
            post[f"group-{i}-DELETE"] = "on"
    return post


@override_settings(**_H3B_FLAGS)
class FYPStudentGroupEditorH3BTests(TestCase):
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
        cls.pc = User.objects.create_user("h3b_pc", "h3b_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("h3b_upc", "h3b_upc@test.edu", "pass")
        cls.hou = User.objects.create_user("h3b_hou", "h3b_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("h3b_hod", "h3b_hod@test.edu", "pass")
        cls.coord = User.objects.create_user("h3b_coord", "h3b_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("h3b_sup", "h3b_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("h3b_other_sup", "h3b_other@test.edu", "pass")
        cls.superuser = User.objects.create_superuser("h3b_admin", "h3b_admin@test.edu", "pass")
        for u, role, name in (
            (cls.pc, cls.role_pc, "Program Coord"),
            (cls.upc, cls.role_upc, "Unit Project Coord"),
            (cls.hou, cls.role_hou, "Head of Unit"),
            (cls.hod, cls.role_hod, "Head of Dept"),
            (cls.coord, cls.role_lec, "Level Coord"),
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
                    "title": "Bulk Draft Group Project",
                    "description": "Bulk editor.",
                    "objectives": "Assign students.",
                    "expected_outcomes": "Workspace later.",
                    "nature_of_project": "Design",
                    "software_used": "Python",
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

    def _students_url(self):
        return reverse("final_year_projects:student_assignments", args=[self.proposal.pk])

    def _detail_url(self):
        return reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[self.cycle.pk, self.tpl.pk, self.proposal.pk],
        )

    def _save_group(self, user, rows, *, action="save_group", total_forms=None):
        c = Client()
        c.force_login(user)
        return c.post(
            self._students_url(),
            _build_group_post(rows, action=action, total_forms=total_forms),
        )

    def test_supervisor_can_save_multiple_draft_students_in_one_submit(self):
        r = self._save_group(
            self.sup,
            [
                {"student_id": "H3B-1", "student_name": "Alpha"},
                {"student_id": "H3B-2", "student_name": "Beta"},
                {"student_id": "H3B-3", "student_name": "Gamma"},
            ],
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.proposal.students.count(), 3)
        self.assertFalse(FYPProjectWorkspace.objects.filter(proposal=self.proposal).exists())
        self.assertTrue(AuditLog.objects.filter(action="FYP_STUDENT_ASSIGNED").exists())

    def test_lpc_can_save_multiple_draft_students_in_one_submit(self):
        r = self._save_group(
            self.coord,
            [
                {"student_id": "H3B-L1", "student_name": "LPC One"},
                {"student_id": "H3B-L2", "student_name": "LPC Two"},
            ],
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.proposal.students.count(), 2)

    def test_superuser_can_save_multiple_draft_students(self):
        r = self._save_group(
            self.superuser,
            [
                {"student_id": "H3B-SU1", "student_name": "Admin One"},
                {"student_id": "H3B-SU2", "student_name": "Admin Two"},
            ],
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.proposal.students.count(), 2)

    def test_pc_cannot_save_draft_student_group(self):
        self.assertFalse(
            fyp_perm.user_may_manage_students_on_proposal_phase4(self.pc, self.proposal)
        )
        c = Client()
        c.force_login(self.pc)
        r = c.post(
            self._students_url(),
            _build_group_post([{"student_id": "H3B-PC", "student_name": "Nope"}]),
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.proposal.students.count(), 0)

    def test_upc_cannot_save_draft_student_group(self):
        c = Client()
        c.force_login(self.upc)
        r = c.post(
            self._students_url(),
            _build_group_post([{"student_id": "H3B-UPC", "student_name": "Nope"}]),
        )
        self.assertEqual(r.status_code, 403)

    def test_hou_hod_cannot_save_draft_student_group(self):
        for user in (self.hou, self.hod):
            c = Client()
            c.force_login(user)
            r = c.post(
                self._students_url(),
                _build_group_post(
                    [{"student_id": f"H3B-{user.username}", "student_name": "Nope"}]
                ),
            )
            self.assertEqual(r.status_code, 403, msg=user.username)

    def test_unrelated_supervisor_cannot_save_draft_student_group(self):
        c = Client()
        c.force_login(self.other_sup)
        r = c.post(
            self._students_url(),
            _build_group_post([{"student_id": "H3B-OTHER", "student_name": "Nope"}]),
        )
        self.assertEqual(r.status_code, 403)

    def test_empty_rows_are_ignored(self):
        r = self._save_group(
            self.sup,
            [
                {"student_id": "H3B-E1", "student_name": "Only One"},
                {},
            ],
            total_forms=2,
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.proposal.students.count(), 1)

    def test_duplicate_student_ids_in_submitted_group_are_rejected(self):
        r = self._save_group(
            self.sup,
            [
                {"student_id": "H3B-DUP", "student_name": "First"},
                {"student_id": "h3b-dup", "student_name": "Second"},
            ],
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Duplicate student ID")
        self.assertEqual(self.proposal.students.count(), 0)

    def test_existing_draft_student_can_be_updated_before_workspace(self):
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal,
            user=self.sup,
            student_id="H3B-OLD",
            student_name="Old Name",
        )
        row = FYPProposalStudent.objects.get(proposal=self.proposal)
        r = self._save_group(
            self.sup,
            [{"student_pk": row.pk, "student_id": "H3B-NEW", "student_name": "New Name"}],
        )
        self.assertEqual(r.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.student_id, "H3B-NEW")
        self.assertEqual(row.student_name, "New Name")
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_STUDENT_ASSIGNED",
                entity_id=str(row.pk),
            ).exists()
        )

    def test_existing_draft_student_can_be_removed_before_workspace(self):
        fyp_services.add_student_to_proposal_phase4(
            proposal=self.proposal,
            user=self.sup,
            student_id="H3B-R1",
            student_name="Remove Me",
        )
        row = FYPProposalStudent.objects.get(proposal=self.proposal)
        r = self._save_group(
            self.sup,
            [{"student_pk": row.pk, "DELETE": True}],
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.proposal.students.count(), 0)
        self.assertTrue(AuditLog.objects.filter(action="FYP_STUDENT_REMOVED").exists())

    def test_saving_draft_group_does_not_create_workspace(self):
        before = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"][
            "active_workspaces"
        ]
        r = self._save_group(
            self.sup,
            [{"student_id": "H3B-W0", "student_name": "No Workspace"}],
        )
        self.assertEqual(r.status_code, 302)
        self.assertFalse(FYPProjectWorkspace.objects.filter(proposal=self.proposal).exists())
        after = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"][
            "active_workspaces"
        ]
        self.assertEqual(before, after)

    def test_saving_draft_group_does_not_show_correction_request_mode(self):
        c = Client()
        c.force_login(self.sup)
        c.post(
            self._students_url(),
            _build_group_post([{"student_id": "H3B-C0", "student_name": "Check UI"}]),
        )
        r = c.get(self._students_url())
        self.assertNotContains(r, "Request student correction")
        self.assertNotContains(r, "correction request")
        self.assertContains(r, "Save student group")
        self.assertContains(r, "Draft student group")

    def test_finalize_hidden_or_blocked_with_zero_students(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._students_url())
        self.assertContains(r, "Add at least one student before creating the workspace")
        self.assertNotContains(r, 'value="finalize_workspace"')
        with self.assertRaises(ValueError):
            fyp_services.finalize_student_group_and_create_workspace(
                proposal=self.proposal, actor=self.sup
            )

    def test_finalize_creates_workspace_when_at_least_one_student_exists(self):
        self._save_group(
            self.sup,
            [{"student_id": "H3B-F1", "student_name": "Finalize One"}],
        )
        c = Client()
        c.force_login(self.sup)
        r = c.post(self._students_url(), {"action": "finalize_workspace"})
        self.assertEqual(r.status_code, 302)
        ws = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.assertEqual(
            r["Location"],
            reverse("final_year_projects:project_workspace_detail", args=[ws.pk]),
        )

    def test_after_workspace_bulk_editor_is_hidden(self):
        self._save_group(
            self.sup,
            [{"student_id": "H3B-LK1", "student_name": "Locked"}],
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal, actor=self.sup
        )
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._students_url())
        self.assertNotContains(r, "Draft student group")
        self.assertNotContains(r, "Save student group")
        self.assertNotContains(r, "Add another student row")
        self.assertContains(r, "Assigned students")

    def test_after_workspace_request_student_correction_is_shown(self):
        self._save_group(
            self.sup,
            [{"student_id": "H3B-CR1", "student_name": "Correction"}],
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal, actor=self.sup
        )
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._students_url())
        self.assertContains(r, "Request student correction")

    def test_h3a_multi_item_correction_page_still_works_after_workspace(self):
        self._save_group(
            self.sup,
            [{"student_id": "H3B-M1", "student_name": "Multi"}],
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal, actor=self.sup
        )
        req = correction_services.create_student_correction_request_with_items(
            proposal=self.proposal,
            user=self.coord,
            reason="Add teammate.",
            items=[
                {
                    "operation": "add",
                    "proposed_student_id": "H3B-M2",
                    "proposed_student_name": "Multi Two",
                }
            ],
        )
        corr_url = reverse("final_year_projects:correction_detail", args=[req.pk])
        c = Client()
        c.force_login(self.coord)
        r = c.get(corr_url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Add student")

    def test_proposal_detail_shows_manage_finalize_state_after_draft_saved(self):
        c = Client()
        c.force_login(self.sup)
        self._save_group(
            self.sup,
            [{"student_id": "H3B-D1", "student_name": "Detail Check"}],
        )
        r = c.get(self._detail_url())
        self.assertContains(r, "Manage students")
        self.assertContains(r, "Finalize student group and open workspace")
        self.assertNotContains(r, "Open workspace")

    def test_dashboard_active_workspaces_does_not_increase_until_finalize(self):
        before = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"][
            "active_workspaces"
        ]
        self._save_group(
            self.sup,
            [
                {"student_id": "H3B-DW1", "student_name": "Dash One"},
                {"student_id": "H3B-DW2", "student_name": "Dash Two"},
            ],
        )
        mid = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"][
            "active_workspaces"
        ]
        self.assertEqual(before, mid)
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=self.proposal, actor=self.sup
        )
        after = fyp_metrics.build_specialization_metrics(self.tpl)["stage_metrics"][
            "active_workspaces"
        ]
        self.assertGreater(after, before)
