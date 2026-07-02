from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaObjective, EjadaStaffPlan
from apps.ejada.services import review_services, scoring_services
from apps.ejada.workflow_tasks import TASK_TYPE_EJADA_HOU_STAFF_APPROVAL
from apps.workflows.models import AuditLog, Task

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase1FATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada1fa_hou", email="ejada1fa_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada1fa_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada1fa_lec", email="ejada1fa_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer Two",
            email="ejada1fa_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.user_other = User.objects.create_user(
            username="ejada1fa_other", email="ejada1fa_other@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_other,
            name="Other Lecturer",
            email="ejada1fa_other@example.com",
            role=cls.role_lecturer,
            unit="Electrical Engineering",
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 1FA cycle",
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

    def _objective_o1(self):
        return EjadaObjective.objects.get(staff_plan=self.plan, title__startswith="Provide quality")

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

    def _review_all_included_krs(self):
        for kr in self._included_krs():
            self._mark_kr_reviewed(kr)
        self.plan.refresh_from_db()

    def test_scoring_preview_computes_objective_index_from_reviewed_krs(self):
        o1 = self._objective_o1()
        kr12 = EjadaKeyResult.objects.get(objective=o1, code="O1.2")
        kr13 = EjadaKeyResult.objects.get(objective=o1, code="O1.3")
        self._mark_kr_reviewed(kr12, EjadaKeyResult.PERFORMANCE_ABOVE)
        self._mark_kr_reviewed(kr13, EjadaKeyResult.PERFORMANCE_MEET)

        preview = scoring_services.compute_objective_preview(o1, self._included_krs())
        expected = (Decimal("15") * Decimal("2") + Decimal("5") * Decimal("1")) / Decimal("40")
        self.assertEqual(preview["index"].quantize(Decimal("0.01")), expected.quantize(Decimal("0.01")))

    def test_scoring_preview_excludes_not_applicable_krs(self):
        optional_na = EjadaKeyResult.objects.filter(
            objective__staff_plan=self.plan,
            status=EjadaKeyResult.STATUS_NOT_APPLICABLE,
        ).count()
        self.assertGreater(optional_na, 0)
        included = self._included_krs()
        self.assertFalse(any(kr.status == EjadaKeyResult.STATUS_NOT_APPLICABLE for kr in included))

    def test_readiness_validates_optional_selected_weight(self):
        optional = EjadaObjective.objects.get(
            staff_plan=self.plan,
            title__contains="Section",
        )
        selected = optional.key_results.filter(selected_by_staff=True).first()
        selected.weight = Decimal("5.00")
        selected.save(update_fields=["weight"])
        readiness = scoring_services.assess_plan_readiness(self.plan)
        self.assertEqual(readiness["readiness"], scoring_services.READINESS_WEIGHT_MISMATCH)

    def test_plan_not_ready_when_selected_kr_unsubmitted(self):
        readiness = scoring_services.assess_plan_readiness(self.plan)
        self.assertEqual(readiness["readiness"], scoring_services.READINESS_UNSUBMITTED)
        self.assertGreater(readiness["unsubmitted_count"], 0)

    def test_plan_not_ready_when_selected_kr_submitted_not_reviewed(self):
        included = self._included_krs()
        for kr in included:
            kr.status = EjadaKeyResult.STATUS_SUBMITTED
            kr.save(update_fields=["status"])
        included[0].status = EjadaKeyResult.STATUS_SUBMITTED
        included[0].save(update_fields=["status"])
        self.plan.status = EjadaStaffPlan.STATUS_UNDER_REVIEW
        self.plan.save(update_fields=["status"])
        readiness = scoring_services.assess_plan_readiness(self.plan)
        self.assertEqual(readiness["readiness"], scoring_services.READINESS_PENDING_REVIEW)

    def test_plan_not_ready_when_selected_kr_returned(self):
        kr = self._included_krs()[0]
        kr.status = EjadaKeyResult.STATUS_RETURNED
        kr.save(update_fields=["status"])
        readiness = scoring_services.assess_plan_readiness(self.plan)
        self.assertEqual(readiness["readiness"], scoring_services.READINESS_RETURNED)

    def test_plan_becomes_awaiting_hou_approval_when_all_reviewed(self):
        self._review_all_included_krs()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL)

    def test_readiness_audit_written_once(self):
        self._review_all_included_krs()
        scoring_services.refresh_plan_hou_readiness(self.plan, actor=self.user_hou)
        audits = AuditLog.objects.filter(
            action="EJADA_STAFF_PLAN_READY_FOR_HOU_REVIEW",
            entity_type="EjadaStaffPlan",
            entity_id=str(self.plan.pk),
        )
        self.assertEqual(audits.count(), 1)

    def test_hou_review_task_created_once_when_plan_becomes_ready(self):
        self._review_all_included_krs()
        tasks = Task.objects.filter(
            workflow=self.cycle.workflow,
            task_type=TASK_TYPE_EJADA_HOU_STAFF_APPROVAL,
            payload__staff_plan_id=self.plan.pk,
        )
        self.assertEqual(tasks.count(), 1)
        self.assertEqual(self.plan.hou_approval_task_id, tasks.get().pk)

        scoring_services.refresh_plan_hou_readiness(self.plan, actor=self.user_hou)
        self.assertEqual(tasks.count(), 1)

    def test_hou_review_task_deep_links_to_hou_review_page(self):
        self._review_all_included_krs()
        task = self.plan.hou_approval_task
        client = Client()
        client.force_login(self.user_hou)
        resp = client.get(reverse("task_detail", kwargs={"task_id": task.pk}))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            resp.url,
            reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}),
        )

    def test_staff_cannot_access_hou_review_page(self):
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_reviewer_without_hou_permission_cannot_access_hou_review_page(self):
        kr = self._included_krs()[0]
        kr.reviewer_user = self.user_other
        kr.save(update_fields=["reviewer_user"])
        client = Client()
        client.force_login(self.user_other)
        resp = client.get(reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_cycle_dashboard_shows_awaiting_hou_review_count(self):
        self._review_all_included_krs()
        client = Client()
        client.force_login(self.user_hou)
        resp = client.get(reverse("ejada:cycle_detail", kwargs={"pk": self.plan.cycle_id}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Awaiting HoU approval")
        self.assertContains(resp, ">1<")

    def test_hou_review_page_shows_performance_index_preview(self):
        self._review_all_included_krs()
        client = Client()
        client.force_login(self.user_hou)
        resp = client.get(reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Performance index preview")
        self.assertContains(resp, "not an official final rating")

    def test_staff_workspace_shows_awaiting_hou_review_status(self):
        self._review_all_included_krs()
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "awaiting Head of Unit review")
