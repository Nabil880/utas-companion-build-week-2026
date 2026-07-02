"""EM-SEC-4D: legacy in-app key handoff retired; shared package secret is active."""

from __future__ import annotations

import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.catalog.models import Course
from apps.dashboard.audit_display import build_audit_log_display
from apps.exam_moderation.key_handoff import create_key_handoff, pickup_handoff_key
from apps.exam_moderation.models import (
    ExamModerationPackageSecret,
    ExamModerationRequest,
    SecureExamPaper,
    SecureExamPaperAccessGrant,
    SecureExamPaperKeyHandoff,
)
from apps.exam_moderation.package_secret import generate_package_secret
from apps.exam_moderation.paper_access import (
    create_access_grant,
    issue_pc_review_access_keys,
    store_encrypted_exam_paper_upload,
)
from apps.exam_moderation.secure_papers import SecurePaperAccessError, storage_unwrap_dek
from apps.workflows.models import AuditLog

User = get_user_model()
PDF = b"%PDF-1.4 handoff retirement test"


def _minimal_pdf_bytes() -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, "Exam paper")
    c.save()
    return buf.getvalue()


@override_settings(SECRET_KEY="test-secret-key-for-exam-paper-storage-wrap")
class ExamModerationHandoffRetirementTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.owner = User.objects.create_user(
            username="ret_owner",
            email="ret_owner@example.com",
            password="ret-pass",
        )
        self.moderator = User.objects.create_user(
            username="ret_mod",
            email="ret_mod@example.com",
            password="ret-pass",
        )
        self.pc = User.objects.create_user(
            username="ret_pc",
            email="ret_pc@example.com",
            password="ret-pass",
        )
        self.hou = User.objects.create_user(
            username="ret_hou",
            email="ret_hou@example.com",
            password="ret-pass",
        )
        role_hou = Role.objects.create(key="HOU", name="Head of Unit")
        StaffProfile.objects.create(
            user=self.hou,
            name="HoU",
            email=self.hou.email,
            role=role_hou,
            unit="EECE",
            specialization="Computer Engineering",
        )
        self.course = Course.objects.create(
            code="RETEM101",
            title="Handoff Retirement Course",
            unit="EECE",
            active=True,
        )
        self.req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            moderator=self.moderator,
            source_type="COURSE_DB",
            source_course=self.course,
            semester="2",
            academic_year="2026-27",
            unit="EECE",
            course_code=self.course.code,
            course_title=self.course.title,
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=50,
            status="MODERATOR_ASSIGNED",
        )

    def _upload(self):
        return store_encrypted_exam_paper_upload(
            self.req,
            version=SecureExamPaper.VERSION_EXAM_1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
        )

    def test_new_upload_does_not_create_access_grant(self):
        self._upload()
        self.assertFalse(
            SecureExamPaperAccessGrant.objects.filter(
                secure_paper__moderation_request=self.req
            ).exists()
        )

    def test_new_upload_does_not_create_handoff(self):
        self._upload()
        self.assertFalse(
            SecureExamPaperKeyHandoff.objects.filter(moderation_request=self.req).exists()
        )

    def test_pc_review_get_does_not_create_handoff(self):
        self._upload()
        self.req.status = "SUBMITTED_TO_PROGRAM_COORDINATOR"
        self.req.save(update_fields=["status"])
        self.client.login(username="ret_pc", password="ret-pass")
        self.client.get(reverse("exam_moderation_review", args=[self.req.pk]))
        self.assertFalse(
            SecureExamPaperKeyHandoff.objects.filter(
                moderation_request=self.req,
                role=SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR,
            ).exists()
        )

    def test_issue_pc_review_access_keys_is_no_op(self):
        paper = self._upload()
        results = issue_pc_review_access_keys(self.req, created_by=self.pc)
        self.assertEqual(results, [])
        self.assertFalse(
            SecureExamPaperAccessGrant.objects.filter(secure_paper=paper).exists()
        )

    def test_create_access_grant_does_not_create_handoff(self):
        paper = self._upload()
        dek = storage_unwrap_dek(
            bytes(paper.storage_wrap_nonce),
            bytes(paper.storage_wrapped_dek),
            paper.pk,
        )
        create_access_grant(
            paper,
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            recipient=self.moderator,
            created_by=self.owner,
            dek=dek,
            create_handoff=True,
        )
        self.assertFalse(
            SecureExamPaperKeyHandoff.objects.filter(secure_exam_paper=paper).exists()
        )

    def test_edit_review_pages_have_no_handoff_ui(self):
        self.req.status = "DRAFT"
        self.req.save(update_fields=["status"])
        self._upload()
        generate_package_secret(self.req, created_by=self.owner)
        self.client.login(username="ret_owner", password="ret-pass")
        edit = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertEqual(edit.status_code, 200)
        body = edit.content.decode()
        self.assertNotIn("Open secure key", body)
        self.assertNotIn("Key handoff pending", body)
        self.assertNotIn("handoff/pickup", body.lower())
        self.assertNotIn("/media/", body)
        self.req.status = "SUBMITTED_TO_PROGRAM_COORDINATOR"
        self.req.save(update_fields=["status"])
        self.client.login(username="ret_pc", password="ret-pass")
        review = self.client.get(reverse("exam_moderation_review", args=[self.req.pk]))
        self.assertEqual(review.status_code, 200)
        review_body = review.content.decode()
        self.assertNotIn("Open secure key", review_body)
        self.assertNotIn("handoff/pickup", review_body.lower())

    def test_handoff_pickup_url_returns_retired_response(self):
        self.client.login(username="ret_mod", password="ret-pass")
        url = reverse(
            "exam_moderation_key_handoff_pickup",
            args=[self.req.pk, "exam_paper_v1", 999],
        )
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 410)
        self.assertIn("retired", resp.content.decode().lower())
        self.assertIn("shared package key", resp.content.decode().lower())

    def test_historical_handoff_rows_do_not_crash_edit_page(self):
        self.req.status = "DRAFT"
        self.req.save(update_fields=["status"])
        paper = self._upload()
        grant = SecureExamPaperAccessGrant.objects.create(
            secure_paper=paper,
            recipient=self.moderator,
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            status="ACTIVE",
            key_fingerprint="abc123",
            salt=b"\x00" * 16,
            wrap_nonce=b"\x00" * 12,
            wrapped_dek=b"\x00" * 32,
            created_by=self.owner,
        )
        SecureExamPaperKeyHandoff.objects.create(
            moderation_request=self.req,
            secure_exam_paper=paper,
            access_grant=grant,
            recipient=self.moderator,
            created_by=self.owner,
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            status=SecureExamPaperKeyHandoff.STATUS_PENDING,
            paper_version=paper.version,
        )
        self.client.login(username="ret_owner", password="ret-pass")
        resp = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("Open secure key", resp.content.decode())

    def test_historical_audit_labels_still_render(self):
        log = AuditLog.objects.create(
            actor=self.owner,
            action="EXAM_PAPER_KEY_HANDOFF_PICKED_UP",
            entity_type="SecureExamPaperKeyHandoff",
            entity_id="1",
            after={"handoff_id": 1, "course_code": self.req.course_code},
        )
        display = build_audit_log_display(log)
        self.assertEqual(display["module_label"], "Exam Moderation")
        self.assertIn("legacy", display["activity_label"].lower())
        self.assertIn("picked up", display["activity_label"].lower())

    def test_create_key_handoff_raises(self):
        paper = self._upload()
        grant = SecureExamPaperAccessGrant.objects.create(
            secure_paper=paper,
            recipient=self.moderator,
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            status="ACTIVE",
            key_fingerprint="abc123",
            salt=b"\x00" * 16,
            wrap_nonce=b"\x00" * 12,
            wrapped_dek=b"\x00" * 32,
            created_by=self.owner,
        )
        with self.assertRaises(RuntimeError):
            create_key_handoff(
                req=self.req,
                paper=paper,
                grant=grant,
                recipient=self.moderator,
                role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
                created_by=self.owner,
                access_key="test-key",
            )

    def test_pickup_handoff_key_raises(self):
        paper = self._upload()
        grant = SecureExamPaperAccessGrant.objects.create(
            secure_paper=paper,
            recipient=self.moderator,
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            status="ACTIVE",
            key_fingerprint="abc123",
            salt=b"\x00" * 16,
            wrap_nonce=b"\x00" * 12,
            wrapped_dek=b"\x00" * 32,
            created_by=self.owner,
        )
        handoff = SecureExamPaperKeyHandoff.objects.create(
            moderation_request=self.req,
            secure_exam_paper=paper,
            access_grant=grant,
            recipient=self.moderator,
            created_by=self.owner,
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            status=SecureExamPaperKeyHandoff.STATUS_PENDING,
            paper_version=paper.version,
        )
        with self.assertRaises(SecurePaperAccessError):
            pickup_handoff_key(handoff)

    def test_package_secret_unlock_still_works(self):
        self._upload()
        _, key = generate_package_secret(self.req, created_by=self.owner)
        self.client.login(username="ret_mod", password="ret-pass")
        unlock_url = reverse("exam_moderation_package_unlock", args=[self.req.pk])
        resp = self.client.post(unlock_url, {"access_key": key})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            ExamModerationPackageSecret.objects.filter(moderation_request=self.req).exists()
        )

    def test_final_export_still_works(self):
        pdf = _minimal_pdf_bytes()
        store_encrypted_exam_paper_upload(
            self.req,
            version=SecureExamPaper.VERSION_EXAM_1,
            plain_bytes=pdf,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
        )
        now = timezone.now()
        self.req.status = "MODERATION_APPROVED"
        self.req.approved_at = now
        self.req.final_export_available_until = now + timedelta(hours=24)
        self.req.tos_snapshot = {"rows": []}
        self.req.save()
        self.client.login(username="ret_owner", password="ret-pass")
        resp = self.client.get(
            reverse("exam_moderation_final_package_download", args=[self.req.pk])
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/zip")

    def test_purged_state_blocks_secure_file_access(self):
        pdf = _minimal_pdf_bytes()
        store_encrypted_exam_paper_upload(
            self.req,
            version=SecureExamPaper.VERSION_EXAM_1,
            plain_bytes=pdf,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
        )
        now = timezone.now()
        self.req.status = "MODERATION_APPROVED"
        self.req.approved_at = now
        self.req.final_export_available_until = now + timedelta(hours=24)
        self.req.tos_snapshot = {"rows": []}
        self.req.save()
        self.client.login(username="ret_owner", password="ret-pass")
        self.client.get(
            reverse("exam_moderation_final_package_download", args=[self.req.pk])
        )
        self.client.login(username="ret_hou", password="ret-pass")
        self.client.get(
            reverse("exam_moderation_final_package_download", args=[self.req.pk])
        )
        self.client.login(username="ret_mod", password="ret-pass")
        resp = self.client.get(
            reverse(
                "exam_moderation_submission_file_download",
                args=[self.req.pk, "exam_paper_v1"],
            )
        )
        self.assertIn(resp.status_code, (403, 404))
