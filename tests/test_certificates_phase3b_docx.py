"""Phase 3B: DOCX certificate generation from Template Factory templates."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from docx import Document

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.certificates.certificate_catalog import resolve_docx_template_slug
from apps.certificates.certificate_docx import (
    TEMPLATE_FILES,
    build_placeholder_context,
    render_certificate_docx_bytes,
    select_template_slug,
)
from apps.certificates.models import CertificateActionLog, CertificateRecipient, CertificateRequest
from apps.workflows.models import AuditLog

from tests.certificates_test_helpers import DISTINCT_SAVED_PNG, LEGACY_PROFILE_PNG

User = get_user_model()

U = "Computer Engineering"
DEPT = "Engineering & Technology"


def _install_minimal_templates(media_root: Path) -> None:
    tpl_dir = media_root / "certificates" / "templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    for fname in TEMPLATE_FILES.values():
        doc = Document()
        doc.add_paragraph(
            "{{ recipient_name }} {{ appreciation_body }} {{ participation_body }} "
            "{{ hou_name }} {{ hou_title }} {{ hod_name }} {{ hod_title }} "
            "{{ certificate_title }}"
        )
        doc.save(str(tpl_dir / fname))


def _base_request(**kwargs):
    defaults = dict(
        created_by=kwargs.pop("created_by"),
        unit_snapshot=U,
        department_snapshot=DEPT,
        branch_snapshot=UtasBranch.MUSCAT,
        status=CertificateRequest.Status.SUBMITTED_TO_HOU,
        certificate_type=CertificateRequest.CertificateType.APPRECIATION,
        category=CertificateRequest.Category.GUEST_SPEAKER,
        event_name="Annual Lecture",
    )
    defaults.update(kwargs)
    hr = defaults["created_by"]
    req = CertificateRequest.objects.create(**defaults)
    CertificateRecipient.objects.create(
        request=req,
        full_name="Jamie Recipient",
        recipient_type=CertificateRecipient.RecipientType.STUDENT,
        display_order=0,
    )
    req.refresh_from_db()
    return req


class CertificatesPhase3bDocxTests(TestCase):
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

        self.user_hr = User.objects.create_user("t3b_hr", "hr3b@example.com", "pass12345")
        StaffProfile.objects.create(
            user=self.user_hr,
            name="HR",
            email="hr3b@example.com",
            role=self.role_hr,
            unit=U,
            department=DEPT,
        )

        self.user_hou = User.objects.create_user("t3b_hou", "hou3b@example.com", "pass12345")
        StaffProfile.objects.create(
            user=self.user_hou,
            name="HoU",
            email="hou3b@example.com",
            role=self.role_hou,
            unit=U,
            department=DEPT,
        )

        self.user_hou_bad = User.objects.create_user("t3b_hou_bad", "houbad@example.com", "pass12345")
        StaffProfile.objects.create(
            user=self.user_hou_bad,
            name="HoU Bad",
            email="houbad@example.com",
            role=self.role_hou,
            unit="Other Unit X",
            department=DEPT,
        )

        self.user_hod = User.objects.create_user("t3b_hod", "hod3b@example.com", "pass12345")
        StaffProfile.objects.create(
            user=self.user_hod,
            name="HoD",
            email="hod3b@example.com",
            role=self.role_hod,
            unit="Other",
            department=DEPT,
        )

        self.user_lec = User.objects.create_user("t3b_lec", "lec3b@example.com", "pass12345")
        StaffProfile.objects.create(
            user=self.user_lec,
            name="Lec",
            email="lec3b@example.com",
            role=self.role_lec,
            unit=U,
            department=DEPT,
        )

    # --- selection / context (catalog-aligned) ---
    def test_select_template_matches_resolve_docx_template_slug(self):
        req = _base_request(created_by=self.user_hr)
        self.assertEqual(select_template_slug(req), resolve_docx_template_slug(req))

    def test_select_template_best_project(self):
        req = CertificateRequest(
            category=CertificateRequest.Category.BEST_PROJECT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
        )
        self.assertEqual(select_template_slug(req), "best_project")

    def test_guest_speaker_and_seminar_speaker_use_guest_speaker_template(self):
        for cat in (
            CertificateRequest.Category.GUEST_SPEAKER,
            CertificateRequest.Category.SEMINAR_SPEAKER,
        ):
            req = CertificateRequest(category=cat)
            self.assertEqual(select_template_slug(req), "guest_speaker")

    def test_event_participation_and_project_exhibition_use_event_participation_template(self):
        for cat in (
            CertificateRequest.Category.EVENT_PARTICIPATION,
            CertificateRequest.Category.PROJECT_EXHIBITION,
        ):
            req = CertificateRequest(category=cat)
            self.assertEqual(select_template_slug(req), "event_participation")

    def test_industry_visit_individual_recipient_uses_flexible_appreciation(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            category=CertificateRequest.Category.INDUSTRY_VISIT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            event_name="Site tour",
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Pat Staff",
            recipient_type=CertificateRecipient.RecipientType.STAFF,
            display_order=0,
        )
        self.assertEqual(select_template_slug(req), "flexible_appreciation")

    def test_industry_visit_organization_recipient_uses_organization_visit(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            category=CertificateRequest.Category.INDUSTRY_VISIT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            event_name="Site tour",
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Acme Corp",
            recipient_type=CertificateRecipient.RecipientType.ORGANIZATION,
            display_order=0,
        )
        self.assertEqual(select_template_slug(req), "organization_visit")

    def test_sponsorship_individual_vs_organization_recipient(self):
        base = dict(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            category=CertificateRequest.Category.SPONSORSHIP,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            event_name="Gala",
        )
        r_ind = CertificateRequest.objects.create(**base)
        CertificateRecipient.objects.create(
            request=r_ind,
            full_name="Chris",
            recipient_type=CertificateRecipient.RecipientType.STAFF,
            display_order=0,
        )
        self.assertEqual(select_template_slug(r_ind), "flexible_appreciation")

        r_org = CertificateRequest.objects.create(**base)
        CertificateRecipient.objects.create(
            request=r_org,
            full_name="Sponsor Org",
            recipient_type=CertificateRecipient.RecipientType.ORGANIZATION,
            display_order=0,
        )
        self.assertEqual(select_template_slug(r_org), "organization_visit")

    def test_event_organization_individual_vs_organization_recipient(self):
        base = dict(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            category=CertificateRequest.Category.EVENT_ORGANIZATION,
            certificate_type=CertificateRequest.CertificateType.PARTICIPATION,
            event_name="Open day",
        )
        r_stu = CertificateRequest.objects.create(**base)
        CertificateRecipient.objects.create(
            request=r_stu,
            full_name="Alex",
            recipient_type=CertificateRecipient.RecipientType.STUDENT,
            display_order=0,
        )
        self.assertEqual(select_template_slug(r_stu), "flexible_appreciation")

        r_grp = CertificateRequest.objects.create(**base)
        CertificateRecipient.objects.create(
            request=r_grp,
            full_name="Volunteer club",
            recipient_type=CertificateRecipient.RecipientType.GROUP,
            display_order=0,
        )
        self.assertEqual(select_template_slug(r_grp), "organization_visit")

    def test_select_template_org_recipient_workshop(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.DRAFT,
            category=CertificateRequest.Category.WORKSHOP_FACILITATOR,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            event_name="x",
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Org",
            recipient_type=CertificateRecipient.RecipientType.ORGANIZATION,
            display_order=0,
        )
        self.assertEqual(select_template_slug(req), "organization_visit")

    def test_placeholder_context_has_core_keys(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            event_name="Talk",
        )
        CertificateRecipient.objects.create(request=req, full_name="Alex", display_order=0)
        ctx, _images = build_placeholder_context(req, acting_user=self.user_hou, preview=True)
        self.assertIn("recipient_name", ctx)
        self.assertEqual(ctx["recipient_name"], "Alex")
        self.assertIn("appreciation_body", ctx)

    def test_placeholder_context_pronoun_possessive_and_formal_unit_titles(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            event_name="Talk",
        )
        CertificateRecipient.objects.create(
            request=req,
            full_name="Guest",
            pronoun_style=CertificateRecipient.PronounStyle.HER,
            display_order=0,
        )
        ctx, _img = build_placeholder_context(req, acting_user=self.user_hou, preview=True)
        self.assertEqual(ctx["pronoun_possessive"], "her")
        self.assertEqual(ctx["hou_title"], "Head of Unit")
        self.assertEqual(ctx["hod_title"], "Head of Department")

    def test_build_placeholder_context_prefers_request_hou_snapshot_over_profile(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr,
            unit_snapshot=U,
            department_snapshot=DEPT,
            status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            event_name="Talk",
        )
        CertificateRecipient.objects.create(request=req, full_name="Guest", display_order=0)
        req.hou_reviewer = self.user_hou
        req.hou_signature_image.save(
            "hou_snap.png",
            SimpleUploadedFile("hou_snap.png", DISTINCT_SAVED_PNG, content_type="image/png"),
            save=False,
        )
        req.save(update_fields=["hou_reviewer", "hou_signature_image"])
        sp = self.user_hou.staff_profile
        sp.signature_image.save(
            "legacy.png",
            SimpleUploadedFile("legacy.png", LEGACY_PROFILE_PNG, content_type="image/png"),
            save=True,
        )
        _ctx, images = build_placeholder_context(req, acting_user=self.user_hod, preview=False)
        self.assertEqual(images.get("hou_signature"), DISTINCT_SAVED_PNG)

    def test_render_docx_produces_bytes(self):
        req = _base_request(created_by=self.user_hr)
        data = render_certificate_docx_bytes(req, acting_user=self.user_hou, preview=True)
        self.assertGreater(len(data), 200)
        self.assertEqual(data[:2], b"PK")

    # --- permissions & logging ---
    def test_hou_preview_generate_same_unit(self):
        req = _base_request(created_by=self.user_hr)
        c = Client()
        c.force_login(self.user_hou)
        r = c.post(reverse("certificates:preview_docx_generate", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertTrue(req.preview_docx)
        self.assertTrue(Path(req.preview_docx.path).is_file())
        self.assertTrue(
            CertificateActionLog.objects.filter(request=req, action="PREVIEW_GENERATED").exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                entity_type="CertificateRequest",
                entity_id=str(req.pk),
                action="CERTIFICATE_DOCX_PREVIEW_GENERATED",
            ).exists()
        )

    def test_preview_generate_central_audit_only_first_time(self):
        """Repeat preview generation keeps local history but not repeated central AuditLog rows."""
        req = _base_request(created_by=self.user_hr)
        c = Client()
        c.force_login(self.user_hou)

        def central_preview_gen_count():
            return AuditLog.objects.filter(
                entity_type="CertificateRequest",
                entity_id=str(req.pk),
                action="CERTIFICATE_DOCX_PREVIEW_GENERATED",
            ).count()

        self.assertEqual(c.post(reverse("certificates:preview_docx_generate", args=[req.pk])).status_code, 302)
        self.assertEqual(central_preview_gen_count(), 1)
        self.assertEqual(
            c.post(reverse("certificates:preview_docx_generate", args=[req.pk])).status_code,
            302,
        )
        self.assertEqual(central_preview_gen_count(), 1)
        self.assertEqual(
            CertificateActionLog.objects.filter(request=req, action="PREVIEW_GENERATED").count(),
            2,
        )

    def test_preview_download_does_not_write_central_audit_log(self):
        req = _base_request(created_by=self.user_hr)
        c = Client()
        c.force_login(self.user_hou)
        self.assertEqual(
            c.post(reverse("certificates:preview_docx_generate", args=[req.pk])).status_code,
            302,
        )
        n0 = AuditLog.objects.filter(
            action="CERTIFICATE_DOCX_PREVIEW_DOWNLOADED",
            entity_id=str(req.pk),
        ).count()
        self.assertEqual(
            c.get(reverse("certificates:preview_docx_download", args=[req.pk])).status_code,
            200,
        )
        n1 = AuditLog.objects.filter(
            action="CERTIFICATE_DOCX_PREVIEW_DOWNLOADED",
            entity_id=str(req.pk),
        ).count()
        self.assertEqual(n0, n1)
        self.assertTrue(
            CertificateActionLog.objects.filter(
                request=req, action="PREVIEW_DOWNLOADED"
            ).exists()
        )
        req = _base_request(created_by=self.user_hr)
        c = Client()
        c.force_login(self.user_hou_bad)
        r = c.post(reverse("certificates:preview_docx_generate", args=[req.pk]))
        self.assertEqual(r.status_code, 403)

    def test_hod_preview_when_pending_hod(self):
        req = _base_request(created_by=self.user_hr)
        req.status = CertificateRequest.Status.HOU_APPROVED_PENDING_HOD
        req.hou_reviewer = self.user_hou
        req.save(update_fields=["status", "hou_reviewer"])
        c = Client()
        c.force_login(self.user_hod)
        r = c.post(reverse("certificates:preview_docx_generate", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertTrue(req.preview_docx)

    def test_final_generate_only_when_completed(self):
        req = _base_request(created_by=self.user_hr)
        c = Client()
        c.force_login(self.user_hr)
        r = c.post(reverse("certificates:final_docx_generate", args=[req.pk]))
        self.assertEqual(r.status_code, 403)

    def test_requester_final_generate_and_download_when_completed(self):
        req = _base_request(created_by=self.user_hr)
        req.status = CertificateRequest.Status.COMPLETED
        req.hou_reviewer = self.user_hou
        req.hod_reviewer = self.user_hod
        req.save(update_fields=["status", "hou_reviewer", "hod_reviewer"])

        c = Client()
        c.force_login(self.user_hr)
        r = c.post(reverse("certificates:final_docx_generate", args=[req.pk]))
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertTrue(req.final_docx)
        self.assertTrue(
            CertificateActionLog.objects.filter(request=req, action="FINAL_GENERATED").exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                entity_type="CertificateRequest",
                entity_id=str(req.pk),
                action="CERTIFICATE_DOCX_FINAL_GENERATED",
            ).exists()
        )

        dl = c.get(reverse("certificates:final_docx_download", args=[req.pk]))
        self.assertEqual(dl.status_code, 200)
        self.assertIn(
            "application/vnd.openxmlformats-officedocument",
            dl["Content-Type"],
        )
        self.assertTrue(
            AuditLog.objects.filter(
                entity_type="CertificateRequest",
                entity_id=str(req.pk),
                action="CERTIFICATE_DOCX_FINAL_DOWNLOADED",
            ).exists()
        )

    def test_lecturer_cannot_access_docx_actions(self):
        req = _base_request(created_by=self.user_hr)
        c = Client()
        c.force_login(self.user_lec)
        self.assertEqual(
            c.post(reverse("certificates:preview_docx_generate", args=[req.pk])).status_code,
            403,
        )
