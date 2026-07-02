from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.ejada.models import EjadaCycle, EjadaEvidence, EjadaKeyResult, EjadaKeyResultTemplate, EjadaStaffPlan
from apps.workflows.models import AuditLog

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_DEPT = "Engineering & Technology"


class EjadaPhase1EATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ejada_role_templates", stdout=StringIO())

        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.user_hou = User.objects.create_user(
            username="ejada1ea_hou", email="ejada1ea_hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="ejada1ea_hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Head of Unit",
        )

        cls.user_lecturer = User.objects.create_user(
            username="ejada1ea_lec", email="ejada1ea_lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer Two",
            email="ejada1ea_lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.user_other = User.objects.create_user(
            username="ejada1ea_other", email="ejada1ea_other@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_other,
            name="Other Lecturer",
            email="ejada1ea_other@example.com",
            role=cls.role_lecturer,
            unit="Electrical Engineering",
            department=SHARED_DEPT,
            branch="Muscat",
            designation="Lecturer",
        )

        cls.cycle = EjadaCycle.objects.create(
            title="Ejada 1EA cycle",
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

    def _manual_kr(self):
        return (
            EjadaKeyResult.objects.filter(
                objective__staff_plan=self.plan,
                evidence_mode=EjadaKeyResultTemplate.EVIDENCE_MANUAL,
                selected_by_staff=True,
            )
            .exclude(status=EjadaKeyResult.STATUS_NOT_APPLICABLE)
            .order_by("sort_order", "pk")
            .first()
        )

    def _unselected_optional_kr(self):
        return (
            EjadaKeyResult.objects.filter(
                objective__staff_plan=self.plan,
                contributes_to_optional_pool=True,
                status=EjadaKeyResult.STATUS_NOT_APPLICABLE,
            )
            .order_by("sort_order", "pk")
            .first()
        )

    def test_staff_can_upload_evidence_to_own_manual_kr(self):
        kr = self._manual_kr()
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
            {
                "title": "Teaching portfolio excerpt",
                "description": "Sample upload",
                "file": SimpleUploadedFile("portfolio.pdf", b"pdf-content", content_type="application/pdf"),
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(EjadaEvidence.objects.filter(key_result=kr, title="Teaching portfolio excerpt").exists())
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_EVIDENCE_REQUIRED)

    def test_staff_cannot_upload_to_another_staff_kr(self):
        kr = self._manual_kr()
        client = Client()
        client.force_login(self.user_other)
        resp = client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
            {
                "title": "Blocked",
                "file": SimpleUploadedFile("x.pdf", b"x", content_type="application/pdf"),
            },
        )
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(EjadaEvidence.objects.filter(key_result=kr).exists())

    def test_staff_cannot_upload_to_not_applicable_kr(self):
        kr = self._unselected_optional_kr()
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
            {
                "title": "Blocked",
                "file": SimpleUploadedFile("x.pdf", b"x", content_type="application/pdf"),
            },
        )
        self.assertEqual(resp.status_code, 403)

    def test_manual_kr_cannot_be_submitted_without_evidence(self):
        kr = self._manual_kr()
        client = Client()
        client.force_login(self.user_lecturer)
        resp = client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        kr.refresh_from_db()
        self.assertNotEqual(kr.status, EjadaKeyResult.STATUS_SUBMITTED)

    def test_manual_kr_can_be_submitted_after_evidence_exists(self):
        kr = self._manual_kr()
        client = Client()
        client.force_login(self.user_lecturer)
        client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
            {
                "title": "Evidence file",
                "file": SimpleUploadedFile("evidence.pdf", b"content", content_type="application/pdf"),
            },
        )
        resp = client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
        )
        self.assertEqual(resp.status_code, 302)
        kr.refresh_from_db()
        self.assertEqual(kr.status, EjadaKeyResult.STATUS_SUBMITTED)

    def test_plan_status_updates_after_kr_submission(self):
        kr = self._manual_kr()
        client = Client()
        client.force_login(self.user_lecturer)
        client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
            {
                "title": "Evidence file",
                "file": SimpleUploadedFile("evidence.pdf", b"content", content_type="application/pdf"),
            },
        )
        client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
        )
        self.plan.refresh_from_db()
        self.assertIn(
            self.plan.status,
            (EjadaStaffPlan.STATUS_EVIDENCE_NEEDED, EjadaStaffPlan.STATUS_UNDER_REVIEW),
        )

    def test_evidence_upload_writes_audit_log(self):
        kr = self._manual_kr()
        client = Client()
        client.force_login(self.user_lecturer)
        client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
            {
                "title": "Audit evidence",
                "file": SimpleUploadedFile("audit.pdf", b"content", content_type="application/pdf"),
            },
        )
        evidence = EjadaEvidence.objects.get(key_result=kr, title="Audit evidence")
        audit = AuditLog.objects.filter(
            action="EJADA_EVIDENCE_UPLOADED",
            entity_type="EjadaEvidence",
            entity_id=str(evidence.pk),
        )
        self.assertEqual(audit.count(), 1)

    def test_kr_submit_writes_audit_log(self):
        kr = self._manual_kr()
        client = Client()
        client.force_login(self.user_lecturer)
        client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
            {
                "title": "Evidence file",
                "file": SimpleUploadedFile("evidence.pdf", b"content", content_type="application/pdf"),
            },
        )
        client.post(
            reverse("ejada:staff_plan_kr_submit", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
        )
        audit = AuditLog.objects.filter(
            action="EJADA_KR_SUBMITTED",
            entity_type="EjadaKeyResult",
            entity_id=str(kr.pk),
        )
        self.assertEqual(audit.count(), 1)

    def test_hou_can_view_evidence_in_read_only_workspace(self):
        kr = self._manual_kr()
        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        lec_client.post(
            reverse("ejada:staff_plan_kr_upload_evidence", kwargs={"plan_id": self.plan.pk, "kr_id": kr.pk}),
            {
                "title": "Visible evidence",
                "file": SimpleUploadedFile("visible.pdf", b"content", content_type="application/pdf"),
            },
        )
        hou_client = Client()
        hou_client.force_login(self.user_hou)
        resp = hou_client.get(reverse("ejada:staff_plan_detail", kwargs={"plan_id": self.plan.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Visible evidence")
        self.assertContains(resp, "Read-only view for Head of Unit")
        self.assertNotContains(resp, "Upload evidence")
