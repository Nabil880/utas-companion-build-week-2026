from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.workflows.models import Task, WorkflowInstance


User = get_user_model()

FYP_FLAGS = {
    "FYP_ENABLE_SUPERVISOR_PROPOSALS": True,
    "FYP_ENABLE_HOU_APPROVAL": True,
    "FYP_ENABLE_STUDENT_ASSIGNMENT": True,
}


class DashboardIssuedWorkflowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="dashboardowner",
            email="dashboardowner@example.com",
            password="dashboard-pass",
        )
        self.client.login(username="dashboardowner", password="dashboard-pass")

    def test_tasks_i_issued_excludes_workflows_with_only_completed_tasks(self):
        completed_workflow = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={"course_code": "EGCO2210", "semester": "Spring"},
            created_by=self.user,
        )
        Task.objects.create(
            workflow=completed_workflow,
            task_type="CDP_APPROVAL_SIGN",
            title="Approve CDP: EGCO2210",
            status="DONE",
            assigned_to=self.user,
        )

        active_workflow = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={"course_code": "EGCO3120", "semester": "Spring"},
            created_by=self.user,
        )
        Task.objects.create(
            workflow=active_workflow,
            task_type="FINAL_RESULTS_LAB_ENTRY",
            title="Lab marks entry",
            status="TODO",
            assigned_to=self.user,
        )

        response = self.client.get(reverse("dashboard_home"))

        self.assertEqual(response.status_code, 200)
        issued = response.context["issued"]
        self.assertEqual(len(issued), 1)
        self.assertEqual(issued[0].id, active_workflow.id)
        self.assertContains(response, "Course Grade Analysis #", html=False)
        self.assertNotContains(response, "Approve CDP: EGCO2210", html=False)

    @override_settings(**FYP_FLAGS)
    def test_tasks_i_issued_excludes_fyp_template_workflow(self):
        fyp_workflow = WorkflowInstance.objects.create(
            workflow_type="FYP_TEMPLATE",
            status="IN_PROGRESS",
            context={"unit": "EECE", "semester": "S2"},
            created_by=self.user,
        )
        Task.objects.create(
            workflow=fyp_workflow,
            task_type="FYP_ASSESSMENT_PLAN_REVIEW",
            title="Review assessment plan",
            status="TODO",
            assigned_to=self.user,
        )

        cdp_workflow = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={"course_code": "EGCO2210", "semester": "Spring"},
            created_by=self.user,
        )
        Task.objects.create(
            workflow=cdp_workflow,
            task_type="CDP_APPROVAL_SIGN",
            title="Approve CDP: EGCO2210",
            status="TODO",
            assigned_to=self.user,
        )

        response = self.client.get(reverse("dashboard_home"))

        self.assertEqual(response.status_code, 200)
        issued = response.context["issued"]
        self.assertEqual(len(issued), 1)
        self.assertEqual(issued[0].id, cdp_workflow.id)
        self.assertNotContains(response, f"Final Year Projects #{fyp_workflow.id}")
        self.assertContains(response, "CDP: EGCO2210")


class ObservatoryDashboardFeaturedCardTests(TestCase):
    """Dashboard featured Observatory card — layout only; permission gate unchanged."""

    def setUp(self):
        self.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR",
            defaults={"name": "Program Coordinator"},
        )
        self.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER_DASH_OBS",
            defaults={"name": "Lecturer"},
        )
        self.pc = User.objects.create_user("dash_obs_pc", "dash_obs_pc@t.invalid", "pw")
        StaffProfile.objects.create(
            user=self.pc,
            name="PC Dashboard",
            email=self.pc.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization="Computer Engineering",
            role=self.role_pc,
        )
        Course.objects.create(
            code="DASH-OBS-1",
            title="t",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            specialization="Computer Engineering",
            active=True,
        )
        self.lec = User.objects.create_user("dash_obs_lec", "dash_obs_lec@t.invalid", "pw")
        StaffProfile.objects.create(
            user=self.lec,
            name="Lecturer",
            email=self.lec.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            role=self.role_lec,
        )

    def test_observatory_featured_card_for_allowed_user(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "dashboard-observatory-feature", html=False)
        self.assertContains(r, "dashboard-observatory-feature-card", html=False)
        self.assertContains(r, "Where institutional evidence becomes strategic direction.", html=False)
        self.assertContains(r, "Open Observatory", html=True)
        self.assertNotContains(r, "Restricted internal evidence and measurement view.", html=False)
        self.assertContains(r, "CDP Builder", html=True)

    def test_observatory_featured_card_hidden_for_disallowed_user(self):
        c = Client()
        c.force_login(self.lec)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "dashboard-observatory-feature", html=False)
        self.assertNotContains(r, "Open Observatory", html=True)
