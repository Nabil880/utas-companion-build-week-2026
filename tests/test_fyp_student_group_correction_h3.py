"""FYP-STUDENT-GROUP-CORRECTION-H3A — multi-item student corrections + dashboard tasks."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import correction_services
from apps.final_year_projects import permissions as fyp_perm
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects import task_display
from apps.final_year_projects.models import (
    CoordinatorProposalDecision,
    FYPCorrectionRequest,
    FYPCorrectionRequestItem,
    FYPCorrectionRequestItemOperation,
    FYPCorrectionRequestStatus,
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
from apps.final_year_projects.tasks import (
    TASK_STUDENT_CORRECTION_APPLY,
    TASK_STUDENT_CORRECTION_LPC_REVIEW,
)
from apps.workflows.models import AuditLog, Task
from tests.fyp_ai_review_test_helpers import ensure_completed_ai_review_for_proposal

EECE_UNIT = "Electrical, Electronics & Computer Engineering"

_H3_FLAGS = dict(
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


@override_settings(**_H3_FLAGS)
class FYPStudentGroupCorrectionH3ATests(TestCase):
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
        cls.pc = User.objects.create_user("h3_pc", "h3_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("h3_upc", "h3_upc@test.edu", "pass")
        cls.hou = User.objects.create_user("h3_hou", "h3_hou@test.edu", "pass")
        cls.hod = User.objects.create_user("h3_hod", "h3_hod@test.edu", "pass")
        cls.coord = User.objects.create_user("h3_coord", "h3_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("h3_sup", "h3_sup@test.edu", "pass")
        cls.other_sup = User.objects.create_user("h3_osup", "h3_osup@test.edu", "pass")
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
                    "title": "Smart E-Cart Using Arduino and RFID",
                    "description": "Cart project.",
                    "objectives": "Build.",
                    "expected_outcomes": "Demo.",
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
        fyp_services.add_student_to_proposal_phase4(
            proposal=cls.proposal,
            user=cls.sup,
            student_id="H3-1",
            student_name="Student One",
        )
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=cls.proposal, actor=cls.sup
        )
        cls.proposal.refresh_from_db()
        cls.tpl.refresh_from_db()

    def _corr_url(self):
        return reverse(
            "final_year_projects:request_student_correction", args=[self.proposal.pk]
        )

    def test_multi_item_create_and_detail_display(self):
        existing = FYPProposalStudent.objects.get(proposal=self.proposal)
        req = correction_services.create_student_correction_request_with_items(
            proposal=self.proposal,
            user=self.sup,
            reason="Adjust the group.",
            items=[
                {
                    "operation": "add",
                    "proposed_student_id": "H3-2",
                    "proposed_student_name": "Student Two",
                },
                {
                    "operation": "add",
                    "proposed_student_id": "H3-3",
                    "proposed_student_name": "Student Three",
                },
                {
                    "operation": "remove",
                    "existing_student": existing,
                },
            ],
        )
        self.assertEqual(req.items.count(), 3)
        self.assertTrue(
            FYPCorrectionRequestItem.objects.filter(
                correction_request=req, operation=FYPCorrectionRequestItemOperation.ADD
            ).exists()
        )
        rows = correction_services.build_correction_items_display(req)
        self.assertEqual(len(rows), 3)
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._corr_url())
        self.assertContains(r, "Student One")
        self.assertContains(r, "Current students")
        self.assertNotContains(r, "No students currently assigned")
        detail = c.get(reverse("final_year_projects:correction_detail", args=[req.pk]))
        self.assertContains(detail, "Requested changes")
        self.assertContains(detail, "Add student — H3-2")
        self.assertNotContains(detail, "white-space:pre-wrap")

    def test_lpc_can_submit_and_roles_blocked(self):
        req = correction_services.create_student_correction_request_with_items(
            proposal=self.proposal,
            user=self.coord,
            reason="LPC adjustment",
            items=[
                {
                    "operation": "add",
                    "proposed_student_id": "H3-LPC",
                    "proposed_student_name": "LPC Student",
                }
            ],
        )
        self.assertEqual(req.requested_by_id, self.coord.pk)
        for user in (self.pc, self.upc, self.hou, self.hod, self.other_sup):
            self.assertFalse(
                fyp_perm.user_may_create_student_correction_request(user, self.proposal),
                msg=user.username,
            )

    def test_tasks_and_lpc_accept_and_apply(self):
        existing = FYPProposalStudent.objects.get(proposal=self.proposal)
        req = correction_services.create_student_correction_request_with_items(
            proposal=self.proposal,
            user=self.sup,
            reason="Group fix",
            items=[
                {
                    "operation": "update",
                    "existing_student": existing,
                    "proposed_student_id": "H3-1A",
                    "proposed_student_name": "Student One Updated",
                },
                {
                    "operation": "add",
                    "proposed_student_id": "H3-2",
                    "proposed_student_name": "Student Two",
                },
            ],
        )
        lpc_tasks = Task.objects.filter(
            task_type=TASK_STUDENT_CORRECTION_LPC_REVIEW,
            payload__fyp_correction_request_id=req.pk,
            status="TODO",
        )
        self.assertTrue(lpc_tasks.filter(assigned_to=self.coord).exists())
        task = lpc_tasks.get(assigned_to=self.coord)
        self.assertEqual(
            task_display.student_correction_task_object_label(task),
            "Smart E-Cart Using Arduino and RFID",
        )
        self.assertIn("FYP Spring 2026", task_display.student_correction_task_context_line(task))
        self.assertIn("2 requested", task_display.student_correction_task_details_line(task))
        self.assertIn("Proposal Supervisor", task_display.student_correction_task_requester_line(task))
        self.assertNotIn("Final Year Projects #", task_display.student_correction_task_object_label(task))

        with self.assertRaises(ValueError):
            correction_services.apply_correction_request(request_obj=req, user=self.pc)

        correction_services.level_review_correction_request(
            request_obj=req, user=self.coord, action="accept_and_apply", notes="OK"
        )
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_STUDENT_CORRECTION_LPC_REVIEW,
                payload__fyp_correction_request_id=req.pk,
                status="TODO",
            ).exists()
        )
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_STUDENT_CORRECTION_APPLY,
                payload__fyp_correction_request_id=req.pk,
                status="TODO",
            ).exists()
        )
        req.refresh_from_db()
        self.assertEqual(req.status, FYPCorrectionRequestStatus.LPC_APPROVED_APPLIED)
        self.proposal.refresh_from_db()
        self.assertTrue(
            FYPProposalStudent.objects.filter(proposal=self.proposal, student_id="H3-1A").exists()
        )
        self.assertTrue(
            FYPProposalStudent.objects.filter(proposal=self.proposal, student_id="H3-2").exists()
        )
        ws = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.assertEqual(ws.student_count, 2)

    def test_lpc_reject_no_apply_task(self):
        req = correction_services.create_student_correction_request_with_items(
            proposal=self.proposal,
            user=self.sup,
            reason="Bad request",
            items=[
                {
                    "operation": "add",
                    "proposed_student_id": "H3-X",
                    "proposed_student_name": "Nope",
                }
            ],
        )
        correction_services.level_review_correction_request(
            request_obj=req, user=self.coord, action="reject", notes="No"
        )
        req.refresh_from_db()
        self.assertEqual(req.status, FYPCorrectionRequestStatus.LPC_REJECTED)
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_STUDENT_CORRECTION_APPLY,
                payload__fyp_correction_request_id=req.pk,
                status="TODO",
            ).exists()
        )

    def test_validation_duplicates_and_foreign_student(self):
        existing = FYPProposalStudent.objects.get(proposal=self.proposal)
        with self.assertRaises(ValueError):
            correction_services.create_student_correction_request_with_items(
                proposal=self.proposal,
                user=self.sup,
                reason="dup ids",
                items=[
                    {
                        "operation": "add",
                        "proposed_student_id": "DUP",
                        "proposed_student_name": "A",
                    },
                    {
                        "operation": "add",
                        "proposed_student_id": "dup",
                        "proposed_student_name": "B",
                    },
                ],
            )
        with self.assertRaises(ValueError):
            correction_services.create_student_correction_request_with_items(
                proposal=self.proposal,
                user=self.sup,
                reason="existing id",
                items=[
                    {
                        "operation": "add",
                        "proposed_student_id": "H3-1",
                        "proposed_student_name": "Clash",
                    }
                ],
            )
        other_assignment = FYPSupervisorAssignment.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=self.other_sup,
            assigned_by=self.pc,
            required_proposal_count=1,
        )
        other = FYPProposal.objects.create(
            assignment=other_assignment,
            slot=1,
            title="Other",
            status=FYPProposal.STATUS_COORDINATOR_APPROVED,
        )
        foreign = FYPProposalStudent.objects.create(
            proposal=other, student_id="OTHER", student_name="Other Student"
        )
        with self.assertRaises(ValueError):
            correction_services.create_student_correction_request_with_items(
                proposal=self.proposal,
                user=self.sup,
                reason="foreign",
                items=[{"operation": "remove", "existing_student": foreign}],
            )
        # sanity: existing still ok for remove
        correction_services.create_student_correction_request_with_items(
            proposal=self.proposal,
            user=self.sup,
            reason="ok remove",
            items=[{"operation": "remove", "existing_student": existing}],
        )

    def test_legacy_single_requested_change_fallback(self):
        existing = FYPProposalStudent.objects.get(proposal=self.proposal)
        req = FYPCorrectionRequest.objects.create(
            template=self.tpl,
            proposal=self.proposal,
            student=existing,
            requested_by=self.sup,
            request_type="STUDENT_CORRECTION",
            level=self.proposal.assignment.level,
            current_snapshot=correction_services.build_proposal_student_snapshot(self.proposal),
            requested_change={
                "operation": "update",
                "student_pk": existing.pk,
                "student_id": "H3-LEG",
                "student_name": "Legacy Updated",
            },
            reason="Legacy path",
            status=FYPCorrectionRequestStatus.LEVEL_RECOMMENDED,
        )
        correction_services.apply_correction_request(request_obj=req, user=self.pc)
        existing.refresh_from_db()
        self.assertEqual(existing.student_id, "H3-LEG")
        self.assertEqual(existing.student_name, "Legacy Updated")


def _build_correction_formset_post(items, *, reason="Adjust the group."):
    post = {
        "reason": reason,
        "form-TOTAL_FORMS": str(len(items)),
        "form-INITIAL_FORMS": "0",
        "form-MIN_NUM_FORMS": "0",
        "form-MAX_NUM_FORMS": "1000",
        "manual-TOTAL_FORMS": "0",
        "manual-INITIAL_FORMS": "0",
        "manual-MIN_NUM_FORMS": "0",
        "manual-MAX_NUM_FORMS": "1000",
    }
    for i, item in enumerate(items):
        post[f"form-{i}-operation"] = item["operation"]
        post[f"form-{i}-student"] = str(item.get("student_pk") or "")
        post[f"form-{i}-student_id"] = item.get("student_id", "")
        post[f"form-{i}-student_name"] = item.get("student_name", "")
        post[f"form-{i}-note"] = item.get("note", "")
    return post


def _main_editor_html(response):
    content = response.content.decode()
    return content.split("<details")[0]


@override_settings(**_H3_FLAGS)
class FYPStudentCorrectionEditorUXTests(FYPStudentGroupCorrectionH3ATests):
    def test_request_page_shows_current_students_and_actions(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._corr_url())
        self.assertEqual(r.status_code, 200)
        main = _main_editor_html(r)
        self.assertIn("Current students", main)
        self.assertIn("Student One", main)
        self.assertIn(">Update<", main)
        self.assertIn(">Remove<", main)
        self.assertIn('id="correction-add-open"', main)
        self.assertIn("Add student", main)

    def test_request_page_hides_raw_formset_labels(self):
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._corr_url())
        main = _main_editor_html(r)
        self.assertNotIn("Change 1", main)
        self.assertNotIn("Operation:", main)
        self.assertNotIn("Existing student:", main)
        self.assertIn('id="correction-formset-hidden"', r.content.decode())
        self.assertIn('name="form-TOTAL_FORMS"', r.content.decode())

    def test_posting_multiple_items_creates_correction_items(self):
        existing = FYPProposalStudent.objects.get(proposal=self.proposal)
        c = Client()
        c.force_login(self.sup)
        post = _build_correction_formset_post(
            [
                {
                    "operation": "add",
                    "student_id": "H3-UX-2",
                    "student_name": "Student Two",
                },
                {
                    "operation": "update",
                    "student_pk": existing.pk,
                    "student_id": "H3-UX-1A",
                    "student_name": "Student One Updated",
                },
            ]
        )
        r = c.post(self._corr_url(), post)
        self.assertEqual(r.status_code, 302)
        req = FYPCorrectionRequest.objects.latest("pk")
        self.assertEqual(req.items.count(), 2)

    def test_posting_duplicate_items_rejected(self):
        c = Client()
        c.force_login(self.sup)
        post = _build_correction_formset_post(
            [
                {"operation": "add", "student_id": "DUP-UX", "student_name": "A"},
                {"operation": "add", "student_id": "dup-ux", "student_name": "B"},
            ]
        )
        r = c.post(self._corr_url(), post)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(FYPCorrectionRequest.objects.filter(reason="Adjust the group.").exists())

    def test_detail_and_dashboard_task_after_formset_submit(self):
        existing = FYPProposalStudent.objects.get(proposal=self.proposal)
        c = Client()
        c.force_login(self.coord)
        post = _build_correction_formset_post(
            [
                {
                    "operation": "add",
                    "student_id": "H3-UX-T",
                    "student_name": "Task Student",
                }
            ],
            reason="Need teammate.",
        )
        r = c.post(self._corr_url(), post)
        self.assertEqual(r.status_code, 302)
        req = FYPCorrectionRequest.objects.latest("pk")
        detail = c.get(reverse("final_year_projects:correction_detail", args=[req.pk]))
        self.assertContains(detail, "Requested changes")
        self.assertContains(detail, "Add student — H3-UX-T")
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_STUDENT_CORRECTION_LPC_REVIEW,
                payload__fyp_correction_request_id=req.pk,
                status="TODO",
            ).exists()
        )


@override_settings(**_H3_FLAGS)
class FYPStudentCorrectionTaskDashboardH3CTests(FYPStudentGroupCorrectionH3ATests):
    def _create_lpc_review_task(self):
        existing = FYPProposalStudent.objects.get(proposal=self.proposal)
        req = correction_services.create_student_correction_request_with_items(
            proposal=self.proposal,
            user=self.sup,
            reason="Dashboard routing check.",
            items=[
                {
                    "operation": "add",
                    "proposed_student_id": "H3C-2",
                    "proposed_student_name": "Student Two",
                },
                {
                    "operation": "update",
                    "existing_student": existing,
                    "proposed_student_id": "H3C-1A",
                    "proposed_student_name": "Student One Updated",
                },
            ],
        )
        task = Task.objects.get(
            task_type=TASK_STUDENT_CORRECTION_LPC_REVIEW,
            assigned_to=self.coord,
            payload__fyp_correction_request_id=req.pk,
        )
        return req, task

    def test_lpc_dashboard_task_shows_proposal_title_and_requester(self):
        req, task = self._create_lpc_review_task()
        from apps.dashboard.views import _merge_dashboard_my_tasks, _workflow_task_dashboard_item

        item = _workflow_task_dashboard_item(task)
        self.assertEqual(item["fyp_display_title"], "Review FYP student correction request")
        self.assertEqual(item["fyp_object_label"], "Smart E-Cart Using Arduino and RFID")
        self.assertIn("Computer Engineering", item["fyp_context_line"])
        self.assertIn("Advanced Diploma", item["fyp_context_line"])
        self.assertIn("FYP Spring 2026", item["fyp_context_line"])
        self.assertIn("2 requested", item["fyp_details_line"])
        self.assertIn("Proposal Supervisor", item["fyp_requester_line"])
        self.assertNotIn(self.pc.username, item["fyp_requester_line"])

        c = Client()
        c.force_login(self.coord)
        dashboard = c.get(reverse("dashboard_home"))
        my_tasks_html = dashboard.content.decode().split("My Tasks", 1)[1].split("Tasks I Issued", 1)[0]
        self.assertIn("Smart E-Cart Using Arduino and RFID", my_tasks_html)
        self.assertIn("Proposal Supervisor", my_tasks_html)
        self.assertNotIn(f"Final Year Projects #{task.workflow_id}", my_tasks_html)
        self.assertNotIn("placeholder task page", my_tasks_html.lower())

        corr_url = reverse("final_year_projects:correction_detail", args=[req.pk])
        self.assertContains(dashboard, corr_url)
        detail = c.get(corr_url)
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Requested changes")
        self.assertNotContains(detail, "placeholder task page")

    def test_pending_fyp_tasks_list_links_to_correction_detail(self):
        req, task = self._create_lpc_review_task()
        c = Client()
        c.force_login(self.coord)
        pending = c.get(reverse("final_year_projects:pending_tasks"))
        self.assertEqual(pending.status_code, 200)
        corr_url = reverse("final_year_projects:correction_detail", args=[req.pk])
        self.assertContains(pending, corr_url)
        self.assertContains(pending, "Smart E-Cart Using Arduino and RFID")
        self.assertContains(pending, "Student group correction")
        self.assertContains(pending, "Proposal Supervisor")
        self.assertNotContains(pending, reverse("task_detail", args=[task.pk]))

    def test_correction_detail_uses_cycle_first_context(self):
        req, _task = self._create_lpc_review_task()
        c = Client()
        c.force_login(self.coord)
        detail = c.get(reverse("final_year_projects:correction_detail", args=[req.pk]))
        self.assertContains(detail, "FYP Spring 2026")
        self.assertContains(detail, "Advanced Diploma")
        self.assertContains(detail, "Back to proposals")
        self.assertContains(detail, "Back to proposal detail")
        self.assertContains(detail, "Back to manage students")
        self.assertNotContains(detail, "Muscat · S2 2025-26")


@override_settings(**_H3_FLAGS)
class FYPStudentCorrectionLPCApplyH3DTests(FYPStudentGroupCorrectionH3ATests):
    def _create_requested_correction(self):
        existing = FYPProposalStudent.objects.filter(proposal=self.proposal).order_by("pk").first()
        return correction_services.create_student_correction_request_with_items(
            proposal=self.proposal,
            user=self.sup,
            reason="H3D correction.",
            items=[
                {
                    "operation": "add",
                    "proposed_student_id": "H3D-2",
                    "proposed_student_name": "Student Two",
                },
                {
                    "operation": "update",
                    "existing_student": existing,
                    "proposed_student_id": "H3D-1A",
                    "proposed_student_name": "Student One Updated",
                },
            ],
        )

    def test_lpc_detail_shows_accept_reject_return_actions(self):
        req = self._create_requested_correction()
        c = Client()
        c.force_login(self.coord)
        detail = c.get(reverse("final_year_projects:correction_detail", args=[req.pk]))
        self.assertContains(detail, "Accept and apply")
        self.assertContains(detail, "Reject")
        self.assertContains(detail, "Return for clarification")
        self.assertContains(
            detail,
            "Review the requested student group changes. Accepted changes are applied to the workspace immediately.",
        )

    def test_lpc_detail_hides_recommend_actions(self):
        req = self._create_requested_correction()
        c = Client()
        c.force_login(self.coord)
        detail = c.get(reverse("final_year_projects:correction_detail", args=[req.pk]))
        self.assertNotContains(detail, ">Recommend<")
        self.assertNotContains(detail, "Not recommend")

    def test_accept_and_apply_applies_all_items_and_syncs_workspace(self):
        req = self._create_requested_correction()
        correction_services.level_review_correction_request(
            request_obj=req, user=self.coord, action="accept_and_apply", notes="OK"
        )
        req.refresh_from_db()
        self.assertEqual(req.status, FYPCorrectionRequestStatus.LPC_APPROVED_APPLIED)
        self.assertTrue(
            FYPProposalStudent.objects.filter(proposal=self.proposal, student_id="H3D-2").exists()
        )
        self.assertTrue(
            FYPProposalStudent.objects.filter(proposal=self.proposal, student_id="H3D-1A").exists()
        )
        ws = FYPProjectWorkspace.objects.get(proposal=self.proposal)
        self.assertEqual(ws.student_count, 2)

    def test_accept_completes_lpc_task_and_creates_no_apply_task(self):
        req = self._create_requested_correction()
        correction_services.level_review_correction_request(
            request_obj=req, user=self.coord, action="accept_and_apply", notes="OK"
        )
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_STUDENT_CORRECTION_LPC_REVIEW,
                payload__fyp_correction_request_id=req.pk,
                status="TODO",
            ).exists()
        )
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_STUDENT_CORRECTION_APPLY,
                payload__fyp_correction_request_id=req.pk,
            ).exists()
        )

    def test_reject_completes_lpc_task_without_changes(self):
        before_count = FYPProposalStudent.objects.filter(proposal=self.proposal).count()
        req = self._create_requested_correction()
        correction_services.level_review_correction_request(
            request_obj=req, user=self.coord, action="reject", notes="No"
        )
        req.refresh_from_db()
        self.assertEqual(req.status, FYPCorrectionRequestStatus.LPC_REJECTED)
        self.assertEqual(
            FYPProposalStudent.objects.filter(proposal=self.proposal).count(), before_count
        )
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_STUDENT_CORRECTION_LPC_REVIEW,
                payload__fyp_correction_request_id=req.pk,
                status="TODO",
            ).exists()
        )

    def test_return_and_resubmit(self):
        req = self._create_requested_correction()
        correction_services.level_review_correction_request(
            request_obj=req, user=self.coord, action="return", notes="Need detail"
        )
        req.refresh_from_db()
        self.assertEqual(req.status, FYPCorrectionRequestStatus.RETURNED)
        self.assertEqual(FYPProposalStudent.objects.filter(proposal=self.proposal).count(), 1)
        correction_services.resubmit_correction_request(
            request_obj=req, user=self.sup, reason="Updated reason."
        )
        req.refresh_from_db()
        self.assertEqual(req.status, FYPCorrectionRequestStatus.REQUESTED)
        self.assertTrue(
            Task.objects.filter(
                task_type=TASK_STUDENT_CORRECTION_LPC_REVIEW,
                payload__fyp_correction_request_id=req.pk,
                status="TODO",
            ).exists()
        )

    def test_wrong_level_lpc_cannot_review(self):
        from apps.accounts.models import Role

        role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        coord_d = User.objects.create_user("h3d_coord_d", "h3d_coord_d@test.edu", "pass")
        _staff(
            coord_d,
            unit=EECE_UNIT,
            spec="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            role=role_lec,
        )
        FYPTemplateProjectCoordinator.objects.create(
            template=self.tpl,
            level=ProjectCoordinatorLevel.DIPLOMA,
            user=coord_d,
        )
        req = self._create_requested_correction()
        self.assertFalse(fyp_perm.user_may_review_fyp_correction_at_level(coord_d, req))
        with self.assertRaises(ValueError):
            correction_services.level_review_correction_request(
                request_obj=req, user=coord_d, action="accept_and_apply"
            )

    def test_pc_cannot_accept_requested_student_correction(self):
        req = self._create_requested_correction()
        with self.assertRaises(ValueError):
            correction_services.apply_correction_request(request_obj=req, user=self.pc)
        c = Client()
        c.force_login(self.pc)
        detail = c.get(reverse("final_year_projects:correction_detail", args=[req.pk]))
        self.assertNotContains(detail, "Accept and apply")

    def test_pc_dashboard_no_apply_task_for_new_student_correction(self):
        req = self._create_requested_correction()
        correction_services.level_review_correction_request(
            request_obj=req, user=self.coord, action="accept_and_apply", notes="OK"
        )
        self.assertFalse(
            Task.objects.filter(
                task_type=TASK_STUDENT_CORRECTION_APPLY,
                payload__fyp_correction_request_id=req.pk,
            ).exists()
        )

    def test_legacy_level_recommended_remains_pc_applicable(self):
        existing = FYPProposalStudent.objects.get(proposal=self.proposal)
        req = FYPCorrectionRequest.objects.create(
            template=self.tpl,
            proposal=self.proposal,
            student=existing,
            requested_by=self.sup,
            request_type="STUDENT_CORRECTION",
            level=self.proposal.assignment.level,
            current_snapshot=correction_services.build_proposal_student_snapshot(self.proposal),
            requested_change={},
            reason="Legacy pending apply",
            status=FYPCorrectionRequestStatus.LEVEL_RECOMMENDED,
            level_reviewed_by=self.coord,
        )
        FYPCorrectionRequestItem.objects.create(
            correction_request=req,
            operation=FYPCorrectionRequestItemOperation.UPDATE,
            existing_student=existing,
            proposed_student_id="H3D-LEG",
            proposed_student_name="Legacy Updated",
            sort_order=0,
        )
        correction_services.apply_correction_request(request_obj=req, user=self.pc)
        existing.refresh_from_db()
        self.assertEqual(existing.student_id, "H3D-LEG")
        self.assertEqual(req.status, FYPCorrectionRequestStatus.PC_APPROVED_APPLIED)

    def test_audit_records_lpc_accept_and_reject(self):
        req = self._create_requested_correction()
        correction_services.level_review_correction_request(
            request_obj=req, user=self.coord, action="accept_and_apply", notes="OK"
        )
        log = AuditLog.objects.get(
            action="FYP_CORRECTION_LPC_APPROVED_APPLIED",
            entity_id=str(req.pk),
        )
        self.assertEqual(log.actor_id, self.coord.pk)
        self.assertEqual(log.after.get("correction_request_id"), req.pk)
        self.assertEqual(log.after.get("actor_id"), self.coord.pk)

        req2 = correction_services.create_student_correction_request_with_items(
            proposal=self.proposal,
            user=self.sup,
            reason="H3D reject audit.",
            items=[
                {
                    "operation": "add",
                    "proposed_student_id": "H3D-R",
                    "proposed_student_name": "Reject Student",
                }
            ],
        )
        correction_services.level_review_correction_request(
            request_obj=req2, user=self.coord, action="reject", notes="No"
        )
        log2 = AuditLog.objects.get(
            action="FYP_CORRECTION_LPC_REJECTED",
            entity_id=str(req2.pk),
        )
        self.assertEqual(log2.actor_id, self.coord.pk)
        self.assertEqual(log2.after.get("correction_request_id"), req2.pk)

    def test_h3c_task_display_remains_green(self):
        req, task = FYPStudentCorrectionTaskDashboardH3CTests._create_lpc_review_task(self)
        from apps.dashboard.views import _workflow_task_dashboard_item

        item = _workflow_task_dashboard_item(task)
        self.assertEqual(item["fyp_object_label"], "Smart E-Cart Using Arduino and RFID")
        self.assertIn("Proposal Supervisor", item["fyp_requester_line"])
        corr_url = reverse("final_year_projects:correction_detail", args=[req.pk])
        c = Client()
        c.force_login(self.coord)
        self.assertContains(c.get(reverse("dashboard_home")), corr_url)
