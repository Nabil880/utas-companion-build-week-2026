"""Phase 2: HoU / HoD approval and return workflow."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.certificates.models import (
    CertificateActionLog,
    CertificateRecipient,
    CertificateRequest,
)
from apps.workflows.models import AuditLog

from tests.certificates_test_helpers import ensure_saved_signature

User = get_user_model()

U = "Computer Engineering"
DEPT = "Engineering & Technology"


class CertificatesPhase2WorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})

        cls.user_hr = User.objects.create_user(
            username="p2_hr", email="p2hr@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hr,
            name="HR",
            email="p2hr@example.com",
            role=cls.role_hr,
            unit=U,
            department=DEPT,
        )

        cls.user_hou = User.objects.create_user(
            username="p2_hou", email="p2hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU",
            email="p2hou@example.com",
            role=cls.role_hou,
            unit=U,
            department=DEPT,
        )

        cls.user_hou_other = User.objects.create_user(
            username="p2_hou_other", email="p2houo@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou_other,
            name="HoU Other",
            email="p2houo@example.com",
            role=cls.role_hou,
            unit="Physics Unit",
            department=DEPT,
        )

        cls.user_hod = User.objects.create_user(
            username="p2_hod", email="p2hod@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hod,
            name="HoD",
            email="p2hod@example.com",
            role=cls.role_hod,
            unit="Other",
            department=DEPT,
        )

        cls.user_hod_other = User.objects.create_user(
            username="p2_hod_other", email="p2hodo@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hod_other,
            name="HoD Other Dept",
            email="p2hodo@example.com",
            role=cls.role_hod,
            unit="X",
            department="Science & Technology",
        )

        ensure_saved_signature(cls.user_hou)
        ensure_saved_signature(cls.user_hod)

    def _base_req(self, **kwargs):
        defaults = dict(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot=UtasBranch.MUSCAT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Event",
            event_date=date(2026, 4, 10),
            certificate_date=date(2026, 4, 18),
            lecture_or_topic_title="Invited talk",
        )
        defaults.update(kwargs)
        return CertificateRequest.objects.create(**defaults)

    def test_hou_approves_same_unit_submitted(self):
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        CertificateRecipient.objects.create(request=req, full_name="A", display_order=0)

        c = Client()
        c.force_login(self.user_hou)
        r = c.post(reverse("certificates:hou_approve", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)
        self.assertEqual(req.hou_reviewer_id, self.user_hou.id)
        self.assertIsNotNone(req.hou_approved_at)
        self.assertTrue(
            CertificateActionLog.objects.filter(request=req, action="HOU_APPROVED").exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                entity_type="CertificateRequest",
                entity_id=str(req.pk),
                action="CERTIFICATE_REQUEST_HOU_APPROVED",
            ).exists()
        )

    def test_hou_cannot_approve_other_unit(self):
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        CertificateRecipient.objects.create(request=req, full_name="A", display_order=0)

        c = Client()
        c.force_login(self.user_hou_other)
        r = c.post(reverse("certificates:hou_approve", args=[req.pk]))
        self.assertEqual(r.status_code, 403)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.SUBMITTED_TO_HOU)

    def test_hou_return_requires_remarks(self):
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        CertificateRecipient.objects.create(request=req, full_name="A", display_order=0)

        c = Client()
        c.force_login(self.user_hou)
        before_n = CertificateActionLog.objects.filter(request=req).count()
        r = c.post(reverse("certificates:hou_return", args=[req.pk]), {"remarks": "   "})
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.SUBMITTED_TO_HOU)
        self.assertEqual(CertificateActionLog.objects.filter(request=req).count(), before_n)

        r2 = c.post(
            reverse("certificates:hou_return", args=[req.pk]),
            {"remarks": "Fix the date."},
        )
        self.assertEqual(r2.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.RETURNED_BY_HOU)
        log = CertificateActionLog.objects.filter(request=req, action="RETURNED_BY_HOU").first()
        self.assertIsNotNone(log)
        self.assertIn("Fix the date", log.remarks)
        self.assertTrue(
            AuditLog.objects.filter(
                entity_type="CertificateRequest",
                entity_id=str(req.pk),
                action="CERTIFICATE_REQUEST_RETURNED_BY_HOU",
            ).exists()
        )

    def test_hod_approves_same_department(self):
        req = self._base_req(status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)
        CertificateRecipient.objects.create(request=req, full_name="A", display_order=0)
        req.hou_reviewer = self.user_hou
        req.save(update_fields=["hou_reviewer"])

        c = Client()
        c.force_login(self.user_hod)
        r = c.post(reverse("certificates:hod_approve", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.COMPLETED)
        self.assertEqual(req.hod_reviewer_id, self.user_hod.id)
        self.assertIsNotNone(req.completed_at)
        self.assertTrue(
            AuditLog.objects.filter(
                entity_type="CertificateRequest",
                entity_id=str(req.pk),
                action="CERTIFICATE_REQUEST_HOD_APPROVED",
            ).exists()
        )

    def test_hod_cannot_approve_other_department(self):
        req = self._base_req(status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)
        CertificateRecipient.objects.create(request=req, full_name="A", display_order=0)

        c = Client()
        c.force_login(self.user_hod_other)
        r = c.post(reverse("certificates:hod_approve", args=[req.pk]))
        self.assertEqual(r.status_code, 403)

    def test_hod_return_requires_remarks(self):
        req = self._base_req(status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)
        CertificateRecipient.objects.create(request=req, full_name="A", display_order=0)

        c = Client()
        c.force_login(self.user_hod)
        r = c.post(reverse("certificates:hod_return", args=[req.pk]), {"remarks": ""})
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)

        c.post(
            reverse("certificates:hod_return", args=[req.pk]),
            {"remarks": "Adjust wording."},
        )
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.RETURNED_BY_HOD)
        self.assertTrue(
            AuditLog.objects.filter(
                entity_type="CertificateRequest",
                entity_id=str(req.pk),
                action="CERTIFICATE_REQUEST_RETURNED_BY_HOD",
            ).exists()
        )

    def test_requester_resubmit_returned_and_completed_read_only(self):
        req = self._base_req(status=CertificateRequest.Status.RETURNED_BY_HOU)
        CertificateRecipient.objects.create(request=req, full_name="A", display_order=0)

        c = Client()
        c.force_login(self.user_hr)
        r = c.post(reverse("certificates:submit", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.SUBMITTED_TO_HOU)

        c.force_login(self.user_hou)
        c.post(reverse("certificates:hou_approve", args=[req.pk]))
        req.refresh_from_db()
        c.force_login(self.user_hod)
        c.post(reverse("certificates:hod_approve", args=[req.pk]))
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.COMPLETED)

        c.force_login(self.user_hr)
        self.assertEqual(c.get(reverse("certificates:edit", args=[req.pk])).status_code, 403)

    def test_my_tasks_surfaces_hou_hod_requester(self):
        req_hou = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        CertificateRecipient.objects.create(request=req_hou, full_name="A", display_order=0)

        req_hod = self._base_req(status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)
        CertificateRecipient.objects.create(request=req_hod, full_name="B", display_order=0)

        req_ret = self._base_req(status=CertificateRequest.Status.RETURNED_BY_HOU)
        CertificateRecipient.objects.create(request=req_ret, full_name="C", display_order=0)

        hou_cli = Client()
        hou_cli.force_login(self.user_hou)
        rh = hou_cli.get(reverse("dashboard_home"))
        self.assertContains(rh, reverse("certificates:detail", args=[req_hou.pk]), html=False)

        hod_cli = Client()
        hod_cli.force_login(self.user_hod)
        rd = hod_cli.get(reverse("dashboard_home"))
        self.assertContains(rd, reverse("certificates:detail", args=[req_hod.pk]), html=False)

        hr_cli = Client()
        hr_cli.force_login(self.user_hr)
        rr = hr_cli.get(reverse("dashboard_home"))
        self.assertContains(rr, reverse("certificates:detail", args=[req_ret.pk]), html=False)

    def test_submit_from_returned_by_hod_transition_logs(self):
        req = self._base_req(status=CertificateRequest.Status.RETURNED_BY_HOD)
        CertificateRecipient.objects.create(request=req, full_name="A", display_order=0)

        c = Client()
        c.force_login(self.user_hr)
        c.post(reverse("certificates:submit", args=[req.pk]))
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.SUBMITTED_TO_HOU)
        self.assertTrue(
            AuditLog.objects.filter(
                action="CERTIFICATE_REQUEST_SUBMITTED",
                entity_id=str(req.pk),
            ).exists()
        )
