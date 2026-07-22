"""FYP Phase C6A.1 — Assessment Task Plan UPC ownership and readiness."""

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
from apps.workflows.models import Task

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
class FYPAssessmentTaskPlanC6A1Tests(TestCase):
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
        cls.pc = User.objects.create_user("c6a1_pc", "c6a1_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6a1_upc", "c6a1_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6a1_coord", "c6a1_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6a1_sup", "c6a1_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6a1_hou", "c6a1_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6a1_upc_s", "c6a1_upc_s@test.edu", "pass")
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

    def test_starter_tasks_include_descriptions(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        logbook = plan.items.get(title="Project Logbook")
        self.assertIn("supervisor feedback", logbook.description.lower())

    def test_upc_can_remove_starter_task_in_draft(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        item = plan.items.get(title="Project Logbook")
        plan_services.remove_assessment_plan_item(item=item, user=self.upc)
        self.assertFalse(plan.items.filter(title="Project Logbook").exists())

    def test_pc_cannot_edit_add_remove_or_submit(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        item = plan.items.first()
        with self.assertRaises(ValueError):
            plan_services.update_assessment_plan_item(item=item, user=self.pc, title="Blocked")
        with self.assertRaises(ValueError):
            plan_services.add_assessment_plan_item(
                plan=plan,
                user=self.pc,
                task_type=FYPAssessmentTaskType.OTHER,
                title="Blocked task",
                description="Blocked",
                weight=Decimal("10"),
                due_date=date.today(),
            )
        with self.assertRaises(ValueError):
            plan_services.remove_assessment_plan_item(item=item, user=self.pc)
        _complete_plan_for_submit(plan, self.upc)
        with self.assertRaises(ValueError):
            plan_services.confirm_assessment_plan(plan=plan, user=self.pc)

    def test_level_pc_cannot_edit_or_submit(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        with self.assertRaises(ValueError):
            plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.coord)

    def test_readiness_blocks_confirm_without_due_dates(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        readiness = plan_services.build_plan_readiness(plan)
        self.assertFalse(readiness["is_ready"])
        self.assertTrue(any("Due date" in issue or "Due dates" in issue for issue in readiness["issues"]))
        with self.assertRaises(ValueError):
            plan_services.confirm_assessment_plan(plan=plan, user=self.upc)

    def test_readiness_requires_total_weight_100(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        for item in plan.items.all():
            plan_services.update_assessment_plan_item(
                item=item,
                user=self.upc,
                description=item.description,
                weight=Decimal("10"),
                due_date=date.today() + timedelta(days=10),
            )
        readiness = plan_services.build_plan_readiness(plan)
        self.assertFalse(readiness["is_ready"])
        self.assertTrue(any("Current total" in issue for issue in readiness["issues"]))

    def test_ready_plan_can_be_confirmed_by_upc(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _confirm_ready_plan(plan, self.upc)
        plan.refresh_from_db()
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.APPROVED)
        self.assertEqual(plan_services.assessment_plan_status_label(plan), "Confirmed")
        self.assertFalse(
            Task.objects.filter(
                task_type="FYP_ASSESSMENT_PLAN_REVIEW",
                status__in=("TODO", "DOING"),
            ).exists()
        )

    def test_hou_cannot_edit_task_structure_on_confirmed_plan(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _confirm_ready_plan(plan, self.upc)
        item = plan.items.first()
        with self.assertRaises(ValueError):
            plan_services.update_assessment_plan_item(item=item, user=self.hou, title="HoU edit")

    def test_ui_table_columns_and_no_required_checkbox(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._plan_url())
        self.assertContains(r, "Description")
        self.assertContains(r, "Weight (%)")
        self.assertContains(r, "Actions")
        self.assertNotContains(r, "<th>Required</th>")
        self.assertNotContains(r, "<th>Type</th>")
        self.assertNotContains(r, "Required task")

    def test_pc_ui_read_only_without_edit_controls(self):
        plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._plan_url())
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Add assessment task")
        self.assertNotContains(r, "Confirm and apply assessment plan")

    def test_readiness_messages_on_page(self):
        plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._plan_url())
        self.assertContains(r, "Plan readiness: Incomplete")

    def test_confirmed_plan_starter_tasks_not_removable(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _confirm_ready_plan(plan, self.upc)
        item = plan.items.first()
        with self.assertRaises(ValueError):
            plan_services.remove_assessment_plan_item(item=item, user=self.upc)

    def test_cross_branch_denied(self):
        c = Client()
        c.force_login(self.upc_s)
        r = c.get(self._plan_url())
        self.assertEqual(r.status_code, 403)

    def test_returned_plan_can_be_edited_and_confirmed_by_upc(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        plan.status = FYPAssessmentTaskPlanStatus.RETURNED
        plan.save(update_fields=["status", "updated_at"])
        _confirm_ready_plan(plan, self.upc)
        plan.refresh_from_db()
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.APPROVED)

    def test_upc_can_edit_submitted_plan_items(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        plan.status = FYPAssessmentTaskPlanStatus.SUBMITTED
        plan.save(update_fields=["status", "updated_at"])
        item = plan.items.get(title="Project Logbook")
        plan_services.remove_assessment_plan_item(item=item, user=self.upc)
        plan.refresh_from_db()
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.SUBMITTED)
        self.assertFalse(plan.items.filter(title="Project Logbook").exists())

    def test_submitted_plan_guidance_mentions_edit_before_confirm(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        plan.status = FYPAssessmentTaskPlanStatus.SUBMITTED
        plan.save(update_fields=["status", "updated_at"])
        guidance = plan_services.assessment_plan_status_guidance(plan)
        self.assertIn("edit", guidance.lower())
        self.assertIn("confirm", guidance.lower())
