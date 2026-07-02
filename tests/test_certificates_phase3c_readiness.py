"""Phase 3C: certificate template readiness checks and graceful DOCX failures."""

from __future__ import annotations

import shutil
import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.certificates.certificate_docx import TEMPLATE_FILES
from apps.certificates.certificate_template_readiness import (
    USER_FACING_TEMPLATE_UNAVAILABLE,
    iter_template_inventory,
)
from apps.certificates.models import CertificateRecipient, CertificateRequest
from tests.test_certificates_phase3b_docx import _install_minimal_templates

User = get_user_model()

U = "Computer Engineering"
DEPT = "Engineering & Technology"


class CertificatesPhase3cReadinessTests(TestCase):
    def setUp(self):
        self.media_root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)
        _install_minimal_templates(self.media_root)

        self.settings_cm = override_settings(MEDIA_ROOT=str(self.media_root))
        self.settings_cm.enable()
        self.addCleanup(self.settings_cm.disable)

        self.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        self.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        self.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        self.role_lec, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})

        self.user_hr = User.objects.create_user("t3c_hr", "hr3c@example.com", "pass12345")
        StaffProfile.objects.create(
            user=self.user_hr,
            name="HR",
            email="hr3c@example.com",
            role=self.role_hr,
            unit=U,
            department=DEPT,
        )

        self.user_hou = User.objects.create_user("t3c_hou", "hou3c@example.com", "pass12345")
        StaffProfile.objects.create(
            user=self.user_hou,
            name="HoU",
            email="hou3c@example.com",
            role=self.role_hou,
            unit=U,
            department=DEPT,
        )

        self.user_lec = User.objects.create_user("t3c_lec", "lec3c@example.com", "pass12345")
        StaffProfile.objects.create(
            user=self.user_lec,
            name="Lec",
            email="lec3c@example.com",
            role=self.role_lec,
            unit=U,
            department=DEPT,
        )

    def _base_request(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Annual Lecture",
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Jamie Recipient",
            recipient_type=CertificateRecipient.RecipientType.STUDENT,
            display_order=0,
        )
        req.refresh_from_db()
        return req

    def test_inventory_lists_all_template_keys(self):
        keys = {row.key for row in iter_template_inventory()}
        self.assertEqual(keys, set(TEMPLATE_FILES.keys()))

    def test_missing_selected_template_blocks_generation_without_server_error(self):
        req = self._base_request()
        missing_name = TEMPLATE_FILES["guest_speaker"]
        p = Path(self.media_root) / "certificates" / "templates" / missing_name
        p.unlink()

        c = Client()
        c.force_login(self.user_hou)
        r = c.post(reverse("certificates:preview_docx_generate", args=[req.pk]), follow=True)
        self.assertEqual(r.status_code, 200)
        req.refresh_from_db()
        self.assertFalse(req.preview_docx)

        messages_list = [m.message for m in r.context["messages"]]
        self.assertTrue(
            any(USER_FACING_TEMPLATE_UNAVAILABLE in str(m) for m in messages_list),
            messages_list,
        )

    def test_detail_page_shows_operational_message_when_template_missing(self):
        req = self._base_request()
        missing_name = TEMPLATE_FILES["guest_speaker"]
        (Path(self.media_root) / "certificates" / "templates" / missing_name).unlink()

        c = Client()
        c.force_login(self.user_hou)
        r = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, USER_FACING_TEMPLATE_UNAVAILABLE)

    def test_management_command_reports_missing_templates(self):
        req = self._base_request()
        missing_name = TEMPLATE_FILES["guest_speaker"]
        (Path(self.media_root) / "certificates" / "templates" / missing_name).unlink()
        self.assertIsNotNone(req.pk)

        out = StringIO()
        err = StringIO()
        with self.assertRaises(SystemExit) as cm:
            call_command("check_certificate_templates", stdout=out, stderr=err)
        self.assertEqual(cm.exception.code, 1)
        combined = out.getvalue() + err.getvalue()
        self.assertIn("guest_speaker", combined)
        self.assertIn("missing", combined.lower())

    def test_management_command_passes_with_minimal_valid_docx_templates(self):
        out = StringIO()
        err = StringIO()
        try:
            call_command("check_certificate_templates", stdout=out, stderr=err)
        except SystemExit:
            self.fail("check_certificate_templates should exit 0 when all templates exist")
        text = out.getvalue()
        self.assertIn("best_project", text)
        self.assertIn("status=ok", text)

    def test_lecturer_forbidden_when_template_missing(self):
        req = self._base_request()
        missing_name = TEMPLATE_FILES["guest_speaker"]
        (Path(self.media_root) / "certificates" / "templates" / missing_name).unlink()

        c = Client()
        c.force_login(self.user_lec)
        r = c.post(reverse("certificates:preview_docx_generate", args=[req.pk]))
        self.assertEqual(r.status_code, 403)

    def test_non_docx_file_rejected_as_unavailable(self):
        """Corrupt template: replace .docx with empty bytes — should not 500 on POST."""
        req = self._base_request()
        fname = TEMPLATE_FILES["guest_speaker"]
        p = Path(self.media_root) / "certificates" / "templates" / fname
        p.write_bytes(b"not a zip docx")

        c = Client()
        c.force_login(self.user_hou)
        r = c.post(reverse("certificates:preview_docx_generate", args=[req.pk]), follow=True)
        self.assertEqual(r.status_code, 200)
        req.refresh_from_db()
        self.assertFalse(req.preview_docx)
        messages_list = [str(m.message) for m in r.context["messages"]]
        self.assertTrue(any(USER_FACING_TEMPLATE_UNAVAILABLE in m for m in messages_list))
