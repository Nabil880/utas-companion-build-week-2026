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
from apps.ejada.workflow_tasks import TASK_TYPE_EJADA_HOU_STAFF_APPROVAL, TASK_TYPE_EJADA_KR_REVIEW
from apps.workflows.models import AuditLog, Task

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase2DTests(TestCase):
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
            username="ejada2d_hou", email="ejada2d_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada2d_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_hou_other = User.objects.create_user(
            username="ejada2d_hou_other", email="ejada2d_hou_other@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou_other,
            name="Other HoU",
            email="ejada2d_hou_other@example.com",
            role=cls.role_hou,
            unit="Electrical Engineering",
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_reviewer = User.objects.create_user(
            username="ejada2d_rev", email="ejada2d_rev@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_reviewer,
            name="Reviewer PC",
            email="ejada2d_rev@example.com",
            role=cls.role_pc,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Program Coordinator",
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada2d_lec", email="ejada2d_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer Two",
            email="ejada2d_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 2D cycle",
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

        cls.plan = EjadaStaffPlan.objects.get(
            cycle=cls.cycle, staff_profile__user=cls.user_lecturer
        )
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

    def _manual_kr(self, code="O1.2"):
        return EjadaKeyResult.objects.get(objective__staff_plan=self.plan, code=code)

    def _upload_and_submit(self, kr):
        client = Client()
        client.force_login(self.user_lecturer)
        client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
            {
                "title": "Evidence",
                "file": SimpleUploadedFile("ev.pdf", b"x", content_type="application/pdf"),
            },
        )
        client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
        )
        kr.refresh_from_db()

    def _mark_kr_reviewed(self, kr, reviewer=None, performance_level=EjadaKeyResult.PERFORMANCE_MEET):
        reviewer = reviewer or self.user_reviewer
        if kr.status not in (
            EjadaKeyResult.STATUS_SUBMITTED,
            EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION,
        ):
            kr.status = EjadaKeyResult.STATUS_SUBMITTED
        kr.reviewer_user = reviewer
        kr.reviewer_assignment_status = EjadaKeyResult.ASSIGNMENT_ASSIGNED
        kr.save(update_fields=["status", "reviewer_user", "reviewer_assignment_status"])
        review_services.mark_key_result_reviewed(
            kr=kr,
            actor=reviewer,
            performance_level=performance_level,
            reviewer_remarks="Reviewed in test.",
        )
        kr.refresh_from_db()

    def _make_plan_ready_for_hou(self):
        for kr in self._included_krs():
            self._upload_and_submit(kr)
            self._mark_kr_reviewed(kr)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL)

    def _return_kr_to_reviewer(self, kr, remarks="Please revise assessment."):
        return hou_decision_services.return_key_result_to_reviewer_by_hou(
            plan=self.plan,
            kr=kr,
            actor=self.user_hou,
            return_remarks=remarks,
        )

    def test_hou_can_return_reviewed_kr_to_assigned_reviewer_with_remarks(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        self._return_kr_to_reviewer(kr, "Adjust performance level.")
        kr.refresh_from_db()
        self.plan.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION)
        self.assertEqual(kr.hou_returned_to_reviewer_remarks, "Adjust performance level.")
        self.assertEqual(kr.reviewer_user_id, self.user_reviewer.id)
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_UNDER_REVIEW)

    def test_return_requires_remarks(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        with self.assertRaises(hou_decision_services.HouDecisionError):
            self._return_kr_to_reviewer(kr, "")

    def test_return_blocked_if_kr_not_reviewed(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        kr.status = EjadaKeyResult.STATUS_SUBMITTED
        kr.save(update_fields=["status"])
        with self.assertRaises(hou_decision_services.HouDecisionError):
            self._return_kr_to_reviewer(kr, "No.")

    def test_return_blocked_if_reviewer_user_missing(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        kr.reviewer_user = None
        kr.save(update_fields=["reviewer_user"])
        with self.assertRaises(hou_decision_services.HouDecisionError):
            self._return_kr_to_reviewer(kr, "No reviewer.")

    def test_staff_cannot_return_kr_to_reviewer(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.post(
            reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}),
            {
                "action": "return_to_reviewer",
                "kr_id": kr.pk,
                "return_remarks": "Staff attempt.",
            },
        )
        self.assertEqual(resp.status_code, 403)

    def test_unrelated_hou_cannot_return_kr_to_reviewer(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        client = Client()
        client.force_login(self.user_hou_other)
        resp = client.post(
            reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}),
            {
                "action": "return_to_reviewer",
                "kr_id": kr.pk,
                "return_remarks": "Out of scope.",
            },
        )
        self.assertEqual(resp.status_code, 403)

    def test_return_creates_one_kr_review_task(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        self._return_kr_to_reviewer(kr)
        tasks = Task.objects.filter(
            task_type=TASK_TYPE_EJADA_KR_REVIEW,
            assigned_to=self.user_reviewer,
            payload__key_result_id=kr.pk,
            status__in=("TODO", "DOING"),
        )
        self.assertEqual(tasks.count(), 1)

    def test_return_does_not_create_duplicate_reviewer_tasks(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        self._return_kr_to_reviewer(kr)
        from apps.ejada.workflow_tasks import create_review_task_for_kr

        create_review_task_for_kr(kr=kr, workflow=self.plan.cycle.workflow)
        tasks = Task.objects.filter(
            task_type=TASK_TYPE_EJADA_KR_REVIEW,
            assigned_to=self.user_reviewer,
            payload__key_result_id=kr.pk,
            status__in=("TODO", "DOING"),
        )
        self.assertEqual(tasks.count(), 1)

    def test_hou_approval_task_rejected_after_return_to_reviewer(self):
        self._make_plan_ready_for_hou()
        task = self.plan.hou_approval_task
        kr = self._included_krs()[0]
        self._return_kr_to_reviewer(kr)
        task.refresh_from_db()
        self.assertEqual(task.status, "REJECTED")

    def test_plan_becomes_not_ready_under_review_after_return(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        self._return_kr_to_reviewer(kr)
        self.plan.refresh_from_db()
        assessment = scoring_services.assess_plan_readiness(self.plan)
        self.assertFalse(assessment["ready"])
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_UNDER_REVIEW)

    def test_reviewer_workspace_shows_hou_returned_kr_and_remarks(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        self._return_kr_to_reviewer(kr, "Revise the assessment.")
        client = Client()
        client.force_login(self.user_reviewer)
        resp = client.get(reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan.pk}))
        self.assertContains(resp, "Head of Unit feedback")
        self.assertContains(resp, "Revise the assessment.")
        self.assertContains(resp, "Awaiting your revision")

    def test_reviewer_can_mark_returned_kr_reviewed_again(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        self._return_kr_to_reviewer(kr)
        client = Client()
        client.force_login(self.user_reviewer)
        resp = client.post(
            reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan.pk}),
            {
                "kr_id": kr.pk,
                "action": "mark_reviewed",
                "performance_level": EjadaKeyResult.PERFORMANCE_ABOVE,
                "reviewer_remarks": "Updated after HoU feedback.",
            },
        )
        self.assertEqual(resp.status_code, 302)
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_REVIEWED)
        self.assertEqual(kr.performance_level, EjadaKeyResult.PERFORMANCE_ABOVE)

    def test_readiness_recreates_hou_approval_task_after_re_review(self):
        self._make_plan_ready_for_hou()
        krs = self._included_krs()
        self._return_kr_to_reviewer(krs[0])
        client = Client()
        client.force_login(self.user_reviewer)
        client.post(
            reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": self.plan.pk}),
            {
                "kr_id": krs[0].pk,
                "action": "mark_reviewed",
                "performance_level": EjadaKeyResult.PERFORMANCE_MEET,
                "reviewer_remarks": "Re-reviewed.",
            },
        )
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL)
        open_hou_tasks = Task.objects.filter(
            task_type=TASK_TYPE_EJADA_HOU_STAFF_APPROVAL,
            payload__staff_plan_id=self.plan.pk,
            status__in=("TODO", "DOING"),
        )
        self.assertEqual(open_hou_tasks.count(), 1)

    def test_staff_workspace_hides_scores_and_hou_reviewer_remarks(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        self._return_kr_to_reviewer(kr, "Internal HoU note to reviewer.")
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertContains(resp, "Under reviewer revision")
        self.assertNotContains(resp, "Internal HoU note to reviewer")
        self.assertNotContains(resp, "Below Expectation")
        self.assertNotContains(resp, "Meet Expectation")
        self.assertNotContains(resp, "Above Expectation")

    def test_audit_records_hou_returned_kr_to_reviewer(self):
        self._make_plan_ready_for_hou()
        kr = self._included_krs()[0]
        self._return_kr_to_reviewer(kr, "Audit trail.")
        self.assertTrue(
            AuditLog.objects.filter(
                action="EJADA_HOU_RETURNED_KR_TO_REVIEWER",
                entity_type="EjadaKeyResult",
                entity_id=str(kr.pk),
            ).exists()
        )

    def test_hou_review_page_shows_return_to_reviewer_action(self):
        self._make_plan_ready_for_hou()
        client = Client()
        client.force_login(self.user_hou)
        resp = client.get(reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": self.plan.pk}))
        self.assertContains(resp, "Return to reviewer")
