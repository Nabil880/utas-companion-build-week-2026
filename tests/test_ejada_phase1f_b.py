from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan
from apps.ejada.services import hou_decision_services, review_services, scoring_services
from apps.ejada.workflow_tasks import TASK_TYPE_EJADA_HOU_STAFF_APPROVAL
from apps.workflows.models import AuditLog, Task

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase1FBTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada1fb_hou", email="ejada1fb_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada1fb_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_hou_other = User.objects.create_user(
            username="ejada1fb_hou_other", email="ejada1fb_hou_other@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou_other,
            name="Other HoU",
            email="ejada1fb_hou_other@example.com",
            role=cls.role_hou,
            unit="Electrical Engineering",
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada1fb_lec", email="ejada1fb_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer Two",
            email="ejada1fb_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 1FB cycle",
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

    def _included_krs(self):
        return list(scoring_services.included_key_results_qs(self.plan))

    def _mark_kr_reviewed(self, kr, performance_level=EjadaKeyResult.PERFORMANCE_MEET):
        kr.status = EjadaKeyResult.STATUS_SUBMITTED
        kr.reviewer_user = self.user_hou
        kr.reviewer_assignment_status = EjadaKeyResult.ASSIGNMENT_ASSIGNED
        kr.save(
            update_fields=[
                "status",
                "reviewer_user",
                "reviewer_assignment_status",
            ]
        )
        review_services.mark_key_result_reviewed(
            kr=kr,
            actor=self.user_hou,
            performance_level=performance_level,
            reviewer_remarks="Reviewed in test.",
            management_override=True,
        )
        kr.refresh_from_db()

    def _make_plan_ready_for_hou(self):
        for kr in self._included_krs():
            self._mark_kr_reviewed(kr)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL)

    def test_hou_can_approve_ready_staff_plan(self):
        self._make_plan_ready_for_hou()
        client = Client()
        client.force_login(self.user_hou)
        resp = client.post(
            reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}),
            {"action": "approve", "decision_remarks": "Well done."},
        )
        self.assertEqual(resp.status_code, 302)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_APPROVED)

    def test_approval_blocks_if_readiness_no_longer_ready(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        kr.status = EjadaKeyResult.STATUS_EVIDENCE_REQUIRED
        kr.save(update_fields=["status"])
        with self.assertRaises(hou_decision_services.HouDecisionError):
            hou_decision_services.approve_staff_plan_by_hou(
                plan=self.plan,
                actor=self.user_hou,
                decision_remarks="Should fail",
            )

    def test_approval_stores_approved_by_and_approved_at(self):
        self._make_plan_ready_for_hou()
        hou_decision_services.approve_staff_plan_by_hou(
            plan=self.plan,
            actor=self.user_hou,
            decision_remarks="Approved.",
        )
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.approved_by_id, self.user_hou.id)
        self.assertIsNotNone(self.plan.approved_at)

    def test_approval_stores_final_index_preview_snapshot(self):
        self._make_plan_ready_for_hou()
        preview = scoring_services.compute_plan_preview(self.plan)
        hou_decision_services.approve_staff_plan_by_hou(
            plan=self.plan,
            actor=self.user_hou,
        )
        self.plan.refresh_from_db()
        self.assertIsNotNone(self.plan.final_index_preview)
        self.assertEqual(
            self.plan.final_index_preview.quantize(Decimal("0.01")),
            preview["plan_index"].quantize(Decimal("0.01")),
        )
        self.assertIsNotNone(self.plan.final_index_snapshot_at)

    def test_approval_completes_hou_approval_task(self):
        self._make_plan_ready_for_hou()
        task = self.plan.hou_approval_task
        hou_decision_services.approve_staff_plan_by_hou(plan=self.plan, actor=self.user_hou)
        task.refresh_from_db()
        self.assertEqual(task.status, "DONE")

    def test_staff_cannot_approve_own_plan(self):
        self._make_plan_ready_for_hou()
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.post(
            reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}),
            {"action": "approve"},
        )
        self.assertEqual(resp.status_code, 403)

    def test_unrelated_hou_cannot_approve_out_of_scope_plan(self):
        self._make_plan_ready_for_hou()
        client = Client()
        client.force_login(self.user_hou_other)
        resp = client.post(
            reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}),
            {"action": "approve"},
        )
        self.assertEqual(resp.status_code, 403)

    def test_hou_can_return_ready_staff_plan_with_remarks(self):
        self._make_plan_ready_for_hou()
        client = Client()
        client.force_login(self.user_hou)
        resp = client.post(
            reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}),
            {"action": "return_to_staff", "return_remarks": "Please revise evidence."},
        )
        self.assertEqual(resp.status_code, 302)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_RETURNED)
        self.assertEqual(self.plan.hou_return_remarks, "Please revise evidence.")

    def test_return_requires_remarks(self):
        self._make_plan_ready_for_hou()
        with self.assertRaises(hou_decision_services.HouDecisionError):
            hou_decision_services.return_staff_plan_by_hou(
                plan=self.plan,
                actor=self.user_hou,
                return_remarks="",
            )

    def test_returned_plan_shows_hou_return_remarks_to_staff(self):
        self._make_plan_ready_for_hou()
        hou_decision_services.return_staff_plan_by_hou(
            plan=self.plan,
            actor=self.user_hou,
            return_remarks="Revise your evidence pack.",
        )
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Returned by Head of Unit")
        self.assertContains(resp, "Revise your evidence pack.")

    def test_returned_plan_can_reenter_review_without_reopening_confirmation(self):
        self._make_plan_ready_for_hou()
        confirmed_at = self.plan.confirmed_at
        hou_decision_services.return_staff_plan_by_hou(
            plan=self.plan,
            actor=self.user_hou,
            return_remarks="Update and resubmit.",
        )
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.confirmed_at, confirmed_at)
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertNotContains(resp, "Confirm objectives")

        for kr in self._included_krs():
            self._mark_kr_reviewed(kr)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL)

    def test_approved_plan_blocks_evidence_upload_and_submit(self):
        self._make_plan_ready_for_hou()
        hou_decision_services.approve_staff_plan_by_hou(plan=self.plan, actor=self.user_hou)
        kr = self._included_krs()[0]
        client = Client()
        client.force_login(self.user_lecturer)
        upload_resp = client.post(
            reverse(
                "ejada:staff_plan_kr_upload_evidence",
                kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk},
            ),
            {
                "title": "Blocked",
                "file": SimpleUploadedFile("x.pdf", b"x", content_type="application/pdf"),
            },
        )
        self.assertEqual(upload_resp.status_code, 403)
        submit_resp = client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
        )
        self.assertEqual(submit_resp.status_code, 403)

    def test_audit_records_hou_approved(self):
        self._make_plan_ready_for_hou()
        hou_decision_services.approve_staff_plan_by_hou(plan=self.plan, actor=self.user_hou)
        self.assertTrue(
            AuditLog.objects.filter(
                action="EJADA_HOU_APPROVED_STAFF_PLAN",
                entity_type="EjadaStaffPlan",
                entity_id=str(self.plan.pk),
            ).exists()
        )

    def test_audit_records_hou_returned(self):
        self._make_plan_ready_for_hou()
        hou_decision_services.return_staff_plan_by_hou(
            plan=self.plan,
            actor=self.user_hou,
            return_remarks="Try again.",
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="EJADA_HOU_RETURNED_STAFF_PLAN",
                entity_type="EjadaStaffPlan",
                entity_id=str(self.plan.pk),
            ).exists()
        )

    def test_return_rejects_hou_approval_task(self):
        self._make_plan_ready_for_hou()
        task = self.plan.hou_approval_task
        hou_decision_services.return_staff_plan_by_hou(
            plan=self.plan,
            actor=self.user_hou,
            return_remarks="Revise.",
        )
        task.refresh_from_db()
        self.assertEqual(task.status, "REJECTED")

    def test_cycle_dashboard_shows_approved_and_returned_counts(self):
        self._make_plan_ready_for_hou()
        hou_decision_services.approve_staff_plan_by_hou(plan=self.plan, actor=self.user_hou)

        client = Client()
        client.force_login(self.user_hou)
        resp = client.get(reverse("ejada:cycle_detail", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Approved staff plans")
        self.assertContains(resp, ">1<")

    def test_new_hou_task_created_when_plan_becomes_ready_again(self):
        self._make_plan_ready_for_hou()
        first_task_id = self.plan.hou_approval_task_id
        hou_decision_services.return_staff_plan_by_hou(
            plan=self.plan,
            actor=self.user_hou,
            return_remarks="Revise.",
        )
        for kr in self._included_krs():
            self._mark_kr_reviewed(kr)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL)
        self.assertNotEqual(self.plan.hou_approval_task_id, first_task_id)
        tasks = Task.objects.filter(
            workflow=self.cycle.workflow,
            task_type=TASK_TYPE_EJADA_HOU_STAFF_APPROVAL,
            payload__staff_plan_id=self.plan.pk,
        )
        self.assertEqual(tasks.filter(status="TODO").count(), 1)
