from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import (
    EjadaCycle,
    EjadaKeyResult,
    EjadaKeyResultTemplate,
    EjadaObjective,
    EjadaObjectiveTemplate,
    EjadaRoleTemplate,
    EjadaStaffPlan,
)
from apps.ejada.role_mapping import KEY_INSTRUCTOR_ASSISTANT_INSTRUCTOR_TECHNICIAN
from apps.workflows.models import AuditLog

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase1BTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada1b_hou", email="ejada1b_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada1b_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada1b_lec", email="ejada1b_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer Two",
            email="ejada1b_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.user_unknown = User.objects.create_user(
            username="ejada1b_unknown", email="ejada1b_unknown@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_unknown,
            name="Unknown Role",
            email="ejada1b_unknown@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Temporary Analyst",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 1B cycle",
            academic_year="2025-26",
            semester="Fall 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=cls.user_hou,
        )

    def test_seed_command_is_idempotent(self):
        role_count = EjadaRoleTemplate.objects.filter(active=True).count()
        obj_count = EjadaObjectiveTemplate.objects.count()
        kr_count = EjadaKeyResultTemplate.objects.count()

        call_command("seed_ejada_role_templates", stdout=StringIO())

        self.assertEqual(EjadaRoleTemplate.objects.filter(active=True).count(), role_count)
        self.assertEqual(EjadaObjectiveTemplate.objects.count(), obj_count)
        self.assertEqual(EjadaKeyResultTemplate.objects.count(), kr_count)
        self.assertTrue(EjadaRoleTemplate.objects.filter(key="lecturer", active=True).exists())
        self.assertTrue(
            EjadaRoleTemplate.objects.filter(
                key=KEY_INSTRUCTOR_ASSISTANT_INSTRUCTOR_TECHNICIAN, active=True
            ).exists()
        )

    def test_seeded_role_templates_have_correct_objective_weights(self):
        lecturer = EjadaRoleTemplate.objects.get(key="lecturer")
        objectives = {
            obj.code: obj
            for obj in lecturer.objective_templates.filter(active=True).order_by("sort_order")
        }
        self.assertEqual(objectives["O1"].intended_weight, Decimal("40"))
        self.assertEqual(objectives["O2"].intended_weight, Decimal("30"))
        self.assertEqual(objectives["O3"].intended_weight, Decimal("30"))

        instructor = EjadaRoleTemplate.objects.get(key=KEY_INSTRUCTOR_ASSISTANT_INSTRUCTOR_TECHNICIAN)
        instructor_objs = instructor.objective_templates.filter(active=True)
        self.assertEqual(
            sum(obj.intended_weight for obj in instructor_objs),
            Decimal("100"),
        )

    def test_objective_three_is_optional_pool_with_required_weight(self):
        lecturer_o3 = EjadaObjectiveTemplate.objects.get(
            role_template__key="lecturer", code="O3"
        )
        self.assertEqual(lecturer_o3.selection_mode, EjadaObjectiveTemplate.SELECTION_OPTIONAL_POOL)
        self.assertEqual(lecturer_o3.required_selected_weight, Decimal("30"))

        specialist_o3 = EjadaObjectiveTemplate.objects.get(
            role_template__key="specialist", code="O3"
        )
        self.assertEqual(specialist_o3.required_selected_weight, Decimal("20"))

    def test_shared_optional_kr_pool_does_not_exceed_action_plan_total(self):
        for role in EjadaRoleTemplate.objects.filter(active=True):
            objectives = list(role.objective_templates.filter(active=True))
            action_plan_total = sum(obj.intended_weight for obj in objectives)
            self.assertEqual(action_plan_total, Decimal("100"))

            o3 = next(obj for obj in objectives if obj.code == "O3")
            pool_krs = o3.key_result_templates.filter(
                active=True, contributes_to_optional_pool=True
            )
            pool_weight_total = sum(kr.weight for kr in pool_krs)
            self.assertGreater(pool_weight_total, o3.required_selected_weight)
            self.assertEqual(pool_krs.count(), 8)

    def test_hou_can_issue_objectives_for_draft_cycle(self):
        client = Client()
        client.force_login(self.user_hou)
        resp = client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 302)

        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.status, EjadaCycle.STATUS_STAFF_CONFIRMATION_IN_PROGRESS)
        self.assertEqual(EjadaStaffPlan.objects.filter(cycle=self.cycle).count(), 2)

    def test_issue_creates_cloned_objectives_and_key_results(self):
        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle.pk}))

        plan = EjadaStaffPlan.objects.get(cycle=self.cycle, staff_profile__designation="Lecturer")
        self.assertEqual(plan.status, EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION)
        self.assertIsNotNone(plan.issued_at)
        self.assertEqual(plan.role_template.key, "lecturer")

        objectives = EjadaObjective.objects.filter(staff_plan=plan)
        self.assertEqual(objectives.count(), 3)
        o3 = objectives.get(title__icontains="Section's development")
        self.assertEqual(o3.selection_mode, EjadaObjectiveTemplate.SELECTION_OPTIONAL_POOL)
        self.assertEqual(o3.required_selected_weight, Decimal("30"))

        key_results = EjadaKeyResult.objects.filter(objective__staff_plan=plan)
        self.assertGreater(key_results.count(), 8)
        self.assertTrue(
            key_results.filter(contributes_to_optional_pool=True, is_optional=True).exists()
        )
        self.assertTrue(all(kr.status == EjadaKeyResult.STATUS_NOT_STARTED for kr in key_results))

    def test_issue_cannot_duplicate_staff_plans(self):
        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle.pk}))
        first_count = EjadaStaffPlan.objects.filter(cycle=self.cycle).count()

        resp = client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(EjadaStaffPlan.objects.filter(cycle=self.cycle).count(), first_count)

    def test_unmapped_staff_are_skipped_with_warning(self):
        client = Client()
        client.force_login(self.user_hou)
        resp = client.post(
            reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle.pk}),
            follow=True,
        )
        self.assertContains(resp, "Skipped 1 staff:")
        self.assertContains(resp, "No role template mapping")
        self.assertContains(resp, "Unknown Role")
        self.assertFalse(
            EjadaStaffPlan.objects.filter(
                cycle=self.cycle, staff_profile__designation="Temporary Analyst"
            ).exists()
        )

    def test_lecturer_cannot_issue_objectives(self):
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(EjadaStaffPlan.objects.filter(cycle=self.cycle).exists())

    def test_cycle_detail_shows_staff_plan_rows_after_issue(self):
        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle.pk}))
        detail = client.get(reverse("ejada:cycle_detail", kwargs={"pk": self.cycle.pk}))
        self.assertContains(detail, "Lecturer Two")
        self.assertContains(detail, "Awaiting staff confirmation")
        self.assertContains(detail, "Staff plans issued")

    def test_issue_writes_central_audit_log(self):
        client = Client()
        client.force_login(self.user_hou)
        client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": self.cycle.pk}))
        audit = AuditLog.objects.filter(
            action="EJADA_OBJECTIVES_ISSUED",
            entity_type="EjadaCycle",
            entity_id=str(self.cycle.pk),
        )
        self.assertEqual(audit.count(), 1)
        self.assertEqual(audit.first().after.get("staff_plans_created"), 2)
