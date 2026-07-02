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
from apps.certificates.policy import queryset_visible_to_user
from apps.workflows.models import AuditLog

User = get_user_model()

SHARED_UNIT = "Computer Engineering"


class CertificatesPhase1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.shared_dept = "Engineering & Technology"

        cls.user_lecturer = User.objects.create_user(
            username="cert_lec", email="lec@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_lecturer,
            name="Lecturer One",
            email="lec@example.com",
            role=cls.role_lecturer,
            unit=SHARED_UNIT,
            department=cls.shared_dept,
        )

        cls.user_hr = User.objects.create_user(
            username="cert_hr", email="hr@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hr,
            name="HR One",
            email="hr@example.com",
            role=cls.role_hr,
            unit=SHARED_UNIT,
            department=cls.shared_dept,
        )

        cls.user_hou = User.objects.create_user(
            username="cert_hou", email="hou@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU One",
            email="hou@example.com",
            role=cls.role_hou,
            unit=SHARED_UNIT,
            department=cls.shared_dept,
        )

        cls.user_hod = User.objects.create_user(
            username="cert_hod", email="hod@example.com", password="testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hod,
            name="HoD One",
            email="hod@example.com",
            role=cls.role_hod,
            unit="Different Unit Label",
            department=cls.shared_dept,
        )

    def test_lecturer_cannot_access_list(self):
        c = Client()
        c.force_login(self.user_lecturer)
        resp = c.get(reverse("certificates:list"))
        self.assertEqual(resp.status_code, 403)

    def test_dashboard_tile_visible_for_hr_hidden_for_lecturer(self):
        hr_client = Client()
        hr_client.force_login(self.user_hr)
        r_hr = hr_client.get(reverse("dashboard_home"))
        self.assertContains(r_hr, "Certificates & Recognition", html=False)
        self.assertContains(r_hr, 'href="/certificates/"')

        lec_client = Client()
        lec_client.force_login(self.user_lecturer)
        r_lec = lec_client.get(reverse("dashboard_home"))
        self.assertNotContains(r_lec, 'href="/certificates/"')

    def test_hr_create_request_via_form(self):
        c = Client()
        c.force_login(self.user_hr)
        payload = {
            "certificate_type": CertificateRequest.CertificateType.APPRECIATION,
            "category": CertificateRequest.Category.GUEST_SPEAKER,
            "event_name": "Guest lecture",
            "event_date": "2026-02-01",
            "certificate_date": "2026-02-15",
            "lecture_or_topic_title": "Systems thinking",
            "recipients-TOTAL_FORMS": 1,
            "recipients-INITIAL_FORMS": 0,
            "recipients-MIN_NUM_FORMS": 0,
            "recipients-MAX_NUM_FORMS": 50,
            "recipients-0-title_prefix": "",
            "recipients-0-full_name": "Ada Student",
            "recipients-0-designation": "",
            "recipients-0-organization": "",
            "recipients-0-pronoun_style": "",
            "recipients-0-id": "",
            "recipients-0-DELETE": "",
        }
        resp = c.post(
            reverse(
                "certificates:create",
                kwargs={"cert_type_slug": "appreciation", "category_slug": "guest_speaker"},
            ),
            payload,
        )
        self.assertEqual(resp.status_code, 302)
        req = CertificateRequest.objects.order_by("-pk").first()
        self.assertIsNotNone(req)
        self.assertEqual(req.created_by_id, self.user_hr.id)
        self.assertTrue(req.reference_number.startswith("CR-"))
        act = CertificateActionLog.objects.filter(request=req, action="CREATED")
        self.assertTrue(act.exists())

    def test_hou_sees_same_unit_submitted_and_hod_sees_same_department(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=SHARED_UNIT,
            department_snapshot=self.shared_dept,
            branch_snapshot=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            certificate_type=CertificateRequest.CertificateType.PARTICIPATION,
            category=CertificateRequest.Category.EVENT_PARTICIPATION,
            event_name="Workshop Day",
            event_date=date(2026, 6, 1),
            certificate_date=date(2026, 6, 10),
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Test Recipient",
            recipient_type=CertificateRecipient.RecipientType.STAFF,
            display_order=0,
        )

        hou_cli = Client()
        hou_cli.force_login(self.user_hou)
        r_list = hou_cli.get(reverse("certificates:list"))
        self.assertContains(r_list, req.reference_number)
        hou_qs = list(queryset_visible_to_user(self.user_hou))
        self.assertEqual(len([x for x in hou_qs if x.pk == req.pk]), 1)

        hod_cli = Client()
        hod_cli.force_login(self.user_hod)
        self.assertContains(hod_cli.get(reverse("certificates:list")), req.reference_number)

        hod_other = User.objects.create_user(
            username="hod_other",
            email="hod_o@example.com",
            password="testpass123",
        )
        StaffProfile.objects.create(
            user=hod_other,
            name="HoD Other",
            email="hod_o@example.com",
            role=self.role_hod,
            unit="X",
            department="Science & Technology",
        )
        hod_other_cli = Client()
        hod_other_cli.force_login(hod_other)
        self.assertEqual(
            queryset_visible_to_user(hod_other).filter(pk=req.pk).count(),
            0,
        )
        detail = hod_other_cli.get(reverse("certificates:detail", args=[req.pk]))
        self.assertEqual(detail.status_code, 403)

    def test_submit_writes_action_and_audit_logs(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=SHARED_UNIT,
            department_snapshot=self.shared_dept,
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.WORKSHOP_FACILITATOR,
            event_name="Labs week",
            event_date=date(2026, 7, 1),
            certificate_date=date(2026, 7, 12),
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Recipient Z",
            display_order=0,
        )

        c = Client()
        c.force_login(self.user_hr)
        resp = c.post(reverse("certificates:submit", args=[req.pk]))
        self.assertEqual(resp.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.SUBMITTED_TO_HOU)
        self.assertTrue(
            CertificateActionLog.objects.filter(
                request=req,
                action="SUBMITTED_TO_HOU",
            ).exists()
        )
        audits = AuditLog.objects.filter(entity_type="CertificateRequest", entity_id=str(req.pk))
        self.assertTrue(audits.filter(action__icontains="SUBMITTED").exists())

    def test_hou_my_tasks_shows_submitted_certificate(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=SHARED_UNIT,
            department_snapshot=self.shared_dept,
            branch_snapshot=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            certificate_type=CertificateRequest.CertificateType.PARTICIPATION,
            category=CertificateRequest.Category.EVENT_ORGANIZATION,
            event_name="Open day",
            event_date=date(2026, 8, 1),
            certificate_date=date(2026, 8, 5),
        )
        CertificateRecipient.objects.create(request=req, full_name="Someone", display_order=0)

        c = Client()
        c.force_login(self.user_hou)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, reverse("certificates:detail", args=[req.pk]), html=False)
        self.assertContains(r, "Certificates", html=False)
