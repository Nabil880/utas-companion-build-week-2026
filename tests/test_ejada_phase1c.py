from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan
from apps.workflows.models import AuditLog

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase1CTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada1c_hou", email="ejada1c_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada1c_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada1c_lec", email="ejada1c_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer Two",
            email="ejada1c_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.user_other = User.objects.create_user(
            username="ejada1c_other", email="ejada1c_other@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_other,
            name="Other Lecturer",
            email="ejada1c_other@example.com",
            role=cls.role_lecturer,
            unit="Electrical Engineering",
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 1C cycle",
            academic_year="2025-26",
            semester="Fall 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=cls.user_hou,
        )

        hou_client = Client()
        hou_client.force_login(cls.user_hou)
        hou_client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cls.cycle.pk}))

        cls.plan = EjadaStaffPlan.objects.get(
            cycle=cls.cycle, staff_profile__designation="Lecturer"
        )

    def _optional_krs(self, plan=None):
        plan = plan or self.plan
        return list(
            EjadaKeyResult.objects.filter(
                objective__staff_plan=plan,
                contributes_to_optional_pool=True,
            ).order_by("sort_order", "pk")
        )

    def test_staff_with_plan_sees_dashboard_tile(self):
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("dashboard_home"))
        self.assertContains(resp, "Open my Ejada plan")
        self.assertContains(resp, 'href="/ejada/my/"')

    def test_staff_without_plan_does_not_see_tile(self):
        client = Client()
        client.force_login(self.user_other)
        resp = client.get(reverse("dashboard_home"))
        self.assertNotContains(resp, 'href="/ejada/my/"')
        self.assertNotContains(resp, 'href="/ejada/"')

    def test_staff_can_open_own_plan(self):
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Confirm objectives")

    def test_unrelated_staff_cannot_open_another_plan(self):
        client = Client()
        client.force_login(self.user_other)
        resp = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_hou_can_open_staff_plan_from_cycle_scope(self):
        client = Client()
        client.force_login(self.user_hou)
        resp = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Lecturer Two")
        self.assertNotContains(resp, "Confirm objectives")

    def test_fixed_krs_are_included_and_not_removable(self):
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertContains(resp, "Included")
        self.assertContains(resp, "Required key results")
        fixed = EjadaKeyResult.objects.filter(
            objective__staff_plan=self.plan,
            contributes_to_optional_pool=False,
        )
        self.assertTrue(fixed.exists())
        self.assertTrue(all(kr.selected_by_staff for kr in fixed))

    def test_confirmation_fails_when_optional_weight_below_required(self):
        optional = self._optional_krs()
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": self.plan.pk}),
            {"selected_kr": [optional[1].pk]},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION)
        self.assertIsNone(self.plan.confirmed_at)

    def test_confirmation_fails_when_optional_weight_exceeds_required(self):
        optional = self._optional_krs()
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": self.plan.pk}),
            {"selected_kr": [kr.pk for kr in optional[:3]]},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION)

    def test_confirmation_succeeds_when_optional_weight_equals_required(self):
        optional = self._optional_krs()
        selected = [optional[0].pk, optional[1].pk]
        selected_weight = sum(
            (kr.weight for kr in optional[:2]),
            Decimal("0"),
        )
        self.assertEqual(selected_weight, Decimal("30"))

        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": self.plan.pk}),
            {"selected_kr": selected},
        )
        self.assertEqual(resp.status_code, 302)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_CONFIRMED)
        self.assertIsNotNone(self.plan.confirmed_at)

    def test_unselected_optional_krs_become_not_applicable(self):
        optional = self._optional_krs()
        selected = [optional[0].pk, optional[1].pk]
        client = Client()
        client.force_login(self.user_lecturer)
        client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": self.plan.pk}),
            {"selected_kr": selected},
        )
        unselected = EjadaKeyResult.objects.filter(
            objective__staff_plan=self.plan,
            contributes_to_optional_pool=True,
        ).exclude(pk__in=selected)
        self.assertTrue(unselected.exists())
        self.assertTrue(
            all(kr.status == EjadaKeyResult.STATUS_NOT_APPLICABLE for kr in unselected)
        )
        selected_krs = EjadaKeyResult.objects.filter(pk__in=selected)
        self.assertTrue(all(kr.selected_by_staff for kr in selected_krs))

    def test_confirmation_writes_audit_log(self):
        optional = self._optional_krs()
        client = Client()
        client.force_login(self.user_lecturer)
        client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": self.plan.pk}),
            {"selected_kr": [optional[0].pk, optional[1].pk]},
        )
        audit = AuditLog.objects.filter(
            action="EJADA_STAFF_CONFIRMED",
            entity_type="EjadaStaffPlan",
            entity_id=str(self.plan.pk),
        )
        self.assertEqual(audit.count(), 1)
        self.assertEqual(audit.first().after.get("cycle_id"), self.cycle.pk)
        self.assertEqual(audit.first().after.get("staff_plan_id"), self.plan.pk)

    def test_cycle_detail_shows_confirmed_count_after_confirmation(self):
        optional = self._optional_krs()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        lec_client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": self.plan.pk}),
            {"selected_kr": [optional[0].pk, optional[1].pk]},
        )

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        detail = hou_client.get(reverse("ejada:cycle_detail", kwargs={"pk": self.cycle.pk}))
        self.assertContains(detail, "Awaiting HoU approval")
        self.assertContains(detail, "Open workspace")

    def test_my_plan_list_shows_current_plan(self):
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:my_plan_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Current plans")
        self.assertContains(resp, self.cycle.display_title)
