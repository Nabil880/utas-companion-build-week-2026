"""SIG-H2-1C: HoU/HoD saved approval signature integration for Certificates."""

from __future__ import annotations

from datetime import date

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile, UserSavedSignature
from apps.accounts.saved_signature import create_or_replace_saved_signature
from apps.accounts.utas_branches import UtasBranch
from apps.certificates.certificate_docx import build_placeholder_context
from apps.certificates.models import CertificateRecipient, CertificateRequest
from apps.certificates.reviewer_saved_signature import MISSING_SAVED_SIGNATURE_MESSAGE
from apps.workflows.models import AuditLog
from tests.certificates_test_helpers import (
    DISTINCT_SAVED_PNG,
    LEGACY_PROFILE_PNG,
    REPLACED_SAVED_PNG,
    ensure_saved_signature,
)

User = get_user_model()

U = "Computer Engineering"
DEPT = "Engineering & Technology"


@override_settings(MEDIA_ROOT="/tmp/utas_test_cert_saved_sig")
class CertificatesSavedSignatureTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})

        cls.user_hr = User.objects.create_user("css_hr", "css_hr@example.com", "testpass123")
        StaffProfile.objects.create(
            user=cls.user_hr,
            name="HR",
            email="css_hr@example.com",
            role=cls.role_hr,
            unit=U,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )

        cls.user_hou = User.objects.create_user("css_hou", "css_hou@example.com", "testpass123")
        StaffProfile.objects.create(
            user=cls.user_hou,
            name="HoU",
            email="css_hou@example.com",
            role=cls.role_hou,
            unit=U,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )

        cls.user_hod = User.objects.create_user("css_hod", "css_hod@example.com", "testpass123")
        StaffProfile.objects.create(
            user=cls.user_hod,
            name="HoD",
            email="css_hod@example.com",
            role=cls.role_hod,
            unit=U,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )

        cls.user_lec = User.objects.create_user("css_lec", "css_lec@example.com", "testpass123")
        StaffProfile.objects.create(
            user=cls.user_lec,
            name="Lecturer",
            email="css_lec@example.com",
            role=cls.role_lec,
            unit=U,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )

    def _base_req(self, **kwargs):
        defaults = dict(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot=UtasBranch.MUSCAT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Saved sig event",
            event_date=date(2026, 5, 1),
            certificate_date=date(2026, 5, 10),
            lecture_or_topic_title="Topic",
        )
        defaults.update(kwargs)
        req = CertificateRequest.objects.create(**defaults)
        CertificateRecipient.objects.create(request=req, full_name="Recipient", display_order=0)
        return req

    def test_hou_with_saved_signature_can_approve(self):
        ensure_saved_signature(self.user_hou, png_bytes=DISTINCT_SAVED_PNG)
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_hou)
        r = c.post(reverse("certificates:hou_approve", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)

    def test_hou_approval_stores_hou_signature_image_snapshot(self):
        ensure_saved_signature(self.user_hou, png_bytes=DISTINCT_SAVED_PNG)
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_hou)
        c.post(reverse("certificates:hou_approve", args=[req.pk]))
        req.refresh_from_db()
        self.assertTrue(req.hou_signature_image)
        req.hou_signature_image.open("rb")
        try:
            self.assertEqual(req.hou_signature_image.read(), DISTINCT_SAVED_PNG)
        finally:
            req.hou_signature_image.close()

    def test_hou_approval_logs_user_signature_used_for_approval(self):
        ensure_saved_signature(self.user_hou)
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_hou)
        c.post(reverse("certificates:hou_approve", args=[req.pk]))
        log = AuditLog.objects.filter(action="USER_SIGNATURE_USED_FOR_APPROVAL").latest("id")
        self.assertEqual(log.entity_type, "UserSavedSignature")
        self.assertIn("certificates", log.after.get("module", ""))
        self.assertEqual(log.after.get("entity_type"), "CertificateRequest")
        self.assertEqual(log.after.get("entity_id"), str(req.pk))
        self.assertEqual(log.after.get("approval_role"), "HOU")
        self.assertNotIn("signature_image", log.after)
        self.assertNotIn("base64", str(log.after).lower())

    def test_hou_without_saved_signature_sees_message_and_disabled_button(self):
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_hou)
        r = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertContains(r, MISSING_SAVED_SIGNATURE_MESSAGE)
        self.assertContains(r, reverse("saved_approval_signature"))
        self.assertContains(r, "disabled")

    def test_hou_without_saved_signature_post_blocked_status_unchanged(self):
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_hou)
        r = c.post(reverse("certificates:hou_approve", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.SUBMITTED_TO_HOU)
        self.assertFalse(req.hou_signature_image)

    def test_hod_with_saved_signature_can_approve(self):
        ensure_saved_signature(self.user_hou)
        ensure_saved_signature(self.user_hod, png_bytes=DISTINCT_SAVED_PNG)
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_hou)
        c.post(reverse("certificates:hou_approve", args=[req.pk]))
        req.refresh_from_db()
        c.force_login(self.user_hod)
        r = c.post(reverse("certificates:hod_approve", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.COMPLETED)

    def test_hod_approval_stores_hod_signature_image_snapshot(self):
        ensure_saved_signature(self.user_hou)
        ensure_saved_signature(self.user_hod, png_bytes=DISTINCT_SAVED_PNG)
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_hou)
        c.post(reverse("certificates:hou_approve", args=[req.pk]))
        req.refresh_from_db()
        c.force_login(self.user_hod)
        c.post(reverse("certificates:hod_approve", args=[req.pk]))
        req.refresh_from_db()
        self.assertTrue(req.hod_signature_image)
        req.hod_signature_image.open("rb")
        try:
            self.assertEqual(req.hod_signature_image.read(), DISTINCT_SAVED_PNG)
        finally:
            req.hod_signature_image.close()

    def test_hod_without_saved_signature_is_blocked(self):
        ensure_saved_signature(self.user_hou)
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_hou)
        c.post(reverse("certificates:hou_approve", args=[req.pk]))
        req.refresh_from_db()
        c.force_login(self.user_hod)
        r = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertContains(r, MISSING_SAVED_SIGNATURE_MESSAGE)
        r2 = c.post(reverse("certificates:hod_approve", args=[req.pk]))
        self.assertEqual(r2.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)

    def test_docx_uses_request_snapshot_first(self):
        ensure_saved_signature(self.user_hou, png_bytes=DISTINCT_SAVED_PNG)
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_hou)
        c.post(reverse("certificates:hou_approve", args=[req.pk]))
        req.refresh_from_db()
        req.hou_reviewer = self.user_hou
        sp = self.user_hou.staff_profile
        sp.signature_image.save(
            "legacy.png",
            SimpleUploadedFile("legacy.png", LEGACY_PROFILE_PNG, content_type="image/png"),
            save=True,
        )
        _ctx, images = build_placeholder_context(req, acting_user=self.user_hou, preview=False)
        self.assertEqual(images.get("hou_signature"), DISTINCT_SAVED_PNG)

    def test_replacing_saved_signature_does_not_alter_old_certificate_snapshot(self):
        ensure_saved_signature(self.user_hou, png_bytes=DISTINCT_SAVED_PNG)
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_hou)
        c.post(reverse("certificates:hou_approve", args=[req.pk]))
        req.refresh_from_db()
        req.hou_signature_image.open("rb")
        try:
            approved_bytes = req.hou_signature_image.read()
        finally:
            req.hou_signature_image.close()
        create_or_replace_saved_signature(
            self.user_hou,
            uploaded_file=SimpleUploadedFile("new.png", REPLACED_SAVED_PNG, content_type="image/png"),
            source_type=UserSavedSignature.SOURCE_UPLOADED,
            actor=self.user_hou,
        )
        req.refresh_from_db()
        req.hou_signature_image.open("rb")
        try:
            self.assertEqual(req.hou_signature_image.read(), approved_bytes)
        finally:
            req.hou_signature_image.close()

    def test_legacy_request_without_snapshot_falls_back_to_profile_signature(self):
        req = self._base_req(status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)
        req.hou_reviewer = self.user_hou
        req.save(update_fields=["hou_reviewer"])
        sp = self.user_hou.staff_profile
        sp.signature_image.save(
            "legacy.png",
            SimpleUploadedFile("legacy.png", LEGACY_PROFILE_PNG, content_type="image/png"),
            save=True,
        )
        _ctx, images = build_placeholder_context(req, acting_user=self.user_hod, preview=False)
        self.assertEqual(images.get("hou_signature"), LEGACY_PROFILE_PNG)

    def test_lecturer_cannot_hou_or_hod_approve(self):
        req = self._base_req(status=CertificateRequest.Status.SUBMITTED_TO_HOU)
        c = Client()
        c.force_login(self.user_lec)
        self.assertEqual(c.post(reverse("certificates:hou_approve", args=[req.pk])).status_code, 403)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.SUBMITTED_TO_HOU)
