"""FYP Phase C6A.2 — CE starter weights, backfill, compact readiness UI."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.final_year_projects import assessment_plan_services as plan_services
from apps.final_year_projects.models import (
    FYPAssessmentTaskPlan,
    FYPAssessmentTaskPlanItem,
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPTemplate,
    FYPTemplateProjectCoordinator,
    ProjectCoordinatorLevel,
)

EECE_UNIT = "Electrical, Electronics & Computer Engineering"
FYP_FLAGS = {
    "FYP_ENABLE_SUPERVISOR_PROPOSALS": True,
    "FYP_ENABLE_HOU_APPROVAL": True,
    "FYP_ENABLE_STUDENT_ASSIGNMENT": True,
}

STARTER_WEIGHTS = {
    "Project Logbook": Decimal("5"),
    "Supervisor Assessment": Decimal("40"),
    "Interim Presentation": Decimal("10"),
    "Final Presentation / Poster": Decimal("30"),
    "Report Review": Decimal("15"),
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
    for idx, item in enumerate(items):
        plan_services.update_assessment_plan_item(
            item=item,
            user=user,
            due_date=date.today() + timedelta(days=20 + idx),
        )


def _confirm_ready_plan(plan, user):
    _complete_plan_for_submit(plan, user)
    plan_services.confirm_assessment_plan(plan=plan, user=user)


@override_settings(**FYP_FLAGS)
class FYPAssessmentTaskPlanC6A2Tests(TestCase):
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
        cls.pc = User.objects.create_user("c6a2_pc", "c6a2_pc@test.edu", "pass")
        cls.upc = User.objects.create_user("c6a2_upc", "c6a2_upc@test.edu", "pass")
        cls.coord = User.objects.create_user("c6a2_coord", "c6a2_coord@test.edu", "pass")
        cls.sup = User.objects.create_user("c6a2_sup", "c6a2_sup@test.edu", "pass")
        cls.hou = User.objects.create_user("c6a2_hou", "c6a2_hou@test.edu", "pass")
        cls.upc_s = User.objects.create_user("c6a2_upc_s", "c6a2_upc_s@test.edu", "pass")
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

    def test_starter_default_weights(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        for title, expected in STARTER_WEIGHTS.items():
            item = plan.items.get(title=title)
            self.assertEqual(item.weight, expected)
        self.assertEqual(plan_services.total_plan_weight(plan), Decimal("100"))

    def test_starter_descriptions_seeded_and_due_dates_blank(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        logbook = plan.items.get(title="Project Logbook")
        self.assertIn("supervisor feedback", logbook.description.lower())
        self.assertIsNone(logbook.due_date)
        self.assertEqual(plan.items.filter(due_date__isnull=True).count(), 5)

    def test_upc_can_edit_starter_description_and_weight(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        item = plan.items.get(title="Project Logbook")
        plan_services.update_assessment_plan_item(
            item=item,
            user=self.upc,
            description="Custom logbook guidance.",
            weight=Decimal("7"),
        )
        item.refresh_from_db()
        self.assertEqual(item.description, "Custom logbook guidance.")
        self.assertEqual(item.weight, Decimal("7"))

    def test_upc_can_remove_starter_task_in_draft(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        item = plan.items.get(title="Project Logbook")
        plan_services.remove_assessment_plan_item(item=item, user=self.upc)
        self.assertFalse(plan.items.filter(title="Project Logbook").exists())

    def test_backfill_fills_blank_starter_description(self):
        plan = FYPAssessmentTaskPlan.objects.create(
            template=self.tpl,
            unit_cycle=self.cycle,
            status=FYPAssessmentTaskPlanStatus.DRAFT,
            prepared_by=self.upc,
        )
        item = FYPAssessmentTaskPlanItem.objects.create(
            plan=plan,
            task_type=FYPAssessmentTaskType.LOGBOOK,
            title="Project Logbook",
            description="",
            weight=Decimal("5"),
            sort_order=0,
        )
        plan_services.populate_missing_starter_task_defaults(plan)
        item.refresh_from_db()
        self.assertIn("supervisor feedback", item.description.lower())

    def test_backfill_fills_blank_starter_weight(self):
        plan = FYPAssessmentTaskPlan.objects.create(
            template=self.tpl,
            unit_cycle=self.cycle,
            status=FYPAssessmentTaskPlanStatus.DRAFT,
            prepared_by=self.upc,
        )
        item = FYPAssessmentTaskPlanItem.objects.create(
            plan=plan,
            task_type=FYPAssessmentTaskType.SUPERVISOR_ASSESSMENT,
            title="Supervisor Assessment",
            description=(
                "Continuous supervisor evaluation of project progress, contribution, "
                "professionalism, and deliverables."
            ),
            weight=None,
            sort_order=0,
        )
        plan_services.populate_missing_starter_task_defaults(plan)
        item.refresh_from_db()
        self.assertEqual(item.weight, Decimal("40"))

    def test_backfill_does_not_overwrite_custom_description(self):
        plan = FYPAssessmentTaskPlan.objects.create(
            template=self.tpl,
            unit_cycle=self.cycle,
            status=FYPAssessmentTaskPlanStatus.DRAFT,
            prepared_by=self.upc,
        )
        item = FYPAssessmentTaskPlanItem.objects.create(
            plan=plan,
            task_type=FYPAssessmentTaskType.LOGBOOK,
            title="Project Logbook",
            description="Custom only for this unit.",
            weight=Decimal("5"),
            sort_order=0,
        )
        plan_services.populate_missing_starter_task_defaults(plan)
        item.refresh_from_db()
        self.assertEqual(item.description, "Custom only for this unit.")

    def test_backfill_does_not_overwrite_custom_weight(self):
        plan = FYPAssessmentTaskPlan.objects.create(
            template=self.tpl,
            unit_cycle=self.cycle,
            status=FYPAssessmentTaskPlanStatus.DRAFT,
            prepared_by=self.upc,
        )
        item = FYPAssessmentTaskPlanItem.objects.create(
            plan=plan,
            task_type=FYPAssessmentTaskType.REPORT_REVIEW,
            title="Report Review",
            description=(
                "Review of the final written report against structure, technical quality, "
                "and completion expectations."
            ),
            weight=Decimal("12"),
            sort_order=0,
        )
        plan_services.populate_missing_starter_task_defaults(plan)
        item.refresh_from_db()
        self.assertEqual(item.weight, Decimal("12"))

    def test_backfill_skips_submitted_and_approved_plans(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        item = plan.items.get(title="Project Logbook")
        item.description = ""
        item.weight = None
        item.save(update_fields=["description", "weight"])
        plan.status = FYPAssessmentTaskPlanStatus.SUBMITTED
        plan.save(update_fields=["status"])
        plan_services.populate_missing_starter_task_defaults(plan)
        item.refresh_from_db()
        self.assertEqual(item.description, "")
        self.assertIsNone(item.weight)

        plan.status = FYPAssessmentTaskPlanStatus.APPROVED
        plan.save(update_fields=["status"])
        plan_services.populate_missing_starter_task_defaults(plan)
        item.refresh_from_db()
        self.assertEqual(item.description, "")
        self.assertIsNone(item.weight)

    def test_new_starter_plan_readiness_shows_due_dates_only(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        readiness = plan_services.build_plan_readiness(plan)
        self.assertFalse(readiness["is_ready"])
        self.assertFalse(any("Descriptions are required" in issue for issue in readiness["issues"]))
        self.assertFalse(any("Weights are required" in issue for issue in readiness["issues"]))
        self.assertTrue(any("Due dates are required" in issue for issue in readiness["issues"]))

    def test_ready_after_due_dates_with_starter_weights(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _complete_plan_for_submit(plan, self.upc)
        readiness = plan_services.build_plan_readiness(plan)
        self.assertTrue(readiness["is_ready"])
        _confirm_ready_plan(plan, self.upc)
        plan.refresh_from_db()
        self.assertEqual(plan.status, FYPAssessmentTaskPlanStatus.APPROVED)
        self.assertEqual(plan_services.assessment_plan_status_label(plan), "Confirmed")

    def test_total_weight_message_includes_current_total(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        for item in plan.items.all():
            plan_services.update_assessment_plan_item(
                item=item,
                user=self.upc,
                due_date=date.today() + timedelta(days=10),
                weight=Decimal("10"),
            )
        readiness = plan_services.build_plan_readiness(plan)
        self.assertFalse(readiness["is_ready"])
        self.assertTrue(
            any("Current total: 50%" in issue for issue in readiness["issues"])
        )

    def test_compact_header_shows_status_and_readiness(self):
        plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        c = Client()
        c.force_login(self.upc)
        r = c.get(self._plan_url())
        self.assertContains(r, "Status:")
        self.assertContains(r, "Plan readiness: Incomplete")
        self.assertNotContains(r, "<h2>Plan status</h2>")

    def test_pc_remains_view_only(self):
        plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        c = Client()
        c.force_login(self.pc)
        r = c.get(self._plan_url())
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Add assessment task")
        self.assertNotContains(r, "Confirm and apply assessment plan")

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

    def test_workspace_detail_shows_confirmed_items_only(self):
        plan = plan_services.ensure_assessment_plan_draft(template=self.tpl, user=self.upc)
        _confirm_ready_plan(plan, self.upc)
        plan.refresh_from_db()

        plan_approved = plan.status == FYPAssessmentTaskPlanStatus.APPROVED
        approved_items = list(plan.items.all()) if plan_approved else []
        self.assertTrue(plan_approved)
        self.assertEqual(plan_services.assessment_plan_status_label(plan), "Confirmed")
        self.assertEqual(len(approved_items), 5)
        self.assertIn("Project Logbook", [item.title for item in approved_items])

        plan.status = FYPAssessmentTaskPlanStatus.DRAFT
        plan.save(update_fields=["status"])
        plan_approved = plan.status == FYPAssessmentTaskPlanStatus.APPROVED
        draft_items = list(plan.items.all()) if plan_approved else []
        self.assertFalse(plan_approved)
        self.assertEqual(draft_items, [])
