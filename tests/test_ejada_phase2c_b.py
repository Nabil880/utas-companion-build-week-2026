from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase2CBTests(TestCase):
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

        cls.user_hou = User.objects.create_user(
            username="ejada2cb_hou", email="ejada2cb_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada2cb_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_staff = User.objects.create_user(
            username="ejada2cb_staff", email="ejada2cb_staff@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_staff,
            name="Staff One",
            email="ejada2cb_staff@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.user_reviewer_only = User.objects.create_user(
            username="ejada2cb_rev_only",
            email="ejada2cb_rev_only@example.com",
            password="testpass123",
        )
        StaffProfile.objects.create(
            user=cls.user_reviewer_only,
            name="Reviewer Only",
            email="ejada2cb_rev_only@example.com",
            role=cls.role_pc,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Program Coordinator",
        )

        cls.user_mixed = User.objects.create_user(
            username="ejada2cb_mixed", email="ejada2cb_mixed@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_mixed,
            name="Mixed Role PC",
            email="ejada2cb_mixed@example.com",
            role=cls.role_pc,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Program Coordinator",
        )

        cls.user_other_staff = User.objects.create_user(
            username="ejada2cb_other", email="ejada2cb_other@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_other_staff,
            name="Other Staff",
            email="ejada2cb_other@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 2C-B cycle",
            academic_year="2025-26",
            semester="Fall 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=cls.user_hou,
        )

        hou_client = Client()
        hou_client.force_login(cls.user_hou)
        hou_client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cls.cycle.pk}))

        EjadaStaffPlan.objects.filter(cycle=cls.cycle, staff_profile__user=cls.user_reviewer_only).delete()

        cls.plan_staff = EjadaStaffPlan.objects.get(
            cycle=cls.cycle, staff_profile__user=cls.user_staff
        )
        cls.plan_mixed = EjadaStaffPlan.objects.get(cycle=cls.cycle, staff_profile__user=cls.user_mixed)
        cls.plan_other = EjadaStaffPlan.objects.get(
            cycle=cls.cycle, staff_profile__user=cls.user_other_staff
        )
        cls._confirm_plan(cls.plan_other, cls.user_other_staff)

    @classmethod
    def _confirm_plan(cls, plan, user):
        optional = list(
            EjadaKeyResult.objects.filter(
                objective__staff_plan=plan,
                contributes_to_optional_pool=True,
            ).order_by("sort_order", "pk")
        )
        client = Client()
        client.force_login(user)
        client.post(
            reverse("ejada:staff_plan_confirm", kwargs={"plan_id": plan.pk}),
            {"selected_kr": [optional[0].pk, optional[1].pk]},
        )
        plan.refresh_from_db()

    def _manual_kr(self, plan, code="O1.2"):
        return EjadaKeyResult.objects.get(objective__staff_plan=plan, code=code)

    def _upload_and_submit(self, client, plan, kr):
        client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": plan.pk, "kr_id": kr.pk}),
            {
                "title": "Evidence",
                "file": SimpleUploadedFile("ev.pdf", b"x", content_type="application/pdf"),
            },
        )
        client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": plan.pk, "kr_id": kr.pk}),
        )
        kr.refresh_from_db()

    def _assign_reviewer(self, kr, reviewer):
        kr.reviewer_user = reviewer
        kr.reviewer_assignment_status = EjadaKeyResult.ASSIGNMENT_ASSIGNED
        kr.save(update_fields=["reviewer_user", "reviewer_assignment_status"])

    def _create_reviewer_work(self, reviewer):
        kr = self._manual_kr(self.plan_other, "O1.2")
        lec_client = Client()
        lec_client.force_login(self.user_other_staff)
        self._upload_and_submit(lec_client, self.plan_other, kr)
        self._assign_reviewer(kr, reviewer)
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_SUBMITTED)
        return kr

    def test_staff_only_user_sees_my_ejada_entry(self):
        client = Client()
        client.force_login(self.user_staff)
        resp = client.get(reverse("dashboard_home"))
        self.assertContains(resp, 'href="/ejada/my/"')
        self.assertContains(resp, "Open my Ejada plan")
        self.assertNotContains(resp, 'href="/ejada/reviewer/"')

    def test_reviewer_only_user_sees_ejada_reviewer_entry(self):
        self._create_reviewer_work(self.user_reviewer_only)
        client = Client()
        client.force_login(self.user_reviewer_only)
        resp = client.get(reverse("dashboard_home"))
        self.assertContains(resp, 'href="/ejada/reviewer/"')
        self.assertContains(resp, "Open Ejada reviews")
        self.assertNotContains(resp, 'href="/ejada/my/"')

    def test_mixed_staff_and_reviewer_user_sees_both_entries(self):
        self._create_reviewer_work(self.user_mixed)
        client = Client()
        client.force_login(self.user_mixed)
        resp = client.get(reverse("dashboard_home"))
        self.assertContains(resp, "My Ejada")
        self.assertContains(resp, "Ejada Reviewer")
        self.assertContains(resp, 'href="/ejada/my/"')
        self.assertContains(resp, 'href="/ejada/reviewer/"')

    def test_hou_management_entry_remains_available(self):
        client = Client()
        client.force_login(self.user_hou)
        resp = client.get(reverse("dashboard_home"))
        self.assertContains(resp, 'href="/ejada/"')
        self.assertContains(resp, "Open Ejada")

    def test_my_plan_list_shows_reviewer_nav_for_mixed_user(self):
        self._create_reviewer_work(self.user_mixed)
        client = Client()
        client.force_login(self.user_mixed)
        resp = client.get(reverse("ejada:my_plan_list"))
        self.assertContains(resp, "Ejada Reviewer")
        self.assertContains(resp, 'href="/ejada/reviewer/"')

    def test_reviewer_list_shows_my_ejada_nav_for_mixed_user(self):
        self._create_reviewer_work(self.user_mixed)
        client = Client()
        client.force_login(self.user_mixed)
        resp = client.get(reverse("ejada:reviewer_list"))
        self.assertContains(resp, "My Ejada")
        self.assertContains(resp, 'href="/ejada/my/"')

    def test_staff_only_my_plan_list_hides_reviewer_nav(self):
        client = Client()
        client.force_login(self.user_staff)
        resp = client.get(reverse("ejada:my_plan_list"))
        self.assertNotContains(resp, "Ejada Reviewer")

    def test_reviewer_only_list_hides_my_ejada_nav(self):
        self._create_reviewer_work(self.user_reviewer_only)
        client = Client()
        client.force_login(self.user_reviewer_only)
        resp = client.get(reverse("ejada:reviewer_list"))
        self.assertNotContains(resp, "My Ejada")
