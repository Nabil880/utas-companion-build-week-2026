from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.dashboard.audit_scope import _ejada_cycle_audit_visible
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaRoleTemplate, EjadaStaffPlan
from apps.ejada.scope import profile_matches_cycle_scope
from apps.ejada.services import review_services, scoring_services
from apps.ejada.workflow_tasks import create_hou_approval_task_for_plan, resolve_hou_approval_assignee
from apps.workflows.models import AuditLog, Task

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase2ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )

        cls.user_hou_muscat = User.objects.create_user(
            username="ejada2a_hou_muscat", email="ejada2a_hou_muscat@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou_muscat,
            name="HoU Muscat",
            email="ejada2a_hou_muscat@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_hou_shinas = User.objects.create_user(
            username="ejada2a_hou_shinas", email="ejada2a_hou_shinas@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou_shinas,
            name="HoU Shinas",
            email="ejada2a_hou_shinas@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Shinas",
            designation="Head of Unit",
        )

        cls.user_lecturer_muscat = User.objects.create_user(
            username="ejada2a_lec_muscat", email="ejada2a_lec_muscat@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer_muscat,
            name="Lecturer Muscat",
            email="ejada2a_lec_muscat@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.user_lecturer_shinas = User.objects.create_user(
            username="ejada2a_lec_shinas", email="ejada2a_lec_shinas@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer_shinas,
            name="Lecturer Shinas",
            email="ejada2a_lec_shinas@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Shinas",
            designation="Lecturer",
        )

        cls.user_pc_muscat = User.objects.create_user(
            username="ejada2a_pc_muscat", email="ejada2a_pc_muscat@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_pc_muscat,
            name="PC Muscat",
            email="ejada2a_pc_muscat@example.com",
            role=cls.role_pc,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Program Coordinator",
        )

        cls.user_pc_shinas = User.objects.create_user(
            username="ejada2a_pc_shinas", email="ejada2a_pc_shinas@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_pc_shinas,
            name="PC Shinas",
            email="ejada2a_pc_shinas@example.com",
            role=cls.role_pc,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Shinas",
            designation="Program Coordinator",
        )

        cls.user_blank_branch = User.objects.create_user(
            username="ejada2a_blank", email="ejada2a_blank@example.com", password="testpass123"
        )
        cls.profile_blank_branch = StaffProfile.objects.create(
            user=cls.user_blank_branch,
            name="Blank Branch Staff",
            email="ejada2a_blank@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="",
            designation="Lecturer",
        )

        cls.cycle_muscat = EjadaCycle.objects.create(
            title="Muscat cycle",
            academic_year="2025-26",
            semester="Fall 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=cls.user_hou_muscat,
        )
        cls.cycle_shinas = EjadaCycle.objects.create(
            title="Shinas cycle",
            academic_year="2025-26",
            semester="Fall 2025-26",
            unit=SHARED_UNIT,
            branch="Shinas",
            created_by=cls.user_hou_shinas,
        )

    def test_blank_branch_does_not_match_branch_scoped_cycle(self):
        self.assertFalse(profile_matches_cycle_scope(self.profile_blank_branch, self.cycle_muscat))

    def test_hou_muscat_cannot_view_shinas_cycle_detail(self):
        client = Client()
        client.force_login(self.user_hou_muscat)
        resp = client.get(reverse("ejada:cycle_detail", kwargs={"pk": self.cycle_shinas.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_hou_muscat_cannot_lock_shinas_cycle(self):
        client = Client()
        client.force_login(self.user_hou_muscat)
        resp = client.post(reverse("ejada:cycle_lock", kwargs={"pk": self.cycle_shinas.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_staff_muscat_cannot_view_shinas_staff_plan(self):
        role_template = EjadaRoleTemplate.objects.first()
        plan = EjadaStaffPlan.objects.create(
            cycle=self.cycle_shinas,
            staff_profile=self.user_lecturer_shinas.staff_profile,
            role_template=role_template,
            status=EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION,
        )
        client = Client()
        client.force_login(self.user_lecturer_muscat)
        resp = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": plan.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_blank_branch_staff_skipped_on_issue_objectives(self):
        cycle = EjadaCycle.objects.create(
            title="Blank branch issuance cycle",
            academic_year="2025-26",
            semester="Summer 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=self.user_hou_muscat,
        )
        client = Client()
        client.force_login(self.user_hou_muscat)
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cycle.pk}))
        self.assertFalse(
            EjadaStaffPlan.objects.filter(
                cycle=cycle, staff_profile=self.profile_blank_branch
            ).exists()
        )

    def test_issue_objectives_reports_blank_branch_skip(self):
        cycle = EjadaCycle.objects.create(
            title="Blank branch skip cycle",
            academic_year="2025-26",
            semester="Spring 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=self.user_hou_muscat,
        )
        client = Client()
        client.force_login(self.user_hou_muscat)
        resp = client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cycle.pk}), follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Branch is not set on staff profile")

    def test_reviewer_muscat_cannot_review_shinas_kr(self):
        muscat_client = Client()
        muscat_client.force_login(self.user_hou_muscat)
        muscat_client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle_muscat.pk}))
        plan = EjadaStaffPlan.objects.get(
            cycle=self.cycle_muscat, staff_profile=self.user_lecturer_muscat.staff_profile
        )
        kr = EjadaKeyResult.objects.filter(objective__staff_plan=plan).first()
        kr.status = EjadaKeyResult.STATUS_SUBMITTED
        kr.reviewer_user = self.user_pc_shinas
        kr.save(update_fields=["status", "reviewer_user"])

        client = Client()
        client.force_login(self.user_pc_shinas)
        resp = client.get(reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_hou_approval_assignee_is_branch_scoped(self):
        assignee = resolve_hou_approval_assignee(self.cycle_muscat)
        self.assertEqual(assignee, self.user_hou_muscat)
        self.assertNotEqual(assignee, self.user_hou_shinas)

    def test_hou_approval_task_not_assigned_cross_branch(self):
        muscat_client = Client()
        muscat_client.force_login(self.user_hou_muscat)
        muscat_client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle_muscat.pk}))
        plan = EjadaStaffPlan.objects.get(
            cycle=self.cycle_muscat, staff_profile=self.user_lecturer_muscat.staff_profile
        )
        self._approve_plan_for_hou_review(plan)
        create_hou_approval_task_for_plan(plan=plan, workflow=self.cycle_muscat.workflow)
        plan.refresh_from_db()
        self.assertIsNotNone(plan.hou_approval_task)
        self.assertEqual(plan.hou_approval_task.assigned_to_id, self.user_hou_muscat.id)
        self.assertNotEqual(plan.hou_approval_task.assigned_to_id, self.user_hou_shinas.id)

    def test_audit_visibility_respects_branch(self):
        log = AuditLog.objects.create(
            actor=self.user_hou_muscat,
            action="EJADA_CYCLE_CREATED",
            entity_type="EjadaCycle",
            entity_id=str(self.cycle_muscat.pk),
        )
        self.assertTrue(_ejada_cycle_audit_visible(self.user_hou_muscat, log))
        self.assertFalse(_ejada_cycle_audit_visible(self.user_hou_shinas, log))

    def test_my_tasks_shows_branch_for_ejada_workflow(self):
        muscat_client = Client()
        muscat_client.force_login(self.user_hou_muscat)
        muscat_client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle_muscat.pk}))
        plan = EjadaStaffPlan.objects.get(
            cycle=self.cycle_muscat, staff_profile=self.user_lecturer_muscat.staff_profile
        )
        client = Client()
        client.force_login(self.user_lecturer_muscat)
        resp = client.get(reverse("dashboard_home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Muscat")

    def test_reviewer_list_shows_branch_in_cycle_title(self):
        muscat_client = Client()
        muscat_client.force_login(self.user_hou_muscat)
        muscat_client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle_muscat.pk}))
        plan = EjadaStaffPlan.objects.get(
            cycle=self.cycle_muscat, staff_profile=self.user_lecturer_muscat.staff_profile
        )
        kr = EjadaKeyResult.objects.filter(objective__staff_plan=plan).first()
        kr.status = EjadaKeyResult.STATUS_SUBMITTED
        kr.reviewer_user = self.user_pc_muscat
        kr.save(update_fields=["status", "reviewer_user"])

        client = Client()
        client.force_login(self.user_pc_muscat)
        resp = client.get(reverse("ejada:reviewer_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Muscat")

    def test_hou_without_branch_cannot_access_cycle_list(self):
        user = User.objects.create_user(username="ejada2a_hou_nobranch", password="testpass123")
        StaffProfile.objects.create(
            user=user,
            name="HoU No Branch",
            email="ejada2a_hou_nobranch@example.com",
            role=self.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="",
            designation="Head of Unit",
        )
        client = Client()
        client.force_login(user)
        resp = client.get(reverse("ejada:cycle_list"))
        self.assertEqual(resp.status_code, 403)

    def _approve_plan_for_hou_review(self, plan):
        optional = list(
            EjadaKeyResult.objects.filter(
                objective__staff_plan=plan,
                contributes_to_optional_pool=True,
            ).order_by("sort_order", "pk")[:2]
        )
        if optional:
            client = Client()
            client.force_login(plan.staff_profile.user)
            client.post(
                reverse("ejada:staff_plan_confirm", kwargs={"plan_id": plan.pk}),
                {"selected_kr": [kr.pk for kr in optional]},
            )
        for kr in scoring_services.included_key_results_qs(plan):
            kr.status = EjadaKeyResult.STATUS_SUBMITTED
            kr.reviewer_user = self.user_hou_muscat
            kr.save(update_fields=["status", "reviewer_user"])
            review_services.mark_key_result_reviewed(
                kr=kr,
                actor=self.user_hou_muscat,
                performance_level=EjadaKeyResult.PERFORMANCE_MEET,
                management_override=True,
            )
        scoring_services.refresh_plan_hou_readiness(plan, actor=self.user_hou_muscat)
        plan.refresh_from_db()
