"""BS-5C: Certificates & Recognition central AuditLog scope integration."""

from __future__ import annotations

import shutil
import tempfile
from datetime import date
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.certificates.models import CertificateRecipient, CertificateRequest
from apps.dashboard.audit_scope import get_audit_logs_for_user, user_may_view_scoped_audit_log
from apps.workflows.audit_log import create_audit_log, resolve_audit_scope
from apps.workflows.models import AuditLog

from tests.certificates_test_helpers import ensure_saved_signature

User = get_user_model()

U = "Computer Engineering"
DEPT = "Engineering & Technology"


class CertificatesCentralAuditScopeBS5CTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})

        def staff(username, email, role, branch):
            u = User.objects.create_user(username, email, "cert-audit-pass")
            StaffProfile.objects.create(
                user=u,
                name=username,
                email=email,
                role=role,
                unit=U,
                department=DEPT,
                branch=branch,
            )
            return u

        cls.user_hr_muscat = staff("caud_hr_m", "caud_hrm@example.com", cls.role_hr, UtasBranch.MUSCAT)
        cls.user_hr_nizwa = staff("caud_hr_n", "caud_hrn@example.com", cls.role_hr, UtasBranch.NIZWA)
        cls.user_hou_muscat = staff("caud_hou_m", "caud_houm@example.com", cls.role_hou, UtasBranch.MUSCAT)
        cls.user_hou_nizwa = staff("caud_hou_n", "caud_houn@example.com", cls.role_hou, UtasBranch.NIZWA)
        cls.user_hod_muscat = staff("caud_hod_m", "caud_hodm@example.com", cls.role_hod, UtasBranch.MUSCAT)
        cls.user_hod_nizwa = staff("caud_hod_n", "caud_hodn@example.com", cls.role_hod, UtasBranch.NIZWA)
        cls.user_su = User.objects.create_superuser(
            "caud_su", "caud_su@example.com", "cert-audit-pass"
        )

        ensure_saved_signature(cls.user_hou_muscat)
        ensure_saved_signature(cls.user_hod_muscat)

    def _make_request(self, *, created_by, branch, status, event_name="Audit scope event"):
        req = CertificateRequest.objects.create(
            created_by=created_by,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot=branch,
            status=status,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name=event_name,
            event_date=date(2026, 6, 1),
            certificate_date=date(2026, 6, 10),
            lecture_or_topic_title="Topic",
        )
        CertificateRecipient.objects.create(request=req, full_name="Recipient", display_order=0)
        return req

    def _latest_log(self, action: str, entity_id: int) -> AuditLog:
        return AuditLog.objects.filter(
            action=action,
            entity_type="CertificateRequest",
            entity_id=str(entity_id),
        ).latest("id")

    def test_resolve_scope_from_request_snapshots_only(self):
        req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.DRAFT,
        )
        scope = resolve_audit_scope("CertificateRequest", req.pk)
        self.assertEqual(scope.branch, UtasBranch.NIZWA)
        self.assertEqual(scope.unit, U)
        self.assertEqual(scope.department, DEPT)
        self.assertEqual(scope.course_code, "")
        self.assertEqual(scope.specialization, "")

    def test_resolve_scope_blank_when_branch_snapshot_blank(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr_muscat,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot="",
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Legacy",
            event_date=date(2026, 7, 1),
            certificate_date=date(2026, 7, 10),
            lecture_or_topic_title="Topic",
        )
        scope = resolve_audit_scope("CertificateRequest", req.pk)
        self.assertEqual(scope.branch, "")
        self.assertEqual(scope.unit, U)
        self.assertEqual(scope.department, DEPT)

    def test_submit_audit_row_gets_scope_fields(self):
        req = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.DRAFT,
        )
        c = Client()
        c.login(username=self.user_hr_muscat.username, password="cert-audit-pass")
        self.assertEqual(c.post(reverse("certificates:submit", args=[req.pk])).status_code, 302)
        log = self._latest_log("CERTIFICATE_REQUEST_SUBMITTED", req.pk)
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(log.scope_unit, U)
        self.assertEqual(log.scope_department, DEPT)
        self.assertIn("status", log.before)
        self.assertIn("status", log.after)

    def test_hou_approve_audit_row_gets_scope_branch(self):
        req = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
        )
        c = Client()
        c.login(username=self.user_hou_muscat.username, password="cert-audit-pass")
        self.assertEqual(c.post(reverse("certificates:hou_approve", args=[req.pk])).status_code, 302)
        log = self._latest_log("CERTIFICATE_REQUEST_HOU_APPROVED", req.pk)
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(log.scope_unit, U)
        self.assertEqual(log.scope_department, DEPT)

    def test_hod_approve_audit_row_gets_scope_branch(self):
        req = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
        )
        c = Client()
        c.login(username=self.user_hod_muscat.username, password="cert-audit-pass")
        self.assertEqual(c.post(reverse("certificates:hod_approve", args=[req.pk])).status_code, 302)
        log = self._latest_log("CERTIFICATE_REQUEST_HOD_APPROVED", req.pk)
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)

    def test_return_actions_get_scope_branch(self):
        req_hou = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            event_name="Return HoU",
        )
        c = Client()
        c.login(username=self.user_hou_muscat.username, password="cert-audit-pass")
        self.assertEqual(
            c.post(
                reverse("certificates:hou_return", args=[req_hou.pk]),
                {"remarks": "Fix dates."},
            ).status_code,
            302,
        )
        hou_log = self._latest_log("CERTIFICATE_REQUEST_RETURNED_BY_HOU", req_hou.pk)
        self.assertEqual(hou_log.scope_branch, UtasBranch.MUSCAT)
        self.assertIn("remarks", hou_log.after)

        req_hod = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
            event_name="Return HoD",
        )
        c.login(username=self.user_hod_muscat.username, password="cert-audit-pass")
        self.assertEqual(
            c.post(
                reverse("certificates:hod_return", args=[req_hod.pk]),
                {"remarks": "Adjust wording."},
            ).status_code,
            302,
        )
        hod_log = self._latest_log("CERTIFICATE_REQUEST_RETURNED_BY_HOD", req_hod.pk)
        self.assertEqual(hod_log.scope_branch, UtasBranch.MUSCAT)

    def test_docx_audit_rows_get_scope_branch(self):
        from tests.test_certificates_phase3b_docx import _install_minimal_templates

        media_root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, media_root, ignore_errors=True)
        _install_minimal_templates(media_root)

        req = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            event_name="DOCX audit",
        )
        with override_settings(MEDIA_ROOT=str(media_root)):
            c = Client()
            c.login(username=self.user_hou_muscat.username, password="cert-audit-pass")
            self.assertEqual(
                c.post(reverse("certificates:preview_docx_generate", args=[req.pk])).status_code,
                302,
            )
            preview_log = self._latest_log("CERTIFICATE_DOCX_PREVIEW_GENERATED", req.pk)
            self.assertEqual(preview_log.scope_branch, UtasBranch.MUSCAT)

            req.status = CertificateRequest.Status.COMPLETED
            req.hou_reviewer = self.user_hou_muscat
            req.hod_reviewer = self.user_hod_muscat
            req.save(update_fields=["status", "hou_reviewer", "hod_reviewer", "updated_at"])

            c.login(username=self.user_hr_muscat.username, password="cert-audit-pass")
            self.assertEqual(
                c.post(reverse("certificates:final_docx_generate", args=[req.pk])).status_code,
                302,
            )
            final_log = self._latest_log("CERTIFICATE_DOCX_FINAL_GENERATED", req.pk)
            self.assertEqual(final_log.scope_branch, UtasBranch.MUSCAT)

            self.assertEqual(
                c.get(reverse("certificates:final_docx_download", args=[req.pk])).status_code,
                200,
            )
            download_log = self._latest_log("CERTIFICATE_DOCX_FINAL_DOWNLOADED", req.pk)
            self.assertEqual(download_log.scope_branch, UtasBranch.MUSCAT)

    def test_muscat_hou_cannot_see_nizwa_certificate_audit_same_unit(self):
        req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
        )
        log = create_audit_log(
            self.user_hr_nizwa,
            "CERTIFICATE_REQUEST_SUBMITTED",
            "CertificateRequest",
            req.pk,
            before={"status": CertificateRequest.Status.DRAFT},
            after={"status": CertificateRequest.Status.SUBMITTED_TO_HOU},
        )
        self.assertEqual(log.scope_branch, UtasBranch.NIZWA)
        self.assertFalse(user_may_view_scoped_audit_log(self.user_hou_muscat, log))
        logs = get_audit_logs_for_user(self.user_hou_muscat, limit=50)
        self.assertNotIn(log.id, {entry.id for entry in logs})

    def test_muscat_hod_cannot_see_nizwa_certificate_audit_same_department(self):
        req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
        )
        log = create_audit_log(
            self.user_hr_nizwa,
            "CERTIFICATE_REQUEST_HOU_APPROVED",
            "CertificateRequest",
            req.pk,
        )
        self.assertFalse(user_may_view_scoped_audit_log(self.user_hod_muscat, log))

    def test_same_branch_hou_hod_audit_visibility(self):
        req = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
        )
        log = create_audit_log(
            self.user_hr_muscat,
            "CERTIFICATE_REQUEST_SUBMITTED",
            "CertificateRequest",
            req.pk,
        )
        self.assertTrue(user_may_view_scoped_audit_log(self.user_hou_muscat, log))
        self.assertIn(
            log.id,
            {entry.id for entry in get_audit_logs_for_user(self.user_hou_muscat, limit=50)},
        )

    def test_superuser_sees_all_branch_certificate_audit_rows(self):
        muscat_log = create_audit_log(
            self.user_hr_muscat,
            "CERTIFICATE_REQUEST_SUBMITTED",
            "CertificateRequest",
            self._make_request(
                created_by=self.user_hr_muscat,
                branch=UtasBranch.MUSCAT,
                status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            ).pk,
        )
        nizwa_log = create_audit_log(
            self.user_hr_nizwa,
            "CERTIFICATE_REQUEST_SUBMITTED",
            "CertificateRequest",
            self._make_request(
                created_by=self.user_hr_nizwa,
                branch=UtasBranch.NIZWA,
                status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            ).pk,
        )
        self.assertTrue(user_may_view_scoped_audit_log(self.user_su, muscat_log))
        self.assertTrue(user_may_view_scoped_audit_log(self.user_su, nizwa_log))

    def test_legacy_blank_branch_audit_conservative(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr_muscat,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot="",
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Legacy audit",
            event_date=date(2026, 8, 1),
            certificate_date=date(2026, 8, 10),
            lecture_or_topic_title="Topic",
        )
        scope = resolve_audit_scope("CertificateRequest", req.pk)
        self.assertEqual(scope.branch, "")
        log = create_audit_log(
            self.user_hr_muscat,
            "CERTIFICATE_REQUEST_SUBMITTED",
            "CertificateRequest",
            req.pk,
        )
        self.assertEqual(log.scope_branch, "")
        self.assertFalse(user_may_view_scoped_audit_log(self.user_hou_muscat, log))
        self.assertTrue(user_may_view_scoped_audit_log(self.user_su, log))

    def test_blank_branch_snapshot_does_not_infer_from_creator_profile(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr_muscat,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot="",
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="No profile inference",
            event_date=date(2026, 9, 1),
            certificate_date=date(2026, 9, 10),
            lecture_or_topic_title="Topic",
        )
        scope = resolve_audit_scope("CertificateRequest", req.pk)
        self.assertEqual(scope.branch, "")
        log = create_audit_log(
            self.user_hr_muscat,
            "CERTIFICATE_REQUEST_SUBMITTED",
            "CertificateRequest",
            req.pk,
        )
        self.assertEqual(log.scope_branch, "")
