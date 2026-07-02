from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan
from apps.ejada.workflow_tasks import TASK_TYPE_EJADA_STAFF_CONFIRM, WORKFLOW_TYPE_EJADA
from apps.workflows.models import Task, WorkflowInstance

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase1DTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada1d_hou", email="ejada1d_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada1d_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada1d_lec", email="ejada1d_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer Two",
            email="ejada1d_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.user_other = User.objects.create_user(
            username="ejada1d_other", email="ejada1d_other@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_other,
            name="Other Lecturer",
            email="ejada1d_other@example.com",
            role=cls.role_lecturer,
            unit="Electrical Engineering",
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 1D cycle",
            academic_year="2025-26",
            semester="Fall 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=cls.user_hou,
        )

        hou_client = Client()
        hou_client.force_login(cls.user_hou)
        hou_client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cls.cycle.pk}))

        cls.cycle.refresh_from_db()
        cls.plan = EjadaStaffPlan.objects.get(
            cycle=cls.cycle, staff_profile__designation="Lecturer"
        )

    def test_issue_creates_one_confirmation_task_per_staff_plan(self):
        self.assertEqual(self.cycle.workflow.workflow_type, WORKFLOW_TYPE_EJADA)
        tasks = Task.objects.filter(
            workflow=self.cycle.workflow,
            task_type=TASK_TYPE_EJADA_STAFF_CONFIRM,
        )
        plans_with_users = EjadaStaffPlan.objects.filter(cycle=self.cycle).count()
        self.assertEqual(tasks.count(), plans_with_users)
        lecturer_task = tasks.get(assigned_to=self.user_lecturer)
        self.assertEqual(lecturer_task.payload.get("staff_plan_id"), self.plan.pk)
        self.assertEqual(lecturer_task.payload.get("ejada_cycle_id"), self.cycle.pk)
        self.assertEqual(self.plan.confirmation_task_id, lecturer_task.pk)

    def test_reissue_does_not_duplicate_tasks(self):
        client = Client()
        client.force_login(self.user_hou)
        before = Task.objects.filter(
            workflow=self.cycle.workflow,
            task_type=TASK_TYPE_EJADA_STAFF_CONFIRM,
        ).count()
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle.pk}))
        after = Task.objects.filter(
            workflow=self.cycle.workflow,
            task_type=TASK_TYPE_EJADA_STAFF_CONFIRM,
        ).count()
        self.assertEqual(before, after)

    def test_staff_confirmation_completes_related_task(self):
        optional = list(
            EjadaKeyResult.objects.filter(
                objective__staff_plan=self.plan,
                contributes_to_optional_pool=True,
            ).order_by("sort_order", "pk")
        )
        task = self.plan.confirmation_task
        self.assertEqual(task.status, "TODO")

        client = Client()
        client.force_login(self.user_lecturer)
        client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": self.plan.pk}),
            {"selected_kr": [optional[0].pk, optional[1].pk]},
        )

        task.refresh_from_db()
        self.assertEqual(task.status, "DONE")
        self.assertIsNotNone(task.completed_at)

    def test_task_deep_link_routes_to_staff_workspace(self):
        task = self.plan.confirmation_task
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("task_detail", kwargs={"task_id": task.pk}))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))

    def test_unrelated_staff_cannot_open_another_task_workspace(self):
        task = self.plan.confirmation_task
        client = Client()
        client.force_login(self.user_other)
        resp = client.get(reverse("task_detail", kwargs={"task_id": task.pk}))
        self.assertNotEqual(resp.status_code, 302)
        resp_plan = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp_plan.status_code, 403)

    def test_ejada_task_appears_in_my_tasks_for_assigned_staff(self):
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("dashboard_home"))
        self.assertContains(resp, "Confirm Ejada objectives")
        self.assertContains(resp, "Review your cycle objectives and confirm your selected optional activities.")
        self.assertContains(resp, reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))

    def test_hou_sees_issued_workflow_in_tasks_i_issued(self):
        client = Client()
        client.force_login(self.user_hou)
        resp = client.get(reverse("dashboard_home"))
        self.assertContains(resp, "Tasks I Issued")
        self.assertContains(resp, "Ejada")

    def test_confirmed_plan_does_not_get_new_confirmation_task(self):
        optional = list(
            EjadaKeyResult.objects.filter(
                objective__staff_plan=self.plan,
                contributes_to_optional_pool=True,
            ).order_by("sort_order", "pk")
        )
        client = Client()
        client.force_login(self.user_lecturer)
        client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": self.plan.pk}),
            {"selected_kr": [optional[0].pk, optional[1].pk]},
        )
        self.plan.refresh_from_db()
        from apps.ejada.workflow_tasks import create_confirmation_task_for_plan

        task = create_confirmation_task_for_plan(plan=self.plan, workflow=self.cycle.workflow)
        self.assertIsNone(task)
