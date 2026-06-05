"""EM-SEC-2: in-app secure key handoff for Exam Moderation."""

import json
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.catalog.models import Course
from apps.exam_moderation.key_handoff import pickup_handoff_key
from apps.exam_moderation.models import (
    ExamModerationRequest,
    SecureExamPaper,
    SecureExamPaperAccessGrant,
    SecureExamPaperKeyHandoff,
)
from apps.exam_moderation.paper_access import store_encrypted_exam_paper_upload
from apps.exam_moderation.secure_papers import SecurePaperAccessError
from apps.workflows.models import AuditLog

User = get_user_model()
PDF = b"%PDF-1.4 handoff test content"


@override_settings(SECRET_KEY="test-secret-key-for-exam-paper-storage-wrap")
class SecureKeyHandoffTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="ho_owner", email="ho_owner@example.com", password="ho-pass"
        )
        self.moderator = User.objects.create_user(
            username="ho_mod", email="ho_mod@example.com", password="ho-pass"
        )
        self.pc = User.objects.create_user(
            username="ho_pc", email="ho_pc@example.com", password="ho-pass"
        )
        self.other = User.objects.create_user(
            username="ho_other", email="ho_other@example.com", password="ho-pass"
        )
        self.superuser = User.objects.create_superuser(
            username="ho_su", email="ho_su@example.com", password="ho-pass"
        )
        self.course = Course.objects.create(
            code="HOEM101", title="Handoff Course", unit="EECE", active=True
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

    def _upload_v1(self):
        return store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )

    def test_upload_creates_handoff_without_plaintext_in_db(self):
        paper, access_key = self._upload_v1()
        handoff = SecureExamPaperKeyHandoff.objects.get(
            secure_exam_paper=paper,
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
        )
        self.assertEqual(handoff.status, SecureExamPaperKeyHandoff.STATUS_PENDING)
        self.assertTrue(handoff.sealed_key_blob)
        blob = json.dumps(
            {
                "sealed": handoff.sealed_key_blob.hex()
                if handoff.sealed_key_blob
                else "",
                "fingerprint": SecureExamPaperAccessGrant.objects.get(
                    pk=handoff.access_grant_id
                ).key_fingerprint,
            }
        )
        self.assertNotIn(access_key, blob)

    def test_moderator_picks_up_key_once(self):
        self._upload_v1()
        handoff = SecureExamPaperKeyHandoff.objects.get(
            recipient=self.moderator, status=SecureExamPaperKeyHandoff.STATUS_PENDING
        )
        self.client.login(username="ho_mod", password="ho-pass")
        url = reverse(
            "exam_moderation_key_handoff_pickup",
            args=[self.req.pk, "exam_paper_v1", handoff.pk],
        )
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Copy key")
        self.assertContains(resp, "Go to unlock page")
        handoff.refresh_from_db()
        self.assertEqual(handoff.status, SecureExamPaperKeyHandoff.STATUS_PICKED_UP)
        self.assertIsNone(handoff.sealed_key_blob)
        resp2 = self.client.post(url)
        self.assertContains(resp2, "no longer available", status_code=200)
        with self.assertRaises(SecurePaperAccessError):
            pickup_handoff_key(handoff)

    def test_wrong_user_cannot_pick_up(self):
        self._upload_v1()
        handoff = SecureExamPaperKeyHandoff.objects.get(recipient=self.moderator)
        self.client.login(username="ho_other", password="ho-pass")
        url = reverse(
            "exam_moderation_key_handoff_pickup",
            args=[self.req.pk, "exam_paper_v1", handoff.pk],
        )
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_lecturer_sees_status_not_key(self):
        self._upload_v1()
        self.req.status = "DRAFT"
        self.req.save(update_fields=["status"])
        self.client.login(username="ho_owner", password="ho-pass")
        resp = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Secure key delivery")
        self.assertContains(resp, "Pending pickup")
        self.assertNotRegex(resp.content.decode(), r'handoff-access-key')

    def test_superuser_not_assigned_cannot_pick_up(self):
        self._upload_v1()
        handoff = SecureExamPaperKeyHandoff.objects.get(recipient=self.moderator)
        self.client.login(username="ho_su", password="ho-pass")
        url = reverse(
            "exam_moderation_key_handoff_pickup",
            args=[self.req.pk, "exam_paper_v1", handoff.pk],
        )
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_return_revokes_pending_handoff(self):
        paper, key = self._upload_v1()
        handoff = SecureExamPaperKeyHandoff.objects.get(recipient=self.moderator)
        self.client.login(username="ho_mod", password="ho-pass")
        return_url = reverse("exam_moderation_moderator_return_to_lecturer", args=[self.req.pk])
        from apps.exam_moderation.step5_moderator import MODERATION_FORM_CHECKLIST_KEYS

        data = {f"mf5_ck_{k}": "YES" for k in MODERATION_FORM_CHECKLIST_KEYS}
        data["remarks"] = "Please revise."
        self.client.post(return_url, data)
        handoff.refresh_from_db()
        self.assertEqual(handoff.status, SecureExamPaperKeyHandoff.STATUS_REVOKED)
        unlock_url = reverse(
            "exam_moderation_exam_paper_unlock",
            args=[self.req.pk, "exam_paper_v1"],
        )
        self.assertEqual(
            self.client.post(unlock_url, {"access_key": key}).status_code,
            200,
        )

    def test_reupload_creates_new_handoff_old_key_fails(self):
        paper, key1 = self._upload_v1()
        handoff1 = SecureExamPaperKeyHandoff.objects.get(recipient=self.moderator)
        self.client.login(username="ho_mod", password="ho-pass")
        pickup_url = reverse(
            "exam_moderation_key_handoff_pickup",
            args=[self.req.pk, "exam_paper_v1", handoff1.pk],
        )
        self.client.post(pickup_url)
        _, key2 = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF + b"v2",
            original_filename="exam2.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.assertNotEqual(key1, key2)
        unlock_url = reverse(
            "exam_moderation_exam_paper_unlock",
            args=[self.req.pk, "exam_paper_v1"],
        )
        denied = self.client.post(unlock_url, {"access_key": key1})
        self.assertEqual(denied.status_code, 200)
        self.assertContains(denied, "Access denied")

    def test_handoff_audit_has_no_plaintext_key(self):
        self._upload_v1()
        for log in AuditLog.objects.filter(action__startswith="EXAM_PAPER_KEY_HANDOFF"):
            blob = json.dumps({"before": log.before, "after": log.after})
            self.assertNotIn("access_key", blob.lower())
            self.assertNotIn("%PDF", blob)

    def test_pc_handoff_only_when_package_with_pc(self):
        self._upload_v1()
        self.client.login(username="ho_pc", password="ho-pass")
        self.assertEqual(
            self.client.get(reverse("exam_moderation_review", args=[self.req.pk])).status_code,
            200,
        )
        self.assertFalse(
            SecureExamPaperKeyHandoff.objects.filter(
                role=SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR
            ).exists()
        )
        self.req.status = "SUBMITTED_TO_PROGRAM_COORDINATOR"
        self.req.save(update_fields=["status"])
        self.client.get(reverse("exam_moderation_review", args=[self.req.pk]))
        self.assertTrue(
            SecureExamPaperKeyHandoff.objects.filter(
                role=SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR,
                status=SecureExamPaperKeyHandoff.STATUS_PENDING,
            ).exists()
        )
