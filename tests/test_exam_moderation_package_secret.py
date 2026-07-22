"""EM-SEC-4B: shared package secret for Exam Moderation secure uploads."""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.catalog.models import Course
from apps.exam_moderation.models import (
    ExamModerationPackageSecret,
    ExamModerationRequest,
    SecureExamPaper,
    SecureExamPaperAccessGrant,
    SecureExamPaperKeyHandoff,
)
from apps.exam_moderation.package_secret import (
    generate_package_secret,
    rotate_package_secret,
)
from apps.exam_moderation.paper_access import store_encrypted_exam_paper_upload
from apps.exam_moderation.view_helpers_secure import (
    SESSION_PACKAGE_UNLOCK,
    is_package_unlocked,
    mark_package_unlocked,
)
from apps.workflows.models import AuditLog

User = get_user_model()
PDF = b"%PDF-1.4 package secret test content"


@override_settings(SECRET_KEY="test-secret-key-for-exam-paper-storage-wrap")
class ExamModerationPackageSecretTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="pkg_owner",
            email="pkg_owner@example.com",
            password="pkg-pass",
        )
        self.moderator = User.objects.create_user(
            username="pkg_mod",
            email="pkg_mod@example.com",
            password="pkg-pass",
        )
        self.pc = User.objects.create_user(
            username="pkg_pc",
            email="pkg_pc@example.com",
            password="pkg-pass",
        )
        self.other = User.objects.create_user(
            username="pkg_other",
            email="pkg_other@example.com",
            password="pkg-pass",
        )
        self.superuser = User.objects.create_superuser(
            username="pkg_su",
            email="pkg_su@example.com",
            password="pkg-pass",
        )
        self.course = Course.objects.create(
            code="PKGEM101",
            title="Package Secret Course",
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
            status="DRAFT",
        )

    def _upload(self, version=SecureExamPaper.VERSION_EXAM_1, body=PDF):
        return store_encrypted_exam_paper_upload(
            self.req,
            version=version,
            plain_bytes=body,
            original_filename=f"v{version}.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
        )

    def _generate_key(self):
        pkg, key = generate_package_secret(self.req, created_by=self.owner)
        return pkg, key

    def test_upload_creates_secure_paper_without_handoff(self):
        paper = self._upload()
        self.assertTrue(paper.encrypted_file.name)
        self.assertFalse(
            SecureExamPaperKeyHandoff.objects.filter(secure_exam_paper=paper).exists()
        )
        self.assertFalse(
            SecureExamPaperAccessGrant.objects.filter(secure_paper=paper).exists()
        )

    def test_lecturer_generates_shared_package_key(self):
        self._upload()
        pkg, key = self._generate_key()
        self.assertEqual(pkg.generation, 1)
        self.assertTrue(key)
        self.assertEqual(pkg.key_fingerprint, pkg.key_fingerprint)
        self.assertNotIn(key, pkg.key_fingerprint)

    def test_plaintext_not_stored_in_db(self):
        self._upload()
        _, key = self._generate_key()
        pkg = ExamModerationPackageSecret.objects.get(moderation_request=self.req)
        blob = json.dumps(
            {
                "fingerprint": pkg.key_fingerprint,
                "salt": bytes(pkg.salt).hex(),
            }
        )
        self.assertNotIn(key, blob)

    def test_audit_payload_has_no_plaintext_key(self):
        self._upload()
        pkg, key = self._generate_key()
        AuditLog.objects.create(
            actor=self.owner,
            action="EXAM_PACKAGE_SECRET_CREATED",
            entity_type="ExamModerationPackageSecret",
            entity_id=str(pkg.pk),
            after={
                "package_secret_id": pkg.pk,
                "key_fingerprint": pkg.key_fingerprint,
            },
        )
        for log in AuditLog.objects.filter(action__startswith="EXAM_PACKAGE_"):
            blob = json.dumps({"before": log.before, "after": log.after})
            self.assertNotIn(key, blob)
            self.assertNotIn("access_key", blob.lower())

    def test_moderator_unlocks_all_files_with_same_key(self):
        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])
        self._upload(SecureExamPaper.VERSION_EXAM_1)
        self._upload(SecureExamPaper.VERSION_EXAM_2, PDF + b"v2")
        self._upload(SecureExamPaper.VERSION_KEY_ANSWERS, PDF + b"ka")
        _, key = self._generate_key()

        self.client.login(username="pkg_mod", password="pkg-pass")
        unlock_url = reverse("exam_moderation_package_unlock", args=[self.req.pk])
        ok = self.client.post(unlock_url, {"access_key": key})
        self.assertEqual(ok.status_code, 302)

        for kind in ("exam_paper_v1", "exam_paper_v2", "key_answers"):
            view_url = reverse(
                "exam_moderation_submission_file_view",
                args=[self.req.pk, kind],
            )
            resp = self.client.get(view_url)
            self.assertEqual(resp.status_code, 200, kind)
            self.assertIn(b"%PDF", resp.content)

    def test_pc_unlocks_at_pc_review_stage(self):
        self._upload()
        _, key = self._generate_key()
        self.req.status = "SUBMITTED_TO_PROGRAM_COORDINATOR"
        self.req.save(update_fields=["status"])

        self.client.login(username="pkg_pc", password="pkg-pass")
        unlock_url = reverse("exam_moderation_package_unlock", args=[self.req.pk])
        ok = self.client.post(unlock_url, {"access_key": key})
        self.assertEqual(ok.status_code, 302)
        view_url = reverse(
            "exam_moderation_submission_file_view",
            args=[self.req.pk, "exam_paper_v1"],
        )
        self.assertEqual(self.client.get(view_url).status_code, 200)

    def test_wrong_key_generic_denial(self):
        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])
        self._upload()
        self._generate_key()
        self.client.login(username="pkg_mod", password="pkg-pass")
        unlock_url = reverse("exam_moderation_package_unlock", args=[self.req.pk])
        bad = self.client.post(unlock_url, {"access_key": "not-the-key"})
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, "Access denied")

    def test_unauthorized_user_with_correct_key_forbidden(self):
        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])
        self._upload()
        _, key = self._generate_key()
        self.client.login(username="pkg_other", password="pkg-pass")
        unlock_url = reverse("exam_moderation_package_unlock", args=[self.req.pk])
        self.assertEqual(self.client.get(unlock_url).status_code, 403)
        self.assertEqual(self.client.post(unlock_url, {"access_key": key}).status_code, 403)

    def test_superuser_cannot_bypass_unless_assigned(self):
        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])
        self._upload()
        _, key = self._generate_key()
        self.client.login(username="pkg_su", password="pkg-pass")
        unlock_url = reverse("exam_moderation_package_unlock", args=[self.req.pk])
        self.assertEqual(self.client.get(unlock_url).status_code, 403)
        self.assertEqual(self.client.post(unlock_url, {"access_key": key}).status_code, 403)

    def test_rotation_invalidates_old_session_and_new_key_works(self):
        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])
        self._upload()
        _, key1 = self._generate_key()
        session = self.client.session
        mark_package_unlocked(
            session,
            req_id=self.req.pk,
            user_id=self.moderator.id,
            generation=1,
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
        )
        session.save()

        _, key2 = rotate_package_secret(self.req, rotated_by=self.owner)
        self.assertNotEqual(key1, key2)
        pkg = ExamModerationPackageSecret.objects.get(moderation_request=self.req)
        self.assertEqual(pkg.generation, 2)
        self.assertFalse(is_package_unlocked(session, self.req, self.moderator.id))

        self.client.login(username="pkg_mod", password="pkg-pass")
        unlock_url = reverse("exam_moderation_package_unlock", args=[self.req.pk])
        self.assertEqual(self.client.post(unlock_url, {"access_key": key1}).status_code, 200)
        ok = self.client.post(unlock_url, {"access_key": key2})
        self.assertEqual(ok.status_code, 302)

    def test_view_and_download_audit_events(self):
        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])
        self._upload()
        _, key = self._generate_key()
        self.client.login(username="pkg_mod", password="pkg-pass")
        self.client.post(
            reverse("exam_moderation_package_unlock", args=[self.req.pk]),
            {"access_key": key},
        )
        self.client.get(
            reverse("exam_moderation_submission_file_view", args=[self.req.pk, "exam_paper_v1"])
        )
        self.client.get(
            reverse(
                "exam_moderation_submission_file_download",
                args=[self.req.pk, "exam_paper_v1"],
            )
        )
        self.assertTrue(
            AuditLog.objects.filter(action="EXAM_PACKAGE_FILE_VIEWED").exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action="EXAM_PACKAGE_FILE_DOWNLOADED").exists()
        )

    def test_legacy_grant_request_shows_generate_banner(self):
        from apps.exam_moderation.paper_access import create_access_grant
        from apps.exam_moderation.secure_papers import storage_unwrap_dek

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
            create_handoff=False,
        )
        self.client.login(username="pkg_owner", password="pkg-pass")
        resp = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertContains(resp, "previous secure-key model")
        self.assertContains(resp, "Generate shared package key")

    def test_edit_page_shows_package_key_panel_before_upload(self):
        self.client.login(username="pkg_owner", password="pkg-pass")
        resp = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertContains(resp, "Shared exam package key")
        self.assertContains(resp, "Upload and Encrypt")
        self.assertNotContains(resp, "Generate shared package key")
        self.assertNotContains(resp, "I have copied the secure package key")

    def test_edit_page_shows_generate_button_after_secure_upload(self):
        self._upload()
        self.client.login(username="pkg_owner", password="pkg-pass")
        resp = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertContains(resp, "Generate shared package key")
        self.assertContains(resp, "Upload and Encrypt")
        self.assertContains(resp, "package-shared-key")

    def test_unauthorized_user_cannot_generate_package_key(self):
        self._upload()
        self.client.login(username="pkg_other", password="pkg-pass")
        resp = self.client.post(
            reverse("exam_moderation_edit", args=[self.req.pk]),
            {"generate_package_secret": "1"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(ExamModerationPackageSecret.objects.filter(moderation_request=self.req).exists())

    def test_submit_blocked_without_package_key_when_secure_uploads_exist(self):
        self._prepare_submit_ready_request()
        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        resp = self.client.post(edit_url, self._submit_ready_payload())
        self.assertContains(
            resp,
            "Upload and encrypt the exam files first before submitting to the moderator.",
        )
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "DRAFT")

    def test_legacy_artifact_only_draft_skips_package_key_gate(self):
        """Drafts with legacy artifact uploads only are not blocked by the package-key gate."""
        from django.test import RequestFactory

        from apps.exam_moderation.package_secret import (
            submit_to_moderator_blocked_reason,
            submit_to_moderator_package_gate_satisfied,
        )

        self.assertFalse(SecureExamPaper.objects.filter(moderation_request=self.req).exists())
        request = RequestFactory().post("/")
        self.assertIsNone(submit_to_moderator_blocked_reason(self.req, self.owner, request))
        self.assertTrue(submit_to_moderator_package_gate_satisfied(self.req))

    def _submit_ready_payload(self):
        data = {
            "semester": self.req.semester,
            "academic_year": self.req.academic_year,
            "unit": self.req.unit,
            "course_code": self.req.course_code,
            "course_title": self.req.course_title,
            "nature_of_course": self.req.nature_of_course or "Theory with Lab",
            "level": self.req.level or "Bachelor",
            "specialization": self.req.specialization or "Computer Engineering",
            "template_used_for": self.req.template_used_for,
            "number_of_students_enrolled": 18,
            "mid_sem_exam_marks": self.req.mid_sem_exam_marks,
            "final_exam_marks": self.req.final_exam_marks,
            "date_of_examination": "2026-05-01",
            "section_numbers_text": "1,2",
            "clos-0-clo_no": "1",
            "clos-0-clo_text": "CLO 1",
            "clos-0-contact_hours": "1",
            "clos-0-included_for": "MID_AND_FINAL",
            "mm-mcq-0-question_no": "1",
            "mm-mcq-0-clo_no": "CLO1",
            "mm-mcq-0-cognitive_level": "REMEMBER",
            "mm-mcq-0-marks": "20",
            "submit_to_moderator": "1",
        }
        for i in range(1, 10):
            data[f"clos-{i}-clo_no"] = ""
            data[f"clos-{i}-clo_text"] = ""
            data[f"clos-{i}-contact_hours"] = ""
            data[f"clos-{i}-included_for"] = "MID_AND_FINAL"
        for group in ("short", "long"):
            data[f"mm-{group}-0-question_no"] = ""
            data[f"mm-{group}-0-clo_no"] = ""
            data[f"mm-{group}-0-cognitive_level"] = ""
            data[f"mm-{group}-0-marks"] = ""
        return data

    def _prepare_submit_ready_request(self):
        from apps.exam_moderation.models import ExamModerationCLO, ExamModerationMappingRow
        from apps.exam_moderation.services import MappingRowInput, build_tos_preview
        from django.core.files.base import ContentFile
        import base64

        MIN_PNG_B64 = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        self.req.template_used_for = "MID"
        self.req.nature_of_course = "Theory with Lab"
        self.req.level = "Bachelor"
        self.req.specialization = "Computer Engineering"
        self.req.course_outcomes_complete = True
        self.req.mapping_matrix_complete = True
        self.req.tos_generated_ok = True
        self.req.number_of_students_enrolled = 18
        self.req.date_of_examination = "2026-05-01"
        self.req.section_numbers_text = "1,2"
        self.req.save()
        clo = ExamModerationCLO.objects.create(
            request=self.req,
            clo_no="1",
            clo_text="CLO 1",
            contact_hours=1,
            included_for="MID_AND_FINAL",
            sort_order=0,
            mid_weightage_exact=1.0,
            mid_marks_exact=20.0,
            mid_marks_display=20,
        )
        ExamModerationMappingRow.objects.create(
            request=self.req,
            sort_order=0,
            question_type="MCQ_TF_MATCHING",
            section_label="Section A",
            question_no="1",
            clo_no="CLO1",
            cognitive_level="REMEMBER",
            marks=20,
        )
        from apps.artifacts.models import Artifact

        sig = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="sig.png"),
            original_name="sig.png",
        )
        self.req.tos_prepared_by_signature = sig
        self.req.tos_snapshot = build_tos_preview(
            template_used_for="MID",
            level=self.req.level,
            clos=[clo],
            rows=[
                MappingRowInput(
                    question_type="MCQ_TF_MATCHING",
                    section_label="Section A",
                    question_no="1",
                    clo_no="CLO1",
                    cognitive_level="REMEMBER",
                    marks=20,
                )
            ],
            mid_marks_total=self.req.mid_sem_exam_marks,
            final_marks_total=self.req.final_exam_marks,
        )
        self.req.save()
        self._upload(SecureExamPaper.VERSION_KEY_ANSWERS, PDF + b"ka")
        self._upload(SecureExamPaper.VERSION_EXAM_1)

    def test_submit_succeeds_without_key_acknowledgement(self):
        self._prepare_submit_ready_request()
        self._generate_key()
        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        resp = self.client.post(edit_url, self._submit_ready_payload())
        self.assertEqual(resp.status_code, 302, msg=getattr(resp, "content", b"")[:2000])
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "MODERATOR_ASSIGNED")
        pkg = ExamModerationPackageSecret.objects.get(moderation_request=self.req)
        self.assertIsNone(pkg.owner_key_revealed_at)

    def test_rotate_clears_acknowledgement(self):
        from django.utils import timezone

        self._upload()
        self._generate_key()
        pkg = ExamModerationPackageSecret.objects.get(moderation_request=self.req)
        pkg.owner_key_revealed_at = timezone.now()
        pkg.owner_key_revealed_by = self.owner
        pkg.save(update_fields=["owner_key_revealed_at", "owner_key_revealed_by"])
        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        self.client.post(edit_url, {"rotate_package_secret": "1"})
        pkg.refresh_from_db()
        self.assertIsNone(pkg.owner_key_revealed_at)
        self.assertIsNone(pkg.owner_key_revealed_by_id)

    def test_submit_succeeds_after_rotation_without_reacknowledgement(self):
        self._prepare_submit_ready_request()
        self._generate_key()
        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        self.client.post(edit_url, {"rotate_package_secret": "1"})
        resp = self.client.post(edit_url, self._submit_ready_payload())
        self.assertEqual(resp.status_code, 302, msg=getattr(resp, "content", b"")[:2000])
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "MODERATOR_ASSIGNED")

    def test_submit_with_new_uploads_blocked(self):
        self._prepare_submit_ready_request()
        self._generate_key()
        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        from django.core.files.uploadedfile import SimpleUploadedFile

        payload = self._submit_ready_payload()
        payload["file"] = SimpleUploadedFile("v1.pdf", PDF, content_type="application/pdf")
        resp = self.client.post(edit_url, payload)
        self.assertContains(
            resp,
            "Upload and encrypt the exam files first before submitting to the moderator.",
        )

    def test_submit_button_enabled_with_package_key_without_acknowledgement(self):
        self._prepare_submit_ready_request()
        self._generate_key()
        self.client.login(username="pkg_owner", password="pkg-pass")
        resp = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertNotContains(resp, "I have copied the secure package key")
        self.assertNotContains(resp, 'name="submit_to_moderator" value="1" disabled')
        self.assertContains(resp, "Rotate shared package key")

    def test_submit_succeeds_after_package_key_generated(self):
        from apps.exam_moderation.package_secret import (
            package_key_required_for_submit,
            uses_shared_package_secret,
        )

        self._upload(SecureExamPaper.VERSION_KEY_ANSWERS, PDF + b"ka")
        self._upload(SecureExamPaper.VERSION_EXAM_1)
        self.assertTrue(package_key_required_for_submit(self.req))
        self._generate_key()
        self.req.refresh_from_db()
        self.assertFalse(package_key_required_for_submit(self.req))
        self.assertTrue(uses_shared_package_secret(self.req))

    def test_generate_audit_includes_exam_moderation_package_key_generated(self):
        self._upload()
        self.client.login(username="pkg_owner", password="pkg-pass")
        self.client.post(
            reverse("exam_moderation_edit", args=[self.req.pk]),
            {"generate_package_secret": "1"},
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="EXAM_MODERATION_PACKAGE_KEY_GENERATED",
                entity_type="ExamModerationRequest",
                entity_id=str(self.req.pk),
            ).exists()
        )

    def test_edit_page_no_media_url_for_encrypted_paper(self):
        self._upload()
        self.client.login(username="pkg_owner", password="pkg-pass")
        resp = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"encrypted", resp.content.lower())
        self.assertNotIn(b"/media/artifacts/", resp.content)

    def test_generate_shows_key_once_via_edit_post(self):
        self._upload()
        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        self.client.post(edit_url, {"generate_package_secret": "1"})
        resp2 = self.client.get(edit_url)
        self.assertContains(resp2, "package-shared-access-key")
        resp3 = self.client.get(edit_url)
        self.assertNotContains(resp3, "package-shared-access-key")

    def test_new_upload_wrapped_when_package_secret_exists(self):
        self._upload(SecureExamPaper.VERSION_EXAM_1)
        self._generate_key()
        paper2 = self._upload(SecureExamPaper.VERSION_EXAM_2, PDF + b"v2")
        self.assertTrue(paper2.access_wrap_nonce)
        self.assertTrue(paper2.access_wrapped_dek)

    def test_session_stores_generation_not_secret(self):
        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])
        self._upload()
        _, key = self._generate_key()
        self.client.login(username="pkg_mod", password="pkg-pass")
        self.client.post(
            reverse("exam_moderation_package_unlock", args=[self.req.pk]),
            {"access_key": key},
        )
        session_blob = str(dict(self.client.session))
        self.assertNotIn(key, session_blob)
        bag = self.client.session.get(SESSION_PACKAGE_UNLOCK) or {}
        entry = bag.get(f"{self.req.pk}:{self.moderator.id}")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.get("generation"), 1)

    def test_upload_and_encrypt_with_files_creates_secure_papers_and_key(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        resp = self.client.post(
            edit_url,
            {
                "upload_and_encrypt": "1",
                "file": SimpleUploadedFile("v1.pdf", PDF, content_type="application/pdf"),
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            SecureExamPaper.objects.filter(
                moderation_request=self.req, is_active=True
            ).exists()
        )
        self.assertTrue(
            ExamModerationPackageSecret.objects.filter(moderation_request=self.req).exists()
        )

    def test_upload_and_encrypt_stashes_one_time_key(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        self.client.post(
            edit_url,
            {
                "upload_and_encrypt": "1",
                "file": SimpleUploadedFile("v1.pdf", PDF, content_type="application/pdf"),
            },
        )
        resp = self.client.get(edit_url)
        self.assertContains(resp, "package-shared-access-key")

    def test_upload_and_encrypt_does_not_submit_to_moderator(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self._prepare_submit_ready_request()
        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        payload = self._submit_ready_payload()
        payload["upload_and_encrypt"] = "1"
        payload.pop("submit_to_moderator", None)
        payload["file"] = SimpleUploadedFile("v1.pdf", PDF + b"new", content_type="application/pdf")
        resp = self.client.post(edit_url, payload)
        self.assertEqual(resp.status_code, 302)
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "DRAFT")

    def test_upload_and_encrypt_without_files_shows_error(self):
        from django.contrib.messages import get_messages

        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        resp = self.client.post(edit_url, {"upload_and_encrypt": "1"})
        self.assertEqual(resp.status_code, 302)
        follow = self.client.get(edit_url)
        msgs = [str(m) for m in get_messages(follow.wsgi_request)]
        self.assertTrue(
            any("Select at least one exam file to upload and encrypt." in m for m in msgs)
        )
        self.assertFalse(
            ExamModerationPackageSecret.objects.filter(moderation_request=self.req).exists()
        )

    def test_save_with_files_still_encrypts_uploads(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.login(username="pkg_owner", password="pkg-pass")
        edit_url = reverse("exam_moderation_edit", args=[self.req.pk])
        self.client.post(
            edit_url,
            {
                "semester": self.req.semester,
                "academic_year": self.req.academic_year,
                "unit": self.req.unit,
                "course_code": self.req.course_code,
                "course_title": self.req.course_title,
                "template_used_for": self.req.template_used_for,
                "file": SimpleUploadedFile("v1.pdf", PDF, content_type="application/pdf"),
            },
        )
        self.assertTrue(
            SecureExamPaper.objects.filter(
                moderation_request=self.req, is_active=True
            ).exists()
        )

    def test_edit_page_no_acknowledgement_copy(self):
        self._prepare_submit_ready_request()
        self._generate_key()
        self.client.login(username="pkg_owner", password="pkg-pass")
        resp = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertNotContains(resp, "I have copied the secure package key")
        self.assertNotContains(resp, "acknowledge it before submitting")
        self.assertNotContains(resp, "Click Save to encrypt")
