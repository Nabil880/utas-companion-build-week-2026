"""SIG-H2-1A: HoU/HoD saved approval signature foundation."""

import base64
import json

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile, UserSavedSignature
from apps.accounts.saved_signature import (
    SESSION_PROMPT_DISMISSED_KEY,
    NoActiveSavedSignatureError,
    create_or_replace_saved_signature,
    deactivate_saved_signature,
    get_active_saved_signature,
    snapshot_saved_signature_to_content_file,
)
from apps.workflows.models import AuditLog

User = get_user_model()

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)
TINY_PNG_B64 = base64.b64encode(TINY_PNG).decode("ascii")
DRAWN_DATA_URL = f"data:image/png;base64,{TINY_PNG_B64}"


@override_settings(MEDIA_ROOT="/tmp/utas_test_media_saved_signatures")
class SavedApprovalSignatureTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hou = Role.objects.create(key="HOU", name="Head of Unit")
        cls.role_hod = Role.objects.create(key="HOD", name="Head of Department")
        cls.role_pc = Role.objects.create(key="PROGRAM_COORDINATOR", name="Program Coordinator")
        cls.role_lecturer = Role.objects.create(key="LECTURER", name="Lecturer")

        cls.hou = User.objects.create_user("sig_hou", "sig_hou@example.com", "sig-pass")
        cls.hod = User.objects.create_user("sig_hod", "sig_hod@example.com", "sig-pass")
        cls.pc = User.objects.create_user("sig_pc", "sig_pc@example.com", "sig-pass")
        cls.staff = User.objects.create_user("sig_staff", "sig_staff@example.com", "sig-pass")
        cls.superuser = User.objects.create_superuser("sig_su", "sig_su@example.com", "sig-pass")

        StaffProfile.objects.create(
            user=cls.hou,
            name="Sig HoU",
            email=cls.hou.email,
            role=cls.role_hou,
            branch="MUSCAT",
            unit="EECE",
        )
        StaffProfile.objects.create(
            user=cls.hod,
            name="Sig HoD",
            email=cls.hod.email,
            role=cls.role_hod,
            branch="MUSCAT",
            department="Engineering",
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="Sig PC",
            email=cls.pc.email,
            role=cls.role_pc,
            branch="MUSCAT",
            unit="EECE",
        )
        StaffProfile.objects.create(
            user=cls.staff,
            name="Sig Lecturer",
            email=cls.staff.email,
            role=cls.role_lecturer,
            branch="MUSCAT",
            unit="EECE",
        )

    def _png_file(self, name="sig.png"):
        return SimpleUploadedFile(name, TINY_PNG, content_type="image/png")

    def test_hou_can_access_saved_signature_page(self):
        self.client.login(username="sig_hou", password="sig-pass")
        resp = self.client.get(reverse("saved_approval_signature"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "My approval signature")

    def test_hod_can_access_saved_signature_page(self):
        self.client.login(username="sig_hod", password="sig-pass")
        resp = self.client.get(reverse("saved_approval_signature"))
        self.assertEqual(resp.status_code, 200)

    def test_normal_staff_cannot_access_saved_signature_page(self):
        self.client.login(username="sig_staff", password="sig-pass")
        resp = self.client.get(reverse("saved_approval_signature"))
        self.assertEqual(resp.status_code, 403)

    def test_pc_cannot_access_saved_signature_page(self):
        self.client.login(username="sig_pc", password="sig-pass")
        resp = self.client.get(reverse("saved_approval_signature"))
        self.assertEqual(resp.status_code, 403)

    def test_top_menu_link_for_hou_only(self):
        self.client.login(username="sig_hou", password="sig-pass")
        resp = self.client.get(reverse("dashboard_home"))
        self.assertContains(resp, "My approval signature")
        self.client.logout()
        self.client.login(username="sig_staff", password="sig-pass")
        resp2 = self.client.get(reverse("dashboard_home"))
        self.assertNotContains(resp2, "My approval signature")

    def test_dashboard_prompt_when_no_saved_signature(self):
        self.client.login(username="sig_hou", password="sig-pass")
        resp = self.client.get(reverse("dashboard_home"))
        self.assertContains(resp, "Add your saved approval signature to speed up future HoU/HoD approvals.")

    def test_dashboard_prompt_hidden_when_signature_exists(self):
        create_or_replace_saved_signature(
            self.hou,
            uploaded_file=self._png_file(),
            source_type=UserSavedSignature.SOURCE_UPLOADED,
        )
        self.client.login(username="sig_hou", password="sig-pass")
        resp = self.client.get(reverse("dashboard_home"))
        self.assertNotContains(resp, "Add your saved approval signature to speed up future HoU/HoD approvals.")

    def test_do_later_dismisses_prompt_for_session(self):
        self.client.login(username="sig_hod", password="sig-pass")
        session = self.client.session
        self.assertFalse(session.get(SESSION_PROMPT_DISMISSED_KEY))
        resp = self.client.post(reverse("saved_approval_signature_dismiss_prompt"), {"next": "/"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(self.client.session.get(SESSION_PROMPT_DISMISSED_KEY))
        dash = self.client.get(reverse("dashboard_home"))
        self.assertNotContains(dash, "Add your saved approval signature to speed up future HoU/HoD approvals.")

    def test_upload_png_under_limit(self):
        self.client.login(username="sig_hou", password="sig-pass")
        resp = self.client.post(
            reverse("saved_approval_signature"),
            {"action": "save", "signature": self._png_file()},
        )
        self.assertEqual(resp.status_code, 302)
        active = get_active_saved_signature(self.hou)
        self.assertIsNotNone(active)
        self.assertEqual(active.source_type, UserSavedSignature.SOURCE_UPLOADED)

    def test_upload_jpeg_under_limit(self):
        jpeg = TINY_PNG  # small bytes; content sniff may vary — use jpeg content type with png bytes rejected?
        # Use minimal jpeg magic
        jpeg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
        f = SimpleUploadedFile("sig.jpg", jpeg_bytes, content_type="image/jpeg")
        self.client.login(username="sig_hod", password="sig-pass")
        resp = self.client.post(
            reverse("saved_approval_signature"),
            {"action": "save", "signature": f},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(UserSavedSignature.objects.filter(user=self.hod, is_active=True).exists())

    def test_non_image_upload_rejected(self):
        self.client.login(username="sig_hou", password="sig-pass")
        bad = SimpleUploadedFile("bad.txt", b"not-an-image", content_type="text/plain")
        resp = self.client.post(
            reverse("saved_approval_signature"),
            {"action": "save", "signature": bad},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIsNone(get_active_saved_signature(self.hou))

    def test_oversized_upload_rejected(self):
        self.client.login(username="sig_hou", password="sig-pass")
        huge = SimpleUploadedFile("big.png", b"x" * (2 * 1024 * 1024 + 1), content_type="image/png")
        resp = self.client.post(
            reverse("saved_approval_signature"),
            {"action": "save", "signature": huge},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIsNone(get_active_saved_signature(self.hou))

    def test_drawn_signature_saves(self):
        self.client.login(username="sig_hod", password="sig-pass")
        resp = self.client.post(
            reverse("saved_approval_signature"),
            {"action": "save", "signature_data": DRAWN_DATA_URL},
        )
        self.assertEqual(resp.status_code, 302)
        active = get_active_saved_signature(self.hod)
        self.assertEqual(active.source_type, UserSavedSignature.SOURCE_DRAWN)

    def test_replace_deactivates_previous_active(self):
        first = create_or_replace_saved_signature(
            self.hou,
            uploaded_file=self._png_file("first.png"),
            source_type=UserSavedSignature.SOURCE_UPLOADED,
        )
        second = create_or_replace_saved_signature(
            self.hou,
            drawn_signature_data=DRAWN_DATA_URL,
            source_type=UserSavedSignature.SOURCE_DRAWN,
        )
        first.refresh_from_db()
        self.assertFalse(first.is_active)
        self.assertTrue(second.is_active)
        self.assertEqual(
            UserSavedSignature.objects.filter(user=self.hou, is_active=True).count(),
            1,
        )

    def test_deactivate_removes_active_state(self):
        create_or_replace_saved_signature(
            self.hod,
            uploaded_file=self._png_file(),
            source_type=UserSavedSignature.SOURCE_UPLOADED,
        )
        self.assertTrue(deactivate_saved_signature(self.hod))
        self.assertIsNone(get_active_saved_signature(self.hod))
        inactive = UserSavedSignature.objects.filter(user=self.hod, is_active=False).count()
        self.assertEqual(inactive, 1)

    def test_audit_log_safe_metadata_only(self):
        create_or_replace_saved_signature(
            self.hou,
            uploaded_file=self._png_file(),
            source_type=UserSavedSignature.SOURCE_UPLOADED,
        )
        log = AuditLog.objects.filter(action="USER_SIGNATURE_CREATED").first()
        self.assertIsNotNone(log)
        blob = json.dumps({"after": log.after})
        self.assertNotIn("base64", blob.lower())
        self.assertIn("saved_signature_id", blob)

        create_or_replace_saved_signature(
            self.hou,
            drawn_signature_data=DRAWN_DATA_URL,
            source_type=UserSavedSignature.SOURCE_DRAWN,
        )
        upd = AuditLog.objects.filter(action="USER_SIGNATURE_UPDATED").first()
        self.assertIsNotNone(upd.after.get("previous_saved_signature_id"))

        deactivate_saved_signature(self.hou)
        deact = AuditLog.objects.filter(action="USER_SIGNATURE_DEACTIVATED").first()
        self.assertIsNotNone(deact)

    def test_snapshot_returns_copy(self):
        create_or_replace_saved_signature(
            self.hou,
            uploaded_file=self._png_file(),
            source_type=UserSavedSignature.SOURCE_UPLOADED,
        )
        cf = snapshot_saved_signature_to_content_file(self.hou)
        self.assertEqual(cf.read(), TINY_PNG)

    def test_snapshot_raises_when_missing(self):
        with self.assertRaises(NoActiveSavedSignatureError):
            snapshot_saved_signature_to_content_file(self.hou)

    def test_staff_profile_signature_image_untouched(self):
        profile = self.hou.staff_profile
        profile.signature_image.save("legacy.png", self._png_file(), save=True)
        legacy_name = profile.signature_image.name
        self.client.login(username="sig_hou", password="sig-pass")
        self.client.post(
            reverse("saved_approval_signature"),
            {"action": "save", "signature": self._png_file("new.png")},
        )
        profile.refresh_from_db()
        self.assertEqual(profile.signature_image.name, legacy_name)

    def test_account_security_and_dashboard_still_render(self):
        self.client.login(username="sig_hou", password="sig-pass")
        self.assertEqual(self.client.get(reverse("account_security")).status_code, 200)
        self.assertEqual(self.client.get(reverse("dashboard_home")).status_code, 200)

    def test_superuser_can_access_page(self):
        self.client.login(username="sig_su", password="sig-pass")
        self.assertEqual(self.client.get(reverse("saved_approval_signature")).status_code, 200)
