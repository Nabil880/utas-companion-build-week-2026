"""Certificates & Recognition: create permission (HR, HoU; not HoD-only; not ordinary staff)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.certificates.models import CertificateRecipient, CertificateRequest

from tests.certificates_test_helpers import ensure_saved_signature

User = get_user_model()

U = "Computer Engineering"
DEPT = "Engineering & Technology"


class CertificatesCreatePermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_lec, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        def staff(username: str, email: str, role: Role) -> User:
            u = User.objects.create_user(username=username, email=email, password="testpass123")
            StaffProfile.objects.create(
                user=u,
                name=username,
                email=email,
                role=role,
                unit=U,
                department=DEPT,
            )
            return u

        cls.user_hr = staff("perm_hr", "permhr@example.com", cls.role_hr)
        cls.user_hou = staff("perm_hou", "permhou@example.com", cls.role_hou)
        cls.user_hod = staff("perm_hod", "permhod@example.com", cls.role_hod)
        cls.user_lec = staff("perm_lec", "permlec@example.com", cls.role_lec)

        cls.user_su = User.objects.create_superuser(
            "perm_su", "permsu@example.com", "testpass123"
        )

        ensure_saved_signature(cls.user_hou)

    def test_hou_sees_create_request_button_on_list(self):
        c = Client()
        c.force_login(self.user_hou)
        r = c.get(reverse("certificates:list"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Create request")
        self.assertContains(r, reverse("certificates:create_start"))

    def test_hod_does_not_see_create_request_button(self):
        c = Client()
        c.force_login(self.user_hod)
        r = c.get(reverse("certificates:list"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, reverse("certificates:create_start"))

    def test_hou_can_access_create_start(self):
        c = Client()
        c.force_login(self.user_hou)
        r = c.get(reverse("certificates:create_start"))
        self.assertEqual(r.status_code, 200)

    def test_hod_create_start_forbidden_unless_superuser(self):
        c = Client()
        c.force_login(self.user_hod)
        self.assertEqual(c.get(reverse("certificates:create_start")).status_code, 403)
        self.assertEqual(
            c.get(
                reverse(
                    "certificates:create_category",
                    kwargs={"cert_type_slug": "appreciation"},
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            c.get(
                reverse(
                    "certificates:create",
                    kwargs={"cert_type_slug": "appreciation", "category_slug": "guest_speaker"},
                )
            ).status_code,
            403,
        )

    def test_lecturer_create_flow_forbidden(self):
        c = Client()
        c.force_login(self.user_lec)
        self.assertEqual(c.get(reverse("certificates:create_start")).status_code, 403)

    def test_superuser_can_access_create_start(self):
        c = Client()
        c.force_login(self.user_su)
        self.assertEqual(c.get(reverse("certificates:create_start")).status_code, 200)

    def test_hr_create_start_still_allowed(self):
        c = Client()
        c.force_login(self.user_hr)
        self.assertEqual(c.get(reverse("certificates:create_start")).status_code, 200)

    def test_hou_can_create_submit_and_hou_approve_own_same_unit_request(self):
        """HoU creates for own unit, submits, then approves at HoU stage (same-unit rule)."""
        c = Client()
        c.force_login(self.user_hou)
        payload = {
            "certificate_type": CertificateRequest.CertificateType.APPRECIATION,
            "category": CertificateRequest.Category.GUEST_SPEAKER,
            "event_name": "HoU-authored lecture",
            "event_date": "2026-03-01",
            "certificate_date": "2026-03-10",
            "lecture_or_topic_title": "Leadership",
            "recipients-TOTAL_FORMS": 1,
            "recipients-INITIAL_FORMS": 0,
            "recipients-MIN_NUM_FORMS": 0,
            "recipients-MAX_NUM_FORMS": 50,
            "recipients-0-title_prefix": "",
            "recipients-0-full_name": "Guest Name",
            "recipients-0-designation": "",
            "recipients-0-organization": "",
            "recipients-0-pronoun_style": "",
            "recipients-0-id": "",
            "recipients-0-DELETE": "",
        }
        r = c.post(
            reverse(
                "certificates:create",
                kwargs={"cert_type_slug": "appreciation", "category_slug": "guest_speaker"},
            ),
            payload,
        )
        self.assertEqual(r.status_code, 302)
        req = CertificateRequest.objects.order_by("-pk").first()
        self.assertIsNotNone(req)
        self.assertEqual(req.created_by_id, self.user_hou.id)
        self.assertEqual(req.status, CertificateRequest.Status.DRAFT)

        r = c.post(reverse("certificates:submit", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.SUBMITTED_TO_HOU)

        r = c.post(reverse("certificates:hou_approve", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)
        self.assertEqual(req.hou_reviewer_id, self.user_hou.id)
