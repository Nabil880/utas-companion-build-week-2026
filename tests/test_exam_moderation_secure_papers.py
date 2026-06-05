"""EM-SEC-1: secure exam paper encryption, grants, unlock, and audit."""

import json

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.catalog.models import Course
from apps.exam_moderation.models import (
    ExamModerationRequest,
    SecureExamPaper,
    SecureExamPaperAccessGrant,
)
from apps.exam_moderation.paper_access import (
    get_active_secure_paper,
    revoke_access_grants_for_request,
    store_encrypted_exam_paper_upload,
)
from apps.exam_moderation.secure_papers import (
    SecurePaperAccessError,
    decrypt_exam_file_with_access_key,
    encrypt_exam_file,
    fingerprint_access_key,
    generate_access_secret,
    verify_access_key,
)
from apps.workflows.models import AuditLog

User = get_user_model()
PDF = b"%PDF-1.4 exam content for secure paper tests"


@override_settings(SECRET_KEY="test-secret-key-for-exam-paper-storage-wrap")
class SecureExamPaperCryptoTests(TestCase):
    def test_encrypted_bytes_differ_from_plaintext(self):
        payload = encrypt_exam_file(PDF, aad_context="exam-moderation:1:v1")
        self.assertNotEqual(payload.ciphertext, PDF)

    def test_correct_key_decrypts_wrong_key_fails(self):
        payload = encrypt_exam_file(PDF, aad_context="ctx")
        key_ok = generate_access_secret()
        key_bad = generate_access_secret()
        salt = b"s" * 16
        from apps.exam_moderation.secure_papers import wrap_dek

        wrap_nonce, wrapped = wrap_dek(payload.dek, key_ok, salt, paper_id=99)

        class _Grant:
            status = "ACTIVE"

        class _Paper:
            pk = 99
            is_active = True
            file_nonce = payload.nonce
            aad_context = "ctx"

        grant = _Grant()
        grant.salt = salt
        grant.key_fingerprint = fingerprint_access_key(key_ok, salt)
        grant.wrap_nonce = wrap_nonce
        grant.wrapped_dek = wrapped
        paper = _Paper()
        out = decrypt_exam_file_with_access_key(grant, paper, key_ok, payload.ciphertext)
        self.assertEqual(out, PDF)
        with self.assertRaises(SecurePaperAccessError):
            decrypt_exam_file_with_access_key(grant, paper, key_bad, payload.ciphertext)

    def test_nonce_differs_across_encryptions(self):
        a = encrypt_exam_file(PDF, aad_context="ctx")
        b = encrypt_exam_file(PDF, aad_context="ctx")
        self.assertNotEqual(a.nonce, b.nonce)
        self.assertNotEqual(a.ciphertext, b.ciphertext)

    def test_fingerprint_without_plaintext_key_storage(self):
        key = generate_access_secret()
        salt = b"\x01" * 16
        fp = fingerprint_access_key(key, salt)
        self.assertEqual(len(fp), 64)
        self.assertTrue(verify_access_key(key, salt, fp))
        self.assertFalse(verify_access_key("wrong-key", salt, fp))


@override_settings(SECRET_KEY="test-secret-key-for-exam-paper-storage-wrap")
class SecureExamPaperIntegrationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="sec_em_owner",
            email="sec_em_owner@example.com",
            password="sec-pass",
        )
        self.moderator = User.objects.create_user(
            username="sec_em_mod",
            email="sec_em_mod@example.com",
            password="sec-pass",
        )
        self.pc = User.objects.create_user(
            username="sec_em_pc",
            email="sec_em_pc@example.com",
            password="sec-pass",
        )
        self.other = User.objects.create_user(
            username="sec_em_other",
            email="sec_em_other@example.com",
            password="sec-pass",
        )
        self.course = Course.objects.create(
            code="SECEM101",
            title="Secure Exam Course",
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

    def test_key_answers_upload_creates_encrypted_paper_and_grant(self):
        paper, key = store_encrypted_exam_paper_upload(
            self.req,
            version=SecureExamPaper.VERSION_KEY_ANSWERS,
            plain_bytes=PDF,
            original_filename="marking.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.assertEqual(paper.version, SecureExamPaper.VERSION_KEY_ANSWERS)
        self.assertTrue(key)
        from apps.exam_moderation.paper_access import has_key_answers

        self.assertTrue(has_key_answers(self.req))

    def test_upload_creates_encrypted_paper_and_grant(self):
        paper, key = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.assertTrue(paper.encrypted_file.name)
        grant = SecureExamPaperAccessGrant.objects.get(
            secure_paper=paper, role=SecureExamPaperAccessGrant.ROLE_MODERATOR
        )
        self.assertEqual(grant.status, "ACTIVE")
        self.assertTrue(grant.key_fingerprint)
        self.assertNotIn(key, grant.key_fingerprint)
        self.assertTrue(get_active_secure_paper(self.req, 1))

    def test_new_grant_after_revoke(self):
        paper, key1 = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        grant1 = SecureExamPaperAccessGrant.objects.filter(secure_paper=paper).first()
        revoke_access_grants_for_request(
            self.req,
            revoked_by=self.moderator,
            reason="test",
        )
        grant1.refresh_from_db()
        self.assertEqual(grant1.status, "REVOKED")
        paper2, key2 = store_encrypted_exam_paper_upload(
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
        self.assertNotEqual(paper.pk, paper2.pk)
        with self.assertRaises(SecurePaperAccessError):
            decrypt_exam_file_with_access_key(
                grant1,
                paper,
                key1,
                paper.encrypted_file.read(),
            )

    def test_moderator_unlock_view_flow(self):
        _paper, key = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])

        self.client.login(username="sec_em_mod", password="sec-pass")
        unlock_url = reverse(
            "exam_moderation_exam_paper_unlock",
            args=[self.req.pk, "exam_paper_v1"],
        )
        bad = self.client.post(unlock_url, {"access_key": "not-the-key"})
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, "Access denied")
        ok = self.client.post(unlock_url, {"access_key": key})
        self.assertEqual(ok.status_code, 302)
        view_url = reverse(
            "exam_moderation_submission_file_view",
            args=[self.req.pk, "exam_paper_v1"],
        )
        view_resp = self.client.get(view_url)
        self.assertEqual(view_resp.status_code, 200)
        self.assertIn(b"%PDF", view_resp.content)

    def test_unassigned_user_forbidden_even_with_key(self):
        paper, key = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.req.status = "MODERATOR_ASSIGNED"
        self.req.save(update_fields=["status"])
        grant = SecureExamPaperAccessGrant.objects.get(secure_paper=paper)
        self.client.login(username="sec_em_other", password="sec-pass")
        unlock_url = reverse(
            "exam_moderation_exam_paper_unlock",
            args=[self.req.pk, "exam_paper_v1"],
        )
        resp = self.client.post(unlock_url, {"access_key": key})
        self.assertEqual(resp.status_code, 403)

    def test_audit_events_never_contain_key_or_content(self):
        store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        AuditLog.objects.create(
            actor=self.owner,
            action="EXAM_PAPER_ENCRYPTED_UPLOADED",
            entity_type="SecureExamPaper",
            entity_id="1",
            after={"filename": "exam.pdf", "moderation_request_id": self.req.pk},
        )
        for log in AuditLog.objects.filter(action__startswith="EXAM_PAPER_"):
            blob = json.dumps(
                {
                    "before": log.before,
                    "after": log.after,
                    "action": log.action,
                }
            )
            self.assertNotIn("%PDF", blob)
            self.assertNotIn("access_key", blob.lower())

    def test_upload_stashes_one_time_key_in_session(self):
        from apps.exam_moderation.view_helpers_secure import (
            SESSION_ONE_TIME_KEYS,
            stash_one_time_access_key,
        )

        session = self.client.session
        paper, key = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        stash_one_time_access_key(
            session,
            paper_id=paper.pk,
            version=1,
            filename="exam.pdf",
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            access_key=key,
        )
        keys = session.get(SESSION_ONE_TIME_KEYS) or []
        self.assertEqual(len(keys), 1)
        self.assertIn("access_key", keys[0])
        self.assertNotIn(
            keys[0]["access_key"],
            SecureExamPaperAccessGrant.objects.values_list("key_fingerprint", flat=True),
        )

    def test_pc_review_issues_separate_keys_from_moderator(self):
        from apps.exam_moderation.models import SecureExamPaperKeyHandoff
        from apps.exam_moderation.secure_papers import unseal_access_key_from_handoff

        store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        mod_grant = SecureExamPaperAccessGrant.objects.get(
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR
        )
        self.req.status = "SUBMITTED_TO_PROGRAM_COORDINATOR"
        self.req.save(update_fields=["status"])

        self.client.login(username="sec_em_pc", password="sec-pass")
        review_url = reverse("exam_moderation_review", args=[self.req.pk])
        self.assertEqual(self.client.get(review_url).status_code, 200)
        pc_handoff = SecureExamPaperKeyHandoff.objects.get(
            role=SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR,
            status=SecureExamPaperKeyHandoff.STATUS_PENDING,
        )
        pc_grant = SecureExamPaperAccessGrant.objects.get(
            role=SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR, status="ACTIVE"
        )
        pc_key = unseal_access_key_from_handoff(
            bytes(pc_handoff.sealed_nonce),
            bytes(pc_handoff.sealed_key_blob),
            pc_handoff.pk,
        )
        pickup_url = reverse(
            "exam_moderation_key_handoff_pickup",
            args=[self.req.pk, "exam_paper_v1", pc_handoff.pk],
        )
        pickup_resp = self.client.post(pickup_url)
        self.assertEqual(pickup_resp.status_code, 200)
        self.assertContains(pickup_resp, "Go to unlock page")
        unlock_url = reverse(
            "exam_moderation_exam_paper_unlock",
            args=[self.req.pk, "exam_paper_v1"],
        )
        bad_mod = self.client.post(unlock_url, {"access_key": "wrong"})
        self.assertEqual(bad_mod.status_code, 200)
        self.assertContains(bad_mod, "Access denied")
        ok = self.client.post(unlock_url, {"access_key": pc_key})
        self.assertEqual(ok.status_code, 302)
        self.assertNotEqual(mod_grant.key_fingerprint, pc_grant.key_fingerprint)

    def test_superuser_assigned_as_pc_may_unlock(self):
        su = User.objects.create_superuser(
            username="sec_em_su_pc",
            email="su_pc@example.com",
            password="sec-pass",
        )
        self.req.program_coordinator = su
        self.req.save(update_fields=["program_coordinator"])
        _paper, pc_key = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR,
            reviewer=su,
        )
        self.req.status = "SUBMITTED_TO_PROGRAM_COORDINATOR"
        self.req.save(update_fields=["status"])
        self.client.login(username="sec_em_su_pc", password="sec-pass")
        unlock_url = reverse(
            "exam_moderation_exam_paper_unlock",
            args=[self.req.pk, "exam_paper_v1"],
        )
        self.assertEqual(self.client.get(unlock_url).status_code, 200)
        ok = self.client.post(unlock_url, {"access_key": pc_key})
        self.assertEqual(ok.status_code, 302)

    def test_list_detail_still_load(self):
        self.client.login(username="sec_em_owner", password="sec-pass")
        self.assertEqual(self.client.get(reverse("exam_moderation_list")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("exam_moderation_edit", args=[self.req.pk])).status_code,
            200,
        )


@override_settings(SECRET_KEY="test-secret-key-for-exam-paper-storage-wrap")
class SecureExamPaperStabilizationTests(TestCase):
    """EM-SEC-1.1 regression coverage."""

    def setUp(self):
        self.owner = User.objects.create_user(
            username="stab_owner", email="stab_owner@example.com", password="stab-pass"
        )
        self.moderator = User.objects.create_user(
            username="stab_mod", email="stab_mod@example.com", password="stab-pass"
        )
        self.pc = User.objects.create_user(
            username="stab_pc", email="stab_pc@example.com", password="stab-pass"
        )
        self.other = User.objects.create_user(
            username="stab_other", email="stab_other@example.com", password="stab-pass"
        )
        self.superuser = User.objects.create_superuser(
            username="stab_su", email="stab_su@example.com", password="stab-pass"
        )
        self.course = Course.objects.create(
            code="STAB101", title="Stabilization", unit="EECE", active=True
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

    def test_v1_key_does_not_unlock_v2(self):
        _, key_v1 = store_encrypted_exam_paper_upload(
            self.req,
            version=SecureExamPaper.VERSION_EXAM_1,
            plain_bytes=PDF,
            original_filename="v1.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        store_encrypted_exam_paper_upload(
            self.req,
            version=SecureExamPaper.VERSION_EXAM_2,
            plain_bytes=PDF + b"v2",
            original_filename="v2.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        paper_v2 = get_active_secure_paper(self.req, SecureExamPaper.VERSION_EXAM_2)
        grant_v2 = SecureExamPaperAccessGrant.objects.filter(
            secure_paper=paper_v2, role=SecureExamPaperAccessGrant.ROLE_MODERATOR, status="ACTIVE"
        ).first()
        self.client.login(username="stab_mod", password="stab-pass")
        unlock_v2 = reverse("exam_moderation_exam_paper_unlock", args=[self.req.pk, "exam_paper_v2"])
        bad = self.client.post(unlock_v2, {"access_key": key_v1})
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, "Access denied")
        with self.assertRaises(SecurePaperAccessError):
            decrypt_exam_file_with_access_key(
                grant_v2,
                paper_v2,
                key_v1,
                paper_v2.encrypted_file.read(),
            )

    def test_replace_v1_does_not_affect_v2(self):
        store_encrypted_exam_paper_upload(
            self.req,
            version=SecureExamPaper.VERSION_EXAM_2,
            plain_bytes=PDF + b"v2-only",
            original_filename="v2.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        paper_v2_id = get_active_secure_paper(self.req, SecureExamPaper.VERSION_EXAM_2).pk
        _, key_v1a = store_encrypted_exam_paper_upload(
            self.req,
            version=SecureExamPaper.VERSION_EXAM_1,
            plain_bytes=PDF,
            original_filename="v1a.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        _, key_v1b = store_encrypted_exam_paper_upload(
            self.req,
            version=SecureExamPaper.VERSION_EXAM_1,
            plain_bytes=PDF + b"v1b",
            original_filename="v1b.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.assertNotEqual(key_v1a, key_v1b)
        self.assertEqual(
            get_active_secure_paper(self.req, SecureExamPaper.VERSION_EXAM_2).pk, paper_v2_id
        )

    def test_owner_cannot_unlock_encrypted_paper(self):
        _, key = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.client.login(username="stab_owner", password="stab-pass")
        unlock_url = reverse("exam_moderation_exam_paper_unlock", args=[self.req.pk, "exam_paper_v1"])
        self.assertEqual(self.client.get(unlock_url).status_code, 403)
        self.assertEqual(self.client.post(unlock_url, {"access_key": key}).status_code, 403)

    def test_superuser_not_assigned_cannot_unlock(self):
        _, key = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.client.login(username="stab_su", password="stab-pass")
        unlock_url = reverse("exam_moderation_exam_paper_unlock", args=[self.req.pk, "exam_paper_v1"])
        self.assertEqual(self.client.get(unlock_url).status_code, 403)

    def test_unlock_stores_paper_id_not_key_in_session(self):
        _, key = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.client.login(username="stab_mod", password="stab-pass")
        unlock_url = reverse("exam_moderation_exam_paper_unlock", args=[self.req.pk, "exam_paper_v1"])
        self.client.post(unlock_url, {"access_key": key})
        session_blob = str(dict(self.client.session))
        self.assertNotIn(key, session_blob)
        from apps.exam_moderation.view_helpers_secure import SESSION_UNLOCKED_PAPER_IDS

        paper = get_active_secure_paper(self.req, 1)
        self.assertIn(paper.pk, self.client.session.get(SESSION_UNLOCKED_PAPER_IDS) or [])

    def test_moderator_return_revokes_grants(self):
        _, key = store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.client.login(username="stab_mod", password="stab-pass")
        return_url = reverse("exam_moderation_moderator_return_to_lecturer", args=[self.req.pk])
        from apps.exam_moderation.step5_moderator import MODERATION_FORM_CHECKLIST_KEYS

        checklist = {f"mf5_ck_{k}": "YES" for k in MODERATION_FORM_CHECKLIST_KEYS}
        self.client.post(
            return_url,
            {"remarks": "Please revise.", **checklist},
        )
        grant = SecureExamPaperAccessGrant.objects.filter(
            role=SecureExamPaperAccessGrant.ROLE_MODERATOR
        ).first()
        self.assertEqual(grant.status, "REVOKED")
        unlock_url = reverse("exam_moderation_exam_paper_unlock", args=[self.req.pk, "exam_paper_v1"])
        bad = self.client.post(unlock_url, {"access_key": key})
        self.assertIn(bad.status_code, {200, 403})
        if bad.status_code == 200:
            self.assertContains(bad, "Access denied")
        self.assertTrue(
            AuditLog.objects.filter(action="EXAM_PAPER_ACCESS_REVOKED_ON_RETURN").exists()
        )

    def test_denied_unlock_audit_has_no_key(self):
        store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.client.login(username="stab_mod", password="stab-pass")
        unlock_url = reverse("exam_moderation_exam_paper_unlock", args=[self.req.pk, "exam_paper_v1"])
        self.client.post(unlock_url, {"access_key": "not-valid"})
        log = AuditLog.objects.filter(action="EXAM_PAPER_ACCESS_DENIED").latest("id")
        blob = json.dumps({"after": log.after, "before": log.before})
        self.assertNotIn("not-valid", blob)
        self.assertNotIn("access_key", blob.lower())

    def test_legacy_artifact_view_without_unlock(self):
        from apps.artifacts.models import Artifact

        art = Artifact.objects.create(
            artifact_type="EXAM_PAPER",
            workflow=None,
            uploaded_by=self.owner,
            file=SimpleUploadedFile("legacy.pdf", PDF, content_type="application/pdf"),
            original_name="legacy.pdf",
        )
        self.req.exam_paper_artifact = art
        self.req.save(update_fields=["exam_paper_artifact"])
        self.client.login(username="stab_mod", password="stab-pass")
        view_url = reverse("exam_moderation_submission_file_view", args=[self.req.pk, "exam_paper_v1"])
        resp = self.client.get(view_url)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"%PDF", resp.content)

    def test_edit_page_no_media_url_for_encrypted_paper(self):
        self.req.status = "DRAFT"
        self.req.save(update_fields=["status"])
        store_encrypted_exam_paper_upload(
            self.req,
            version=1,
            plain_bytes=PDF,
            original_filename="exam.pdf",
            content_type="application/pdf",
            uploaded_by=self.owner,
            reviewer_role=SecureExamPaperAccessGrant.ROLE_MODERATOR,
            reviewer=self.moderator,
        )
        self.client.login(username="stab_owner", password="stab-pass")
        resp = self.client.get(reverse("exam_moderation_edit", args=[self.req.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"encrypted", resp.content.lower())
        self.assertNotIn(b"/media/artifacts/", resp.content)
