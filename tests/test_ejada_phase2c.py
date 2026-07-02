from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan
from apps.workflows.models import Task

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase2CTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada2c_hou", email="ejada2c_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada2c_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )

        cls.user_reviewer = User.objects.create_user(
            username="ejada2c_rev", email="ejada2c_rev@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_reviewer,
            name="Reviewer One",
            email="ejada2c_rev@example.com",
            role=cls.role_pc,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Program Coordinator",
        )

        cls.user_reviewer_shinas = User.objects.create_user(
            username="ejada2c_rev_shinas",
            email="ejada2c_rev_shinas@example.com",
            password="testpass123",
        )
        StaffProfile.objects.create(
            user=cls.user_reviewer_shinas,
            name="Reviewer Shinas",
            email="ejada2c_rev_shinas@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Shinas",
            designation="Head of Unit",
        )

        cls.user_lecturer_a = User.objects.create_user(
            username="ejada2c_lec_a", email="ejada2c_lec_a@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer_a,
            name="Lecturer Alpha",
            email="ejada2c_lec_a@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.user_lecturer_b = User.objects.create_user(
            username="ejada2c_lec_b", email="ejada2c_lec_b@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer_b,
            name="Lecturer Beta",
            email="ejada2c_lec_b@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 2C cycle",
            academic_year="2025-26",
            semester="Fall 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=cls.user_hou,
        )

        hou_client = Client()
        hou_client.force_login(cls.user_hou)
        hou_client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cls.cycle.pk}))

        EjadaStaffPlan.objects.filter(cycle=cls.cycle, staff_profile__user=cls.user_reviewer).delete()

        cls.plan_a = EjadaStaffPlan.objects.get(cycle=cls.cycle, staff_profile__user=cls.user_lecturer_a)
        cls.plan_b = EjadaStaffPlan.objects.get(cycle=cls.cycle, staff_profile__user=cls.user_lecturer_b)
        cls._confirm_plan(cls.plan_a, cls.user_lecturer_a)
        cls._confirm_plan(cls.plan_b, cls.user_lecturer_b)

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

    def test_reviewer_list_groups_multiple_krs_under_one_staff_row(self):
        kr1 = self._manual_kr(self.plan_a, "O1.2")
        kr2 = self._manual_kr(self.plan_a, "O1.3")
        lec_client = Client()
        lec_client.force_login(self.user_lecturer_a)
        self._upload_and_submit(lec_client, self.plan_a, kr1)
        self._upload_and_submit(lec_client, self.plan_a, kr2)
        self._assign_reviewer(kr1, self.user_reviewer)
        self._assign_reviewer(kr2, self.user_reviewer)

        rev_client = Client()
        rev_client.force_login(self.user_reviewer)
        resp = rev_client.get(reverse("ejada:reviewer_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Lecturer Alpha", count=1)
        self.assertContains(resp, "2 assigned")
        self.assertContains(resp, "2 pending review")
        self.assertContains(resp, "Open review workspace")

    def test_reviewer_list_separates_different_staff(self):
        kr_a = self._manual_kr(self.plan_a, "O1.2")
        kr_b = self._manual_kr(self.plan_b, "O1.2")
        lec_a = Client()
        lec_a.force_login(self.user_lecturer_a)
        self._upload_and_submit(lec_a, self.plan_a, kr_a)
        lec_b = Client()
        lec_b.force_login(self.user_lecturer_b)
        self._upload_and_submit(lec_b, self.plan_b, kr_b)
        self._assign_reviewer(kr_a, self.user_reviewer)
        self._assign_reviewer(kr_b, self.user_reviewer)

        rev_client = Client()
        rev_client.force_login(self.user_reviewer)
        resp = rev_client.get(reverse("ejada:reviewer_list"))
        self.assertContains(resp, "Lecturer Alpha")
        self.assertContains(resp, "Lecturer Beta")

    def test_reviewer_staff_workspace_shows_only_assigned_krs(self):
        assigned = self._manual_kr(self.plan_a, "O1.2")
        unassigned = self._manual_kr(self.plan_a, "O1.3")
        lec_client = Client()
        lec_client.force_login(self.user_lecturer_a)
        self._upload_and_submit(lec_client, self.plan_a, assigned)
        unassigned.status = EjadaKeyResult.STATUS_SUBMITTED
        unassigned.save(update_fields=["status"])
        self._assign_reviewer(assigned, self.user_reviewer)

        rev_client = Client()
        rev_client.force_login(self.user_reviewer)
        resp = rev_client.get(reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan_a.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "KR 1.2:")
        self.assertNotContains(resp, "KR 1.3:")

    def test_reviewer_cannot_open_plan_without_assigned_krs(self):
        rev_client = Client()
        rev_client.force_login(self.user_reviewer)
        resp = rev_client.get(reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan_a.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_reviewer_from_other_branch_cannot_open_workspace(self):
        kr = self._manual_kr(self.plan_a, "O1.2")
        kr.status = EjadaKeyResult.STATUS_SUBMITTED
        kr.reviewer_user = self.user_reviewer_shinas
        kr.save(update_fields=["status", "reviewer_user"])

        client = Client()
        client.force_login(self.user_reviewer_shinas)
        resp = client.get(reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan_a.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_staff_cannot_access_reviewer_workspace(self):
        kr = self._manual_kr(self.plan_a, "O1.2")
        self._assign_reviewer(kr, self.user_reviewer)
        kr.status = EjadaKeyResult.STATUS_SUBMITTED
        kr.save(update_fields=["status"])

        lec_client = Client()
        lec_client.force_login(self.user_lecturer_a)
        resp = lec_client.get(reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan_a.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_task_deep_link_reaches_staff_grouped_workspace(self):
        kr = self._manual_kr(self.plan_a, "O1.2")
        lec_client = Client()
        lec_client.force_login(self.user_lecturer_a)
        self._upload_and_submit(lec_client, self.plan_a, kr)
        kr.refresh_from_db()
        self.assertEqual(kr.reviewer_user_id, self.user_hou.id)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        resp = hou_client.get(reverse("dashboard_home"))
        self.assertContains(resp, reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan_a.pk}))
        self.assertContains(resp, f"?kr={kr.pk}")

    def test_reviewer_can_mark_reviewed_from_grouped_workspace(self):
        kr = self._manual_kr(self.plan_a, "O1.2")
        lec_client = Client()
        lec_client.force_login(self.user_lecturer_a)
        self._upload_and_submit(lec_client, self.plan_a, kr)
        self._assign_reviewer(kr, self.user_reviewer)

        rev_client = Client()
        rev_client.force_login(self.user_reviewer)
        resp = rev_client.post(
            reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan_a.pk}),
            {
                "kr_id": kr.pk,
                "action": "mark_reviewed",
                "performance_level": EjadaKeyResult.PERFORMANCE_MEET,
                "reviewer_remarks": "Good",
            },
        )
        self.assertEqual(resp.status_code, 302)
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_REVIEWED)

    def test_reviewer_can_return_kr_from_grouped_workspace(self):
        kr = self._manual_kr(self.plan_a, "O1.2")
        lec_client = Client()
        lec_client.force_login(self.user_lecturer_a)
        self._upload_and_submit(lec_client, self.plan_a, kr)
        self._assign_reviewer(kr, self.user_reviewer)

        rev_client = Client()
        rev_client.force_login(self.user_reviewer)
        resp = rev_client.post(
            reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan_a.pk}),
            {
                "kr_id": kr.pk,
                "action": "return_to_staff",
                "return_remarks": "Revise evidence.",
            },
        )
        self.assertEqual(resp.status_code, 302)
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_RETURNED)

    def test_reviewer_detail_still_works_with_back_link(self):
        kr = self._manual_kr(self.plan_a, "O1.2")
        lec_client = Client()
        lec_client.force_login(self.user_lecturer_a)
        self._upload_and_submit(lec_client, self.plan_a, kr)
        self._assign_reviewer(kr, self.user_reviewer)

        rev_client = Client()
        rev_client.force_login(self.user_reviewer)
        resp = rev_client.get(reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Back to staff review workspace")

    def test_dashboard_reviewer_tile_links_to_reviewer_list(self):
        kr = self._manual_kr(self.plan_a, "O1.2")
        lec_client = Client()
        lec_client.force_login(self.user_lecturer_a)
        self._upload_and_submit(lec_client, self.plan_a, kr)
        self._assign_reviewer(kr, self.user_reviewer)

        rev_client = Client()
        rev_client.force_login(self.user_reviewer)
        resp = rev_client.get(reverse("dashboard_home"))
        self.assertContains(resp, 'href="/ejada/reviewer/"')
