from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import EjadaCycle
from apps.workflows.models import AuditLog

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase1ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada_lec", email="ejada_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer One",
            email="ejada_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
        )

        cls.user_hou = User.objects.create_user(
            username="ejada_hou", email="ejada_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
        )

    def test_hou_can_access_cycle_list(self):
        client = Client()
        client.force_login(self.user_hou)
        resp = client.get(reverse("ejada:cycle_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Ejada")

    def test_lecturer_cannot_access_cycle_list(self):
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:cycle_list"))
        self.assertEqual(resp.status_code, 403)

    def test_lecturer_cannot_access_cycle_create(self):
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:cycle_create"))
        self.assertEqual(resp.status_code, 403)

    def test_dashboard_tile_visible_for_hou_hidden_for_lecturer(self):
        hou_client = Client()
        hou_client.force_login(self.user_hou)
        hou_resp = hou_client.get(reverse("dashboard_home"))
        self.assertContains(hou_resp, "Ejada", html=False)
        self.assertContains(hou_resp, 'href="/ejada/"')

        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        lec_resp = lec_client.get(reverse("dashboard_home"))
        self.assertNotContains(lec_resp, 'href="/ejada/"')

    def test_hou_can_create_cycle_and_audit_logged(self):
        client = Client()
        client.force_login(self.user_hou)
        payload = {
            "title": "Fall performance cycle",
            "academic_year": "2025-26",
            "semester": "Fall 2025-26",
            "term_code": "FALL2526",
            "unit": SHARED_UNIT,
            "branch": "Muscat",
        }
        resp = client.post(reverse("ejada:cycle_create"), payload, follow=False)
        self.assertEqual(resp.status_code, 302)
        cycle = EjadaCycle.objects.get(title="Fall performance cycle")
        self.assertEqual(cycle.status, EjadaCycle.STATUS_DRAFT)
        self.assertEqual(cycle.created_by_id, self.user_hou.id)
        self.assertEqual(cycle.unit, SHARED_UNIT)

        detail = client.get(reverse("ejada:cycle_detail", kwargs={"pk": cycle.pk}))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Staff progress")

        audit = AuditLog.objects.filter(action="EJADA_CYCLE_CREATED", entity_type="EjadaCycle", entity_id=str(cycle.pk))
        self.assertEqual(audit.count(), 1)

    def test_lecturer_cannot_view_hou_cycle_detail(self):
        cycle = EjadaCycle.objects.create(
            title="Restricted cycle",
            academic_year="2025-26",
            semester="Spring 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=self.user_hou,
        )
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:cycle_detail", kwargs={"pk": cycle.pk}))
        self.assertEqual(resp.status_code, 403)
