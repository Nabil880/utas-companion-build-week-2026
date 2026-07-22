"""FYP Phase C6A — Assessment Task Plan shell (UPC confirm / UPC-CONFIRM-H1)."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import assessment_plan_services as plan_services
from apps.final_year_projects.models import (
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    ProjectCoordinatorLevel,
)
from apps.workflows.models import AuditLog, Task

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
FYP_FLAGS = {
    "FYP_ENABLE_SUPERVISOR_PROPOSALS": True,
    "FYP_ENABLE_HOU_APPROVAL": True,
    "FYP_ENABLE_STUDENT_ASSIGNMENT": True,
}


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


def _complete_plan_for_submit(plan, user):
    items = list(plan.items.order_by("sort_order", "pk"))
    total = plan_services.total_plan_weight(plan)
    if total == Decimal("100") and all((item.description or "").strip() for item in items):
        for idx, item in enumerate(items):
            plan_services.update_assessment_plan_item(
                item=item,
                user=user,
                due_date=date.today() + timedelta(days=20 + idx),
            )
        return
    weights = [Decimal("20")] * len(items)
    if weights:
        weights[-1] = Decimal("100") - sum(weights[:-1])
    for idx, item in enumerate(items):
        plan_services.update_assessment_plan_item(
            item=item,
            user=user,
            description=(item.description or "").strip() or "Configured task description.",
            weight=weights[idx] if item.weight is None else weights[idx],
            due_date=date.today() + timedelta(days=20 + idx),
        )


def _confirm_ready_plan(plan, user):
    _complete_plan_for_submit(plan, user)
    plan_services.confirm_assessment_plan(plan=plan, user=user)


@override_settings(**FYP_FLAGS)
class FYPAssessmentTaskPlanC6ATests(TestCase):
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
        cls.pc = User.objects.create_user("c6a_plan_pc", "c6a_plan_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6a_plan_upc", "c6a_plan_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6a_plan_coord", "c6a_plan_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6a_plan_sup", "c6a_plan_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6a_plan_hou", "c6a_plan_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6a_plan_upc_s", "c6a_plan_upc_s@test.edu", "pass")
        unit = EECE_UNIT
        for u, role in (
            (cls.pc, cls.role_pc),
            (cls.upc, cls.role_upc),
            (cls.coord, cls.role_lec),
            (cls.sup, cls.role_lec),
            (cls.hou, cls.role_hou),
        ):
            _staff(u, unit=unit, spec="Computer Engineering", branch=UtasBranch.MUSCAT, role=role)
        _staff(
            cls.upc_s,
            unit=unit,
            spec="Computer Engineering",
            branch=UtasBranch.SOHAR,
            role=cls.role_upc,
        )
        cls.tpl = FYPTemplate.objects.create(
            unit=unit,
            branch=UtasBranch.MUSCAT,
            specialization="Computer Engineering",
            academic_year="2026-27",
            semester="S1",
            proposal_deadline=date.today() + timedelta(days=30),
            created_by=cls.pc,
            status=FYPTemplate.STATUS_OPEN,
        )
        cls.tpl.refresh_from_db()
        cls.cycle = cls.tpl.unit_cycle
        FYPTemplateProjectCoordinator.objects.create(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            user=cls.coord,
        )
        from apps.final_year_projects import services as fyp_services

        fyp_services.assign_supervisor(
            template=cls.tpl,
            level=ProjectCoordinatorLevel.BTECH_B,
            supervisor=cls.sup,
            assigned_by=cls.pc,
        )

    def _plan_url(self):
        return reverse(
            "final_year_projects:assessment_task_plan",
            args=[self.cycle.pk, self.tpl.pk],
        )

    def test_upc_can_create_draft_plan_with_default_items(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.DRAFT)
        self.assertEqual(plan_services.assessment_plan_status_label(plan), "In preparation")
        titles = list(plan.items.values_list("title", flat=True))
        self.assertIn("Project Logbook", titles)
        self.assertIn("Report Review", titles)
        self.assertEqual(len(titles), 5)

    def test_upc_can_edit_draft_plan_items(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        item = plan.items.first()
        plan_services.update_assessment_plan_item(
            item=item,
            user=self.upc,
            title="Updated Logbook Task",
        )
        item.refresh_from_db()
        self.assertEqual(item.title, "Updated Logbook Task")

    def test_upc_can_confirm_ready_plan(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _confirm_ready_plan(plan, self.upc)
        plan.refresh_from_db()
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.APPROVED)
        self.assertEqual(plan_services.assessment_plan_status_label(plan), "Confirmed")
        self.assertTrue(
            AuditLog.objects.filter(
                action="FYP_ASSESSMENT_PLAN_CONFIRMED", entity_id=str(plan.pk)
            ).exists()
        )

    def test_confirm_creates_no_hou_review_task(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _confirm_ready_plan(plan, self.upc)
        self.assertFalse(
            Task.objects.filter(
                task_type="FYP_ASSESSMENT_PLAN_REVIEW",
                status__in=("TODO", "DOING"),
            ).exists()
        )

    def test_legacy_submitted_plan_can_be_confirmed_by_upc(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        plan.status = FYPAssessmentTaskPlanStatus.SUBMITTED
        plan.save(update_fields=["status", "updated_at"])
        plan_services.confirm_assessment_plan(plan=plan, user=self.upc)
        plan.refresh_from_db()
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.APPROVED)
        self.assertEqual(plan_services.assessment_plan_status_label(plan), "Confirmed")

    def test_stale_hou_review_tasks_completed_on_confirm(self):
        from apps.final_year_projects.tasks import ensure_workflow_for_template

        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        wf = ensure_workflow_for_template(self.tpl, self.tpl.created_by)
        Task.objects.create(
            workflow=wf,
            task_type="FYP_ASSESSMENT_PLAN_REVIEW",
            title="Stale review",
            status="TODO",
            assigned_to=self.hou,
            payload={"fyp_template_id": self.tpl.pk},
        )
        plan_services.confirm_assessment_plan(plan=plan, user=self.upc)
        self.assertFalse(
            Task.objects.filter(
                task_type="FYP_ASSESSMENT_PLAN_REVIEW",
                payload__fyp_template_id=self.tpl.pk,
                status__in=("TODO", "DOING"),
            ).exists()
        )

    def test_legacy_hou_return_service_still_works_for_old_submitted_rows(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        plan.status = FYPAssessmentTaskPlanStatus.SUBMITTED
        plan.save(update_fields=["status", "updated_at"])
        plan_services.return_assessment_plan(
            plan=plan, user=self.hou, remarks="Add interim presentation due dates."
        )
        plan.refresh_from_db()
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.RETURNED)

    def test_supervisor_cannot_edit_or_confirm(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        with self.assertRaises(ValueError):
            plan_services.confirm_assessment_plan(plan=plan, user=self.sup)
        with self.assertRaises(ValueError):
            plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.sup)

    def test_level_pc_cannot_confirm(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        with self.assertRaises(ValueError):
            plan_services.confirm_assessment_plan(plan=plan, user=self.coord)

    def test_returned_plan_can_be_confirmed_after_edit(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        plan.status = FYPAssessmentTaskPlanStatus.RETURNED
        plan.save(update_fields=["status", "updated_at"])
        _confirm_ready_plan(plan, self.upc)
        plan.refresh_from_db()
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.APPROVED)

    def test_upc_confirm_ui_shows_confirm_not_submit(self):
        plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._plan_url())
        self.assertContains(r, "Confirm and apply assessment plan")
        self.assertNotContains(r, "Submit to Head of Unit")
        self.assertNotContains(r, "Head of Unit")

    def test_hou_read_only_without_review_actions(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _confirm_ready_plan(plan, self.upc)
        c = Client()
        c.force_login(self.hou)
        r = c.get(self._plan_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Confirmed")
        self.assertNotContains(r, "Approve plan")
        self.assertNotContains(r, "Return plan")
        self.assertNotContains(r, "Confirm and apply assessment plan")

    def test_hou_cycle_has_no_assessment_plan_card(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("final_year_projects:cycle_detail", args=[self.cycle.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Prepare and confirm assessment task plans")

    def test_dashboard_shows_assessment_plan_status(self):
        plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        c = Client()
        c.force_login(self.upc)
        cycle_url = reverse("final_year_projects:cycle_detail", args=[self.cycle.pk])
        r = c.get(cycle_url)
        self.assertContains(r, "Assessment Task Plan")
        self.assertContains(r, "Prepare and confirm assessment task plans")
        r = c.get(self._plan_url())
        self.assertContains(r, "In preparation")

    def test_plan_page_shows_return_remarks(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        plan.status = FYPAssessmentTaskPlanStatus.RETURNED
        plan.return_remarks = "Please clarify weights."
        plan.save(update_fields=["status", "return_remarks", "updated_at"])
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._plan_url())
        self.assertContains(r, "Return remarks")
        self.assertContains(r, "Please clarify weights.")

    def test_cross_branch_denied(self):
        c = Client()
        c.force_login(self.upc_s)
        r = c.get(self._plan_url())
        self.assertEqual(r.status_code, 403)

    def test_cross_branch_upc_cannot_confirm(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        with self.assertRaises(ValueError):
            plan_services.confirm_assessment_plan(plan=plan, user=self.upc_s)

    def test_supervisor_read_only_plan_view(self):
        plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        c = Client()
        c.force_login(self.sup)
        r = c.get(self._plan_url())
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Confirm and apply assessment plan")

    def test_add_custom_item_via_service(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        plan_services.add_assessment_plan_item(
            plan=plan,
            user=self.upc,
            task_type=FYPAssessmentTaskType.OTHER,
            title="Peer review checkpoint",
            description="Peer checkpoint before final submission.",
            weight=Decimal("5"),
            due_date=date.today() + timedelta(days=40),
        )
        self.assertTrue(plan.items.filter(title="Peer review checkpoint").exists())

    def _legacy_submitted_plan(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        plan.status = FYPAssessmentTaskPlanStatus.SUBMITTED
        plan.save(update_fields=["status", "updated_at"])
        return plan

    def test_upc_can_edit_legacy_submitted_plan_via_service(self):
        plan = self._legacy_submitted_plan()
        item = plan.items.first()
        plan_services.update_assessment_plan_item(
            item=item,
            user=self.upc,
            title="Updated while awaiting confirmation",
        )
        item.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(item.title, "Updated while awaiting confirmation")
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.SUBMITTED)
        self.assertEqual(plan_services.assessment_plan_status_label(plan), "Awaiting confirmation")

    def test_submitted_plan_shows_edit_and_add_controls_to_upc(self):
        self._legacy_submitted_plan()
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._plan_url())
        self.assertContains(r, "Awaiting confirmation")
        self.assertContains(r, "Add assessment task")
        self.assertContains(r, ">Edit</a>")
        self.assertContains(r, "Confirm and apply assessment plan")

    def test_editing_submitted_plan_preserves_awaiting_confirmation_status(self):
        plan = self._legacy_submitted_plan()
        item = plan.items.first()
        plan_services.remove_assessment_plan_item(item=item, user=self.upc)
        plan.refresh_from_db()
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.SUBMITTED)
        self.assertEqual(plan_services.assessment_plan_status_label(plan), "Awaiting confirmation")

    def test_submitted_incomplete_plan_blocks_confirm(self):
        plan = self._legacy_submitted_plan()
        item = plan.items.first()
        plan_services.remove_assessment_plan_item(item=item, user=self.upc)
        with self.assertRaises(ValueError):
            plan_services.confirm_assessment_plan(plan=plan, user=self.upc)
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._plan_url())
        self.assertContains(r, "Plan readiness: Incomplete")
        self.assertContains(r, 'disabled aria-disabled="true"')

    def test_submitted_ready_plan_can_be_confirmed_after_edit(self):
        plan = self._legacy_submitted_plan()
        plan_services.confirm_assessment_plan(plan=plan, user=self.upc)
        plan.refresh_from_db()
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.APPROVED)
        self.assertEqual(plan_services.assessment_plan_status_label(plan), "Confirmed")

    def test_confirmed_plan_read_only_to_upc(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _confirm_ready_plan(plan, self.upc)
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._plan_url())
        self.assertContains(r, "Confirmed")
        self.assertNotContains(r, "Add assessment task")
        self.assertNotContains(r, ">Edit</a>")
        self.assertNotContains(r, "Confirm and apply assessment plan")

    def test_cross_branch_upc_cannot_edit_submitted_plan(self):
        plan = self._legacy_submitted_plan()
        item = plan.items.first()
        with self.assertRaises(ValueError):
            plan_services.update_assessment_plan_item(
                item=item,
                user=self.upc_s,
                title="Blocked",
            )

    def test_dashboard_hides_fyp_issued_workflow_for_upc(self):
        from apps.final_year_projects.tasks import ensure_workflow_for_template

        wf = ensure_workflow_for_template(self.tpl, self.upc)
        Task.objects.create(
            workflow=wf,
            task_type="FYP_ASSESSMENT_PLAN_REVIEW",
            title="Stale HoU review",
            status="DONE",
            assigned_to=self.hou,
            payload={"fyp_template_id": self.tpl.pk},
        )
        Task.objects.create(
            workflow=wf,
            task_type="FYP_SUPERVISOR_PROPOSALS",
            title="Supervisor proposals",
            status="TODO",
            assigned_to=self.sup,
            payload={"fyp_template_id": self.tpl.pk},
        )
        c = Client()
        c.force_login(self.upc)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, f"Final Year Projects #{wf.id}")
        issued = r.context["issued"]
        self.assertFalse(any(w.id == wf.id for w in issued))

    def test_actionable_fyp_tasks_still_surface_on_dashboard(self):
        from apps.final_year_projects.tasks import ensure_workflow_for_template

        wf = ensure_workflow_for_template(self.tpl, self.pc)
        Task.objects.create(
            workflow=wf,
            task_type="FYP_SUPERVISOR_PROPOSALS",
            title="Prepare supervisor proposals",
            status="TODO",
            assigned_to=self.sup,
            payload={"fyp_template_id": self.tpl.pk},
        )
        c = Client()
        c.force_login(self.sup)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Submit FYP proposals")
