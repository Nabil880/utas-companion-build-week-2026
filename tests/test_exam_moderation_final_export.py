"""EM-SEC-4C / EM-SEC-4E: final approved package export, dual-actor download, auto-purge."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.catalog.models import Course
from apps.exam_moderation.final_export import (
    ACTOR_HOU,
    ACTOR_LECTURER,
    FINAL_EXPORT_WINDOW,
    PURGE_REASON_BOTH_DOWNLOADED,
    PURGE_REASON_EXPIRED_WINDOW,
    check_final_export_download,
    open_final_export_window,
    purge_expired_final_exports,
    purge_if_final_export_window_expired,
    purge_secure_uploads_after_final_export,
    user_is_hou_for_exam_moderation_request,
)
from apps.exam_moderation.models import ExamModerationRequest, SecureExamPaper
from apps.exam_moderation.paper_access import store_encrypted_exam_paper_upload
from apps.exam_moderation.views import _audit
from apps.workflows.models import AuditLog

User = get_user_model()


def _minimal_pdf_bytes() -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, "Exam paper page 1")
    c.showPage()
    c.drawString(72, 720, "Exam paper page 2")
    c.save()
    return buf.getvalue()


@override_settings(SECRET_KEY="test-secret-key-for-exam-paper-storage-wrap")
class ExamModerationFinalExportTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.role_hou = Role.objects.create(key="HOU", name="Head of Unit")
        self.role_lecturer = Role.objects.create(key="LECTURER", name="Lecturer")
        self.owner = User.objects.create_user(
            username="fe_owner",
            email="fe_owner@example.com",
            password="fe-pass",
        )
        self.moderator = User.objects.create_user(
            username="fe_mod",
            email="fe_mod@example.com",
            password="fe-pass",
        )
        self.pc = User.objects.create_user(
            username="fe_pc",
            email="fe_pc@example.com",
            password="fe-pass",
        )
        self.hou = User.objects.create_user(
            username="fe_hou",
            email="fe_hou@example.com",
            password="fe-pass",
        )
        self.hou_other = User.objects.create_user(
            username="fe_hou_other",
            email="fe_hou_other@example.com",
            password="fe-pass",
        )
        self.superuser = User.objects.create_superuser(
            username="fe_su",
            email="fe_su@example.com",
            password="fe-pass",
        )
        StaffProfile.objects.create(
            user=self.hou,
            name="HoU EECE",
            email=self.hou.email,
            role=self.role_hou,
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=self.hou_other,
            name="HoU Other",
            email=self.hou_other.email,
            role=self.role_hou,
            unit="Mathematics Unit",
            specialization="Applied Mathematics",
        )
        self.course = Course.objects.create(
            code="FEEM101",
            title="Final Export Course",
            unit="EECE",
            specialization="Computer Engineering",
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
            status="MODERATION_APPROVED",
            approved_at=timezone.now(),
            tos_generated_ok=True,
            tos_snapshot={"rows": []},
        )
        self.pdf = _minimal_pdf_bytes()

    def _upload(self, version=SecureExamPaper.VERSION_EXAM_1, body=None, filename=None):
        body = body if body is not None else self.pdf
        filename = filename or f"v{version}.pdf"
        return store_encrypted_exam_paper_upload(
            self.req,
            version=version,
            plain_bytes=body,
            original_filename=filename,
            content_type="application/pdf",
            uploaded_by=self.owner,
        )

    def _open_window(self):
        open_final_export_window(self.req, actor=self.pc, audit_fn=_audit)
        self.req.refresh_from_db()

    def _approve_with_uploads(self):
        self._upload(SecureExamPaper.VERSION_EXAM_1)
        self._open_window()

    def _download_as(self, user, password="fe-pass"):
        self.client.login(username=user.username, password=password)
        return self.client.get(
            reverse("exam_moderation_final_package_download", args=[self.req.pk])
        )

    def test_pc_approval_sets_final_export_window(self):
        self._upload()
        approved_at = timezone.now()
        self.req.approved_at = approved_at
        self.req.save(update_fields=["approved_at"])
        open_final_export_window(self.req, actor=self.pc, audit_fn=_audit)
        self.req.refresh_from_db()
        self.assertIsNotNone(self.req.final_export_available_until)
        delta = self.req.final_export_available_until - approved_at
        self.assertAlmostEqual(delta.total_seconds(), FINAL_EXPORT_WINDOW.total_seconds(), delta=5)
        log = AuditLog.objects.filter(action="EXAM_FINAL_EXPORT_AVAILABLE").first()
        self.assertIsNotNone(log)
        blob = json.dumps(log.after or {})
        self.assertNotIn("secret", blob.lower())

    def test_lecturer_can_download_once_during_window(self):
        self._approve_with_uploads()
        r = self._download_as(self.owner)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/zip")

    def test_hou_can_download_once_during_window(self):
        self._approve_with_uploads()
        r = self._download_as(self.hou)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/zip")

    def test_lecturer_download_does_not_purge_until_hou_downloads(self):
        paper = self._upload()
        self._open_window()
        paper_id = paper.pk
        self._download_as(self.owner)
        paper = SecureExamPaper.objects.get(pk=paper_id)
        self.assertTrue(paper.is_active)
        self.req.refresh_from_db()
        self.assertIsNone(self.req.secure_uploads_purged_at)
        self.assertIsNotNone(self.req.final_export_lecturer_downloaded_at)

    def test_hou_download_does_not_purge_until_lecturer_downloads(self):
        paper = self._upload()
        self._open_window()
        paper_id = paper.pk
        self._download_as(self.hou)
        paper = SecureExamPaper.objects.get(pk=paper_id)
        self.assertTrue(paper.is_active)
        self.req.refresh_from_db()
        self.assertIsNone(self.req.secure_uploads_purged_at)
        self.assertIsNotNone(self.req.final_export_hou_downloaded_at)

    def test_second_actor_download_triggers_immediate_purge(self):
        paper = self._upload()
        self._open_window()
        paper_id = paper.pk
        self._download_as(self.owner)
        self._download_as(self.hou)
        paper = SecureExamPaper.objects.get(pk=paper_id)
        self.assertFalse(paper.is_active)
        self.req.refresh_from_db()
        self.assertIsNotNone(self.req.secure_uploads_purged_at)
        purge_log = AuditLog.objects.filter(
            action="EXAM_SECURE_UPLOADS_PURGED_AFTER_EXPORT"
        ).first()
        self.assertIsNotNone(purge_log)
        self.assertEqual(purge_log.after.get("purged_reason"), PURGE_REASON_BOTH_DOWNLOADED)

    def test_same_actor_cannot_download_twice(self):
        self._approve_with_uploads()
        url = reverse("exam_moderation_final_package_download", args=[self.req.pk])
        self.client.login(username="fe_owner", password="fe-pass")
        self.assertEqual(self.client.get(url).status_code, 200)
        r2 = self.client.get(url)
        self.assertEqual(r2.status_code, 302)
        self.req.refresh_from_db()
        allowed, msg = check_final_export_download(self.req, self.owner)
        self.assertFalse(allowed)
        self.assertIn("already downloaded", msg.lower())

    def test_moderator_pc_cannot_download_unless_eligible(self):
        self._approve_with_uploads()
        self.assertFalse(check_final_export_download(self.req, self.moderator)[0])
        self.assertFalse(check_final_export_download(self.req, self.pc)[0])

    def test_unrelated_hou_cannot_download(self):
        self._approve_with_uploads()
        self.assertFalse(user_is_hou_for_exam_moderation_request(self.hou_other, self.req))
        allowed, _ = check_final_export_download(self.req, self.hou_other)
        self.assertFalse(allowed)
        r = self._download_as(self.hou_other)
        self.assertEqual(r.status_code, 302)

    def test_expired_window_triggers_lazy_purge(self):
        paper = self._upload()
        self._open_window()
        self.req.final_export_available_until = timezone.now() - timedelta(minutes=1)
        self.req.save(update_fields=["final_export_available_until"])
        purge_if_final_export_window_expired(self.req, actor=self.owner, audit_fn=_audit)
        self.req.refresh_from_db()
        paper.refresh_from_db()
        self.assertIsNotNone(self.req.secure_uploads_purged_at)
        self.assertFalse(paper.is_active)
        expiry_log = AuditLog.objects.filter(action="EXAM_FINAL_EXPORT_EXPIRED").first()
        self.assertIsNotNone(expiry_log)
        purge_log = AuditLog.objects.filter(
            action="EXAM_SECURE_UPLOADS_PURGED_AFTER_EXPIRY"
        ).first()
        self.assertIsNotNone(purge_log)
        self.assertEqual(purge_log.after.get("purged_reason"), PURGE_REASON_EXPIRED_WINDOW)

    def test_expired_window_blocks_lecturer_and_hou_download(self):
        self._approve_with_uploads()
        self.req.final_export_available_until = timezone.now() - timedelta(minutes=1)
        self.req.save(update_fields=["final_export_available_until"])
        self.assertFalse(check_final_export_download(self.req, self.owner)[0])
        self.assertFalse(check_final_export_download(self.req, self.hou)[0])

    def test_expiry_audit_created_once(self):
        self._approve_with_uploads()
        self.req.final_export_available_until = timezone.now() - timedelta(minutes=1)
        self.req.save(update_fields=["final_export_available_until"])
        purge_if_final_export_window_expired(self.req, actor=self.owner, audit_fn=_audit)
        purge_if_final_export_window_expired(self.req, actor=self.owner, audit_fn=_audit)
        self.assertEqual(AuditLog.objects.filter(action="EXAM_FINAL_EXPORT_EXPIRED").count(), 1)

    def test_after_purge_unlock_and_download_blocked(self):
        from apps.exam_moderation.package_secret import generate_package_secret

        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])
        self._upload()
        generate_package_secret(self.req, created_by=self.owner)
        self.req.status = "MODERATION_APPROVED"
        self.req.save(update_fields=["status"])
        self._open_window()
        self._download_as(self.owner)
        self._download_as(self.hou)
        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])
        self.client.login(username="fe_mod", password="fe-pass")
        r_unlock = self.client.get(reverse("exam_moderation_package_unlock", args=[self.req.pk]))
        self.assertEqual(r_unlock.status_code, 403)
        r_dl = self.client.get(
            reverse(
                "exam_moderation_submission_file_download",
                args=[self.req.pk, "exam_paper_v1"],
            )
        )
        self.assertIn(r_dl.status_code, (403, 404))

    def test_audit_payloads_contain_no_secrets_or_exam_content(self):
        self._approve_with_uploads()
        self._download_as(self.owner)
        self._download_as(self.hou)
        for action in (
            "EXAM_FINAL_EXPORT_AVAILABLE",
            "EXAM_FINAL_EXPORT_DOWNLOADED",
            "EXAM_SECURE_UPLOADS_PURGED_AFTER_EXPORT",
        ):
            for log in AuditLog.objects.filter(action=action):
                blob = json.dumps({"before": log.before, "after": log.after})
                self.assertNotIn(self.pdf.decode("latin-1")[:20], blob)
                self.assertNotIn("access_key", blob.lower())
                self.assertNotIn("package_secret", blob.lower())

    def test_ui_shows_lecturer_hou_download_status(self):
        self._approve_with_uploads()
        self.client.login(username="fe_owner", password="fe-pass")
        r = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        body = r.content.decode()
        self.assertIn("Lecturer:", body)
        self.assertIn("Head of Unit:", body)
        self.assertIn("not yet downloaded", body)

    def test_hou_sees_final_export_page(self):
        self._approve_with_uploads()
        self.client.login(username="fe_hou", password="fe-pass")
        r = self.client.get(reverse("exam_moderation_final_export_page", args=[self.req.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn("Download final approved exam package", r.content.decode())

    def test_lecturer_sees_final_package_button_during_window(self):
        self._approve_with_uploads()
        self.client.login(username="fe_owner", password="fe-pass")
        r = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("Download final approved exam package", body)

    def test_moderator_pc_do_not_see_final_export_button(self):
        self._approve_with_uploads()
        self.client.login(username="fe_mod", password="fe-pass")
        r_mod = self.client.get(reverse("exam_moderation_review", args=[self.req.pk]))
        self.assertEqual(r_mod.status_code, 302)
        self.client.login(username="fe_pc", password="fe-pass")
        r_pc = self.client.get(reverse("exam_moderation_review", args=[self.req.pk]))
        self.assertEqual(r_pc.status_code, 200)
        self.assertNotIn("Download final approved exam package", r_pc.content.decode())

    def test_package_contains_manifest(self):
        self._approve_with_uploads()
        r = self._download_as(self.owner)
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        self.assertIn("MANIFEST.txt", zf.namelist())
        manifest = zf.read("MANIFEST.txt").decode("utf-8")
        self.assertIn("Final Approved Exam Package", manifest)
        self.assertNotIn("secret", manifest.lower())

    def test_download_sets_per_actor_fields(self):
        self._approve_with_uploads()
        self._download_as(self.owner)
        self.req.refresh_from_db()
        self.assertIsNotNone(self.req.final_export_lecturer_downloaded_at)
        self.assertEqual(self.req.final_export_lecturer_downloaded_by_id, self.owner.id)
        self.assertIsNotNone(self.req.final_export_downloaded_at)

    def test_purge_is_idempotent(self):
        self._approve_with_uploads()
        self._download_as(self.owner)
        self._download_as(self.hou)
        self.req.refresh_from_db()
        result = purge_secure_uploads_after_final_export(
            self.req, actor=self.owner, audit_fn=_audit
        )
        self.assertTrue(result["already_purged"])

    def test_signed_pdf_export_blocked_for_secure_uploads(self):
        self._approve_with_uploads()
        self.client.login(username="fe_owner", password="fe-pass")
        r = self.client.get(
            reverse("exam_moderation_exam_paper_signed_pdf_export", args=[self.req.pk])
        )
        self.assertEqual(r.status_code, 302)
        follow = self.client.get(r.url)
        self.assertIn("final approved package", follow.content.decode().lower())

    def test_workflow_metadata_and_audit_logs_remain_after_purge(self):
        self._approve_with_uploads()
        audit_before = AuditLog.objects.count()
        self._download_as(self.owner)
        self._download_as(self.hou)
        self.assertTrue(ExamModerationRequest.objects.filter(pk=self.req.pk).exists())
        self.assertGreaterEqual(AuditLog.objects.count(), audit_before)

    def test_no_manual_purge_button_in_ui(self):
        self._approve_with_uploads()
        self.client.login(username="fe_owner", password="fe-pass")
        for url_name in ("exam_moderation_edit", "exam_moderation_final_export_page"):
            r = self.client.get(reverse(url_name, args=[self.req.pk]))
            body = r.content.decode().lower()
            self.assertNotIn("manual purge", body)
            self.assertNotIn("purge secure", body)

    def test_superuser_cannot_download_final_package(self):
        self._approve_with_uploads()
        allowed, _ = check_final_export_download(self.req, self.superuser)
        self.assertFalse(allowed)

    def test_management_command_purges_expired_requests(self):
        paper = self._upload()
        self._open_window()
        self.req.final_export_available_until = timezone.now() - timedelta(minutes=1)
        self.req.save(update_fields=["final_export_available_until"])
        out = StringIO()
        call_command("purge_expired_exam_exports", stdout=out)
        self.req.refresh_from_db()
        paper.refresh_from_db()
        self.assertIsNotNone(self.req.secure_uploads_purged_at)
        self.assertFalse(paper.is_active)
        self.assertIn("purged 1", out.getvalue().lower())

    def test_management_command_is_idempotent(self):
        self._approve_with_uploads()
        self.req.final_export_available_until = timezone.now() - timedelta(minutes=1)
        self.req.save(update_fields=["final_export_available_until"])
        call_command("purge_expired_exam_exports", stdout=StringIO())
        count_after_first = AuditLog.objects.filter(
            action="EXAM_SECURE_UPLOADS_PURGED_AFTER_EXPIRY"
        ).count()
        call_command("purge_expired_exam_exports", stdout=StringIO())
        count_after_second = AuditLog.objects.filter(
            action="EXAM_SECURE_UPLOADS_PURGED_AFTER_EXPIRY"
        ).count()
        self.assertEqual(count_after_first, count_after_second)

    def test_upload_ui_still_structured_slots_only(self):
        self.client.login(username="fe_owner", password="fe-pass")
        self.req.status = "DRAFT"
        self.req.number_of_students_enrolled = 25
        self.req.save(update_fields=["status", "number_of_students_enrolled"])
        r = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        body = r.content.decode()
        self.assertIn("Exam paper — Version 1", body)
        self.assertIn("Exam paper — Version 2", body)
        self.assertIn("Key answers", body)
        self.assertNotIn("Supporting documents", body)
        self.assertNotIn("upload a ZIP", body.lower())

    def test_download_audit_includes_actor_type(self):
        self._approve_with_uploads()
        self._download_as(self.hou)
        log = AuditLog.objects.filter(action="EXAM_FINAL_EXPORT_DOWNLOADED").first()
        self.assertEqual(log.after.get("actor_type"), ACTOR_HOU)

    def test_hou_scope_helper(self):
        self.assertTrue(user_is_hou_for_exam_moderation_request(self.hou, self.req))
        self.assertFalse(user_is_hou_for_exam_moderation_request(self.hou_other, self.req))
        self.assertFalse(user_is_hou_for_exam_moderation_request(self.owner, self.req))

    def test_batch_purge_expired_final_exports(self):
        self._approve_with_uploads()
        self.req.final_export_available_until = timezone.now() - timedelta(minutes=1)
        self.req.save(update_fields=["final_export_available_until"])
        result = purge_expired_final_exports(now=timezone.now(), audit_fn=_audit)
        self.assertGreaterEqual(result["processed"], 1)
        self.assertGreaterEqual(result["purged"], 1)
