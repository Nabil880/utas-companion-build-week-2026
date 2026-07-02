from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan
from apps.ejada.workflow_tasks import TASK_TYPE_EJADA_KR_REVIEW
from apps.workflows.models import AuditLog, Task

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase1EBTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada1eb_hou", email="ejada1eb_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada1eb_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada1eb_lec", email="ejada1eb_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer Two",
            email="ejada1eb_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.user_other = User.objects.create_user(
            username="ejada1eb_other", email="ejada1eb_other@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_other,
            name="Other Lecturer",
            email="ejada1eb_other@example.com",
            role=cls.role_lecturer,
            unit="Electrical Engineering",
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 1EB cycle",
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
        cls.cycle.refresh_from_db()
        cls._confirm_plan(cls.plan, cls.user_lecturer)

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

    def _manual_kr_with_hou_reviewer(self):
        return EjadaKeyResult.objects.get(
            objective__staff_plan=self.plan,
            code="O1.2",
        )

    def _committee_kr(self):
        return EjadaKeyResult.objects.get(
            objective__staff_plan=self.plan,
            code="O2.1",
        )

    def _upload_and_submit(self, client, kr):
        if kr.evidence_mode == "MANUAL":
            client.post(
                reverse(
                    "ejada:staff_plan_kr_upload_evidence",
                    kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk},
                ),
                {
                    "title": "Evidence file",
                    "file": SimpleUploadedFile("evidence.pdf", b"content", content_type="application/pdf"),
                },
            )
        client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
        )
        kr.refresh_from_db()

    def test_submitted_kr_with_resolvable_reviewer_creates_review_task(self):
        kr = self._manual_kr_with_hou_reviewer()
        client = Client()
        client.force_login(self.user_lecturer)
        self._upload_and_submit(client, kr)

        self.assertEqual(kr.reviewer_user_id, self.user_hou.id)
        self.assertEqual(kr.reviewer_assignment_status, EjadaKeyResult.ASSIGNMENT_ASSIGNED)
        tasks = Task.objects.filter(
            workflow=self.cycle.workflow,
            task_type=TASK_TYPE_EJADA_KR_REVIEW,
            payload__key_result_id=kr.pk,
        )
        self.assertEqual(tasks.count(), 1)
        self.assertEqual(tasks.get().assigned_to_id, self.user_hou.id)
        self.assertEqual(kr.review_task_id, tasks.get().pk)

    def test_unresolvable_reviewer_awaits_assignment_without_guessing(self):
        kr = self._committee_kr()
        client = Client()
        client.force_login(self.user_lecturer)
        self._upload_and_submit(client, kr)

        self.assertIsNone(kr.reviewer_user_id)
        self.assertEqual(kr.reviewer_assignment_status, EjadaKeyResult.ASSIGNMENT_UNASSIGNED)
        self.assertFalse(
            Task.objects.filter(
                workflow=self.cycle.workflow,
                task_type=TASK_TYPE_EJADA_KR_REVIEW,
                payload__key_result_id=kr.pk,
            ).exists()
        )

    def test_hou_can_assign_reviewer_to_unassigned_kr(self):
        kr = self._committee_kr()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        resp = hou_client.post(
            reverse(
                "ejada:staff_plan_kr_assign_reviewer",
                kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk},
            ),
            {"reviewer_user_id": self.user_hou.id},
        )
        self.assertEqual(resp.status_code, 302)
        kr.refresh_from_db()
        self.assertEqual(kr.reviewer_user_id, self.user_hou.id)
        self.assertEqual(kr.reviewer_assignment_status, EjadaKeyResult.ASSIGNMENT_ASSIGNED)

    def test_reviewer_assignment_creates_one_task_without_duplicate_on_retry(self):
        kr = self._committee_kr()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        url = reverse(
            "ejada:staff_plan_kr_assign_reviewer",
            kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk},
        )
        hou_client.post(url, {"reviewer_user_id": self.user_hou.id})
        hou_client.post(url, {"reviewer_user_id": self.user_hou.id})
        kr.refresh_from_db()

        tasks = Task.objects.filter(
            workflow=self.cycle.workflow,
            task_type=TASK_TYPE_EJADA_KR_REVIEW,
            payload__key_result_id=kr.pk,
        )
        self.assertEqual(tasks.count(), 1)
        self.assertEqual(kr.review_task_id, tasks.get().pk)

    def test_assigned_reviewer_can_open_review_page(self):
        kr = self._manual_kr_with_hou_reviewer()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        resp = hou_client.get(reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "O1.2")

    def test_unrelated_reviewer_cannot_open_review_page(self):
        kr = self._manual_kr_with_hou_reviewer()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        other_client = Client()
        other_client.force_login(self.user_other)
        resp = other_client.get(reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_reviewer_can_mark_kr_reviewed_with_performance_level(self):
        kr = self._manual_kr_with_hou_reviewer()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        resp = hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "mark_reviewed",
                "performance_level": EjadaKeyResult.PERFORMANCE_MEET,
                "reviewer_remarks": "Solid evidence.",
            },
        )
        self.assertEqual(resp.status_code, 302)
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_REVIEWED)
        self.assertEqual(kr.performance_level, EjadaKeyResult.PERFORMANCE_MEET)
        self.assertEqual(kr.reviewed_by_id, self.user_hou.id)
        self.assertIsNotNone(kr.reviewed_at)

    def test_below_expectation_requires_reviewer_remarks(self):
        kr = self._manual_kr_with_hou_reviewer()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "mark_reviewed",
                "performance_level": EjadaKeyResult.PERFORMANCE_BELOW,
                "reviewer_remarks": "",
            },
            follow=True,
        )
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_SUBMITTED)

        hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "mark_reviewed",
                "performance_level": EjadaKeyResult.PERFORMANCE_BELOW,
                "reviewer_remarks": "Needs more detail.",
            },
        )
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_REVIEWED)

    def test_reviewer_can_return_kr_with_required_return_remarks(self):
        kr = self._manual_kr_with_hou_reviewer()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "return_to_staff",
                "return_remarks": "Please add clearer documentation.",
            },
        )
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_RETURNED)
        self.assertEqual(kr.return_remarks, "Please add clearer documentation.")
        self.assertIsNotNone(kr.returned_at)

    def test_returned_kr_appears_to_staff_as_requiring_action(self):
        kr = self._manual_kr_with_hou_reviewer()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "return_to_staff",
                "return_remarks": "Add more detail.",
            },
        )

        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        resp = lec_client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Returned for revision")
        self.assertContains(resp, "Add more detail.")

    def test_staff_can_resubmit_returned_kr_after_adding_evidence(self):
        kr = self._manual_kr_with_hou_reviewer()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "return_to_staff",
                "return_remarks": "Revise and resubmit.",
            },
        )
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_RETURNED)

        lec_client.post(
            reverse(
                "ejada:staff_plan_kr_upload_evidence",
                kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk},
            ),
            {
                "title": "Additional evidence",
                "file": SimpleUploadedFile("extra.pdf", b"more", content_type="application/pdf"),
            },
        )
        lec_client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
        )
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_SUBMITTED)

    def test_reviewer_task_completes_on_reviewed_or_returned(self):
        kr = self._manual_kr_with_hou_reviewer()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)
        task = kr.review_task
        self.assertEqual(task.status, "TODO")

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "mark_reviewed",
                "performance_level": EjadaKeyResult.PERFORMANCE_MEET,
                "reviewer_remarks": "OK",
            },
        )
        task.refresh_from_db()
        self.assertEqual(task.status, "DONE")

    def test_my_tasks_shows_ejada_kr_review_for_assigned_reviewer(self):
        kr = self._manual_kr_with_hou_reviewer()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        resp = hou_client.get(reverse("dashboard_home"))
        self.assertContains(resp, "Review Ejada evidence")
        self.assertContains(resp, reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan.pk}))
        self.assertContains(resp, f"?kr={kr.pk}")

    def test_central_audit_records_reviewer_actions(self):
        kr = self._committee_kr()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        hou_client.post(
            reverse(
                "ejada:staff_plan_kr_assign_reviewer",
                kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk},
            ),
            {"reviewer_user_id": self.user_hou.id},
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="EJADA_REVIEWER_ASSIGNED",
                entity_type="EjadaKeyResult",
                entity_id=str(kr.pk),
            ).exists()
        )

        hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "return_to_staff",
                "return_remarks": "Revise.",
            },
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="EJADA_KR_RETURNED",
                entity_type="EjadaKeyResult",
                entity_id=str(kr.pk),
            ).exists()
        )

        lec_client.post(
            reverse(
                "ejada:staff_plan_kr_upload_evidence",
                kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk},
            ),
            {
                "title": "More evidence",
                "file": SimpleUploadedFile("more.pdf", b"x", content_type="application/pdf"),
            },
        )
        lec_client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
        )
        kr.refresh_from_db()

        hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "mark_reviewed",
                "performance_level": EjadaKeyResult.PERFORMANCE_MEET,
                "reviewer_remarks": "Good",
            },
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="EJADA_KR_REVIEWED",
                entity_type="EjadaKeyResult",
                entity_id=str(kr.pk),
            ).exists()
        )

    def test_returned_task_is_rejected(self):
        kr = self._manual_kr_with_hou_reviewer()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        self._upload_and_submit(lec_client, kr)
        task = kr.review_task

        hou_client = Client()
        hou_client.force_login(self.user_hou)
        hou_client.post(
            reverse("ejada:reviewer_detail", kwargs={"kr_id": kr.pk}),
            {
                "action": "return_to_staff",
                "return_remarks": "Revise.",
            },
        )
        task.refresh_from_db()
        self.assertEqual(task.status, "REJECTED")
