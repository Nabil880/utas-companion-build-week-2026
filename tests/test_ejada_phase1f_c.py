from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan
from apps.ejada.services import (
    cycle_closure_services,
    hou_decision_services,
    plan_services,
    review_services,
    scoring_services,
)
from apps.ejada.workflow_tasks import TASK_TYPE_EJADA_STAFF_CONFIRM
from apps.workflows.models import AuditLog, Task

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase1FCTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada1fc_hou", email="ejada1fc_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada1fc_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_hou_other = User.objects.create_user(
            username="ejada1fc_hou_other",
            email="ejada1fc_hou_other@example.com",
            password="testpass123",
        )
        StaffProfile.objects.create(
            user=cls.user_hou_other,
            name="Other HoU",
            email="ejada1fc_hou_other@example.com",
            role=cls.role_hou,
            unit="Electrical Engineering",
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada1fc_lec", email="ejada1fc_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer Two",
            email="ejada1fc_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 1FC cycle",
            academic_year="2025-26",
            semester="Fall 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=cls.user_hou,
        )

        hou_client = Client()
        hou_client.force_login(cls.user_hou)
        hou_client.post(reverse("ejada:cycle_issue_objectives", kwargs={"pk": cls.cycle.pk}))

        EjadaStaffPlan.objects.filter(
            cycle=cls.cycle,
            staff_profile__user=cls.user_hou,
        ).delete()
        Task.objects.filter(
            workflow=cls.cycle.workflow,
            assigned_to=cls.user_hou,
            status__in=("TODO", "DOING"),
        ).update(status="REJECTED", completed_at=timezone.now())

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

    def _included_krs(self, plan=None):
        plan = plan or self.plan
        return list(scoring_services.included_key_results_qs(plan))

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

    def _approve_plan(self, plan=None):
        plan = plan or self.plan
        owner = plan.staff_profile.user
        if not plan.confirmed_at and owner:
            self._confirm_plan(plan, owner)
        for kr in self._included_krs(plan):
            self._mark_kr_reviewed(kr)
        plan.refresh_from_db()
        scoring_services.refresh_plan_hou_readiness(plan, actor=self.user_hou)
        plan.refresh_from_db()
        hou_decision_services.approve_staff_plan_by_hou(
            plan=plan,
            actor=self.user_hou,
            decision_remarks="Approved for lock test.",
        )
        plan.refresh_from_db()
        Task.objects.filter(
            workflow=self.cycle.workflow,
            task_type__in=cycle_closure_services.EJADA_OPEN_TASK_TYPES,
            status__in=("TODO", "DOING"),
        ).update(status="DONE", completed_at=timezone.now())
        self.cycle.refresh_from_db()

    def _approve_all_plans_in_cycle(self):
        for plan in EjadaStaffPlan.objects.filter(cycle=self.cycle).select_related(
            "staff_profile__user"
        ):
            self._approve_plan(plan)
        self.cycle.refresh_from_db()

    def test_cycle_cannot_lock_with_no_staff_plans(self):
        empty_cycle = EjadaCycle.objects.create(
            title="Empty cycle",
            academic_year="2025-26",
            semester="Spring 2025-26",
            unit=SHARED_UNIT,
            branch="Muscat",
            created_by=self.user_hou,
        )
        assessment = cycle_closure_services.assess_cycle_lock_eligibility(empty_cycle)
        self.assertFalse(assessment["eligible"])
        with self.assertRaises(cycle_closure_services.CycleClosureError):
            cycle_closure_services.lock_ejada_cycle(
                cycle=empty_cycle,
                actor=self.user_hou,
            )

    def test_cycle_cannot_lock_when_staff_plan_not_approved(self):
        assessment = cycle_closure_services.assess_cycle_lock_eligibility(self.cycle)
        self.assertFalse(assessment["eligible"])
        self.assertGreater(assessment["pending_count"], 0)
        with self.assertRaises(cycle_closure_services.CycleClosureError):
            cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)

    def test_cycle_cannot_lock_when_open_ejada_tasks_remain(self):
        self._approve_all_plans_in_cycle()
        task = Task.objects.filter(
            workflow=self.cycle.workflow,
            task_type=TASK_TYPE_EJADA_STAFF_CONFIRM,
            status="TODO",
        ).first()
        if task:
            task.status = "TODO"
            task.completed_at = None
            task.save(update_fields=["status", "completed_at", "updated_at"])
        else:
            Task.objects.create(
                workflow=self.cycle.workflow,
                task_type=TASK_TYPE_EJADA_STAFF_CONFIRM,
                title="Stale confirm task",
                status="TODO",
                assigned_to=self.user_lecturer,
                payload={"staff_plan_id": self.plan.pk, "ejada_cycle_id": self.cycle.pk},
            )

        assessment = cycle_closure_services.assess_cycle_lock_eligibility(self.cycle)
        self.assertFalse(assessment["eligible"])
        self.assertGreater(assessment["open_task_count"], 0)
        with self.assertRaises(cycle_closure_services.CycleClosureError):
            cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)

    def test_hou_can_lock_when_all_approved_and_no_open_tasks(self):
        self._approve_all_plans_in_cycle()
        locked = cycle_closure_services.lock_ejada_cycle(
            cycle=self.cycle,
            actor=self.user_hou,
            closure_remarks="Cycle complete.",
        )
        self.assertEqual(locked.status, EjadaCycle.STATUS_APPROVED_LOCKED)
        self.assertEqual(locked.locked_by_id, self.user_hou.id)
        self.assertIsNotNone(locked.locked_at)
        self.assertEqual(locked.closure_remarks, "Cycle complete.")

    def test_lock_via_cycle_detail_view(self):
        self._approve_all_plans_in_cycle()
        client = Client()
        client.force_login(self.user_hou)
        resp = client.post(
            reverse("ejada:cycle_lock", kwargs={"pk": self.cycle.pk}),
            {"closure_remarks": "Locked from UI."},
        )
        self.assertEqual(resp.status_code, 302)
        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.status, EjadaCycle.STATUS_APPROVED_LOCKED)

    def test_locked_cycle_blocks_evidence_upload_and_submit(self):
        self._approve_all_plans_in_cycle()
        cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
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

    def test_locked_cycle_blocks_reviewer_decisions(self):
        self._approve_all_plans_in_cycle()
        cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
        kr = self._included_krs()[0]
        kr.status = EjadaKeyResult.STATUS_SUBMITTED
        kr.reviewer_user = self.user_hou
        kr.save(update_fields=["status", "reviewer_user"])
        with self.assertRaises(review_services.ReviewError):
            review_services.mark_key_result_reviewed(
                kr=kr,
                actor=self.user_hou,
                performance_level=EjadaKeyResult.PERFORMANCE_MEET,
                management_override=True,
            )

    def test_locked_cycle_blocks_hou_staff_plan_decisions(self):
        self._approve_all_plans_in_cycle()
        cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
        self.plan.status = EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL
        self.plan.save(update_fields=["status", "updated_at"])
        with self.assertRaises(hou_decision_services.HouDecisionError):
            hou_decision_services.approve_staff_plan_by_hou(plan=self.plan, actor=self.user_hou)
        with self.assertRaises(hou_decision_services.HouDecisionError):
            hou_decision_services.return_staff_plan_by_hou(
                plan=self.plan,
                actor=self.user_hou,
                return_remarks="Should fail.",
            )

    def test_locked_cycle_blocks_issuing_objectives(self):
        self._approve_all_plans_in_cycle()
        cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
        with self.assertRaises(ValueError):
            plan_services.issue_objectives_for_cycle(cycle=self.cycle, actor=self.user_hou)

    def test_staff_cannot_lock_cycle(self):
        self._approve_all_plans_in_cycle()
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.post(reverse("ejada:cycle_lock", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_out_of_scope_hou_cannot_lock_cycle(self):
        self._approve_all_plans_in_cycle()
        client = Client()
        client.force_login(self.user_hou_other)
        resp = client.post(reverse("ejada:cycle_lock", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_hou_can_archive_locked_cycle(self):
        self._approve_all_plans_in_cycle()
        cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
        archived = cycle_closure_services.archive_ejada_cycle(
            cycle=self.cycle,
            actor=self.user_hou,
            archive_remarks="Archive for records.",
        )
        self.assertEqual(archived.status, EjadaCycle.STATUS_ARCHIVED)
        self.assertEqual(archived.archived_by_id, self.user_hou.id)
        self.assertIsNotNone(archived.archived_at)
        self.assertEqual(archived.archive_remarks, "Archive for records.")

    def test_archive_blocked_before_lock(self):
        self._approve_all_plans_in_cycle()
        with self.assertRaises(cycle_closure_services.CycleClosureError):
            cycle_closure_services.archive_ejada_cycle(cycle=self.cycle, actor=self.user_hou)

    def test_archived_cycle_remains_visible_in_previous_cycles(self):
        self._approve_all_plans_in_cycle()
        cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
        cycle_closure_services.archive_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:my_plan_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Previous plans")
        self.assertContains(resp, self.cycle.display_title)

    def test_audit_records_cycle_locked(self):
        self._approve_all_plans_in_cycle()
        cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
        self.assertTrue(
            AuditLog.objects.filter(
                action="EJADA_CYCLE_LOCKED",
                entity_type="EjadaCycle",
                entity_id=str(self.cycle.pk),
            ).exists()
        )

    def test_audit_records_cycle_archived(self):
        self._approve_all_plans_in_cycle()
        cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
        cycle_closure_services.archive_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
        self.assertTrue(
            AuditLog.objects.filter(
                action="EJADA_CYCLE_ARCHIVED",
                entity_type="EjadaCycle",
                entity_id=str(self.cycle.pk),
            ).exists()
        )

    def test_cycle_detail_shows_lock_eligibility_summary(self):
        client = Client()
        client.force_login(self.user_hou)
        resp = client.get(reverse("ejada:cycle_detail", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Cycle completion")
        self.assertContains(resp, "Approved staff plans")

    def test_staff_workspace_shows_locked_cycle_status(self):
        self._approve_all_plans_in_cycle()
        cycle_closure_services.lock_ejada_cycle(cycle=self.cycle, actor=self.user_hou)
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Approved and locked")
        self.assertContains(resp, "read-only")
