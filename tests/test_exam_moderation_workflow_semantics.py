"""
Exam moderation workflow status semantics: moderator send-to-PC vs PC final approval.
"""

import base64

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.artifacts.models import Artifact
from apps.exam_moderation.models import ExamModerationRequest
from apps.exam_moderation.step5_pc import MODERATION_FORM_PC_CHECKLIST_KEYS
from apps.exam_moderation.views import _tos_signing_bundle
from apps.workflows.models import WorkflowInstance

User = get_user_model()

MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _pdf_bytes():
    return SimpleUploadedFile("exam.pdf", b"%PDF-1.4 test", content_type="application/pdf")


class ExamModerationWorkflowSemanticsTests(TestCase):
    """
    Status: SUBMITTED_TO_PROGRAM_COORDINATOR (or legacy MODERATION_COMPLETED) after moderator send;
    MODERATION_APPROVED after PC final sign-off.
    """

    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.owner = User.objects.create_user(
            username="sem_owner",
            email="sem_owner@example.com",
            password="pw-sem",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Owner",
            email=self.owner.email,
            branch=UtasBranch.MUSCAT,
        )
        self.pc = User.objects.create_user(
            username="sem_pc",
            email="sem_pc@example.com",
            password="pw-sem",
        )
        StaffProfile.objects.create(
            user=self.pc,
            name="PC",
            email=self.pc.email,
            branch=UtasBranch.MUSCAT,
        )
        self.moderator = User.objects.create_user(
            username="sem_mod",
            email="sem_mod@example.com",
            password="pw-sem",
        )
        StaffProfile.objects.create(
            user=self.moderator,
            name="Mod",
            email=self.moderator.email,
            branch=UtasBranch.MUSCAT,
        )

    def _moderator_sent_with_step5_ready(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        mod_sig = Artifact.objects.create(
            artifact_type="MODERATION_FORM_MODERATOR_SIGNATURE",
            workflow=None,
            uploaded_by=self.moderator,
            file=_pdf_bytes(),
            original_name="m.png",
        )
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="SEM1",
            course_title="Semantics",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="SUBMITTED_TO_PROGRAM_COORDINATOR",
            workflow=wf,
            moderator=self.moderator,
            moderation_form_moderator_signature=mod_sig,
            moderation_form_moderator_signed_at=timezone.now(),
            course_outcomes_complete=True,
            mapping_matrix_complete=True,
            tos_generated_ok=True,
            tos_snapshot={"rows": [], "cognitiveSummary": {"totalMarks": 0}},
        )
        bundle = _tos_signing_bundle(req)
        prep = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="p.png"),
            original_name="p.png",
        )
        mod_tos = Artifact.objects.create(
            artifact_type="TOS_MODERATED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.moderator,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="mtos.png"),
            original_name="mtos.png",
            metadata={"tos_signing_bundle": bundle},
        )
        req.tos_prepared_by_signature = prep
        req.tos_moderated_by_signature = mod_tos
        req.save()
        return req

    def _pc_step5_post_payload(self):
        post = {
            "moderation_form_pc_remarks": "Approved after review.",
            "signature_data": "data:image/png;base64," + MIN_PNG_B64,
        }
        post.update({f"mf5_pc_ck_{k}": "YES" for k in MODERATION_FORM_PC_CHECKLIST_KEYS})
        return post

    def test_review_page_shows_moderator_sent_helper(self):
        req = self._moderator_sent_with_step5_ready()
        self.client.login(username="sem_pc", password="pw-sem")
        r = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("moderator has sent", body.lower())
        self.assertIn("Submitted to Program Coordinator", body)

    def test_review_page_shows_approved_helper_after_pc_signs(self):
        req = self._moderator_sent_with_step5_ready()
        self.client.login(username="sem_pc", password="pw-sem")
        # PC ToS sign-off required before Step 5 final approval.
        self.client.post(
            reverse("exam_moderation_pc_sign_tos", args=[req.pk]),
            {"signature_data": "data:image/png;base64," + MIN_PNG_B64},
        )
        self.client.post(
            reverse("exam_moderation_pc_step5_sign", args=[req.pk]),
            self._pc_step5_post_payload(),
        )
        req.refresh_from_db()
        self.assertEqual(req.status, "MODERATION_APPROVED")
        r = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn("approved", r.content.decode().lower())

    def test_list_shows_status_display_after_moderator_sent(self):
        req = self._moderator_sent_with_step5_ready()
        self.client.login(username="sem_pc", password="pw-sem")
        r = self.client.get(reverse("exam_moderation_list"))
        self.assertEqual(r.status_code, 200)
        self.assertIn(req.get_status_display(), r.content.decode())

    def test_legacy_moderation_completed_status_shows_moderator_sent_banner(self):
        req = self._moderator_sent_with_step5_ready()
        req.status = "MODERATION_COMPLETED"
        req.save(update_fields=["status"])
        self.client.login(username="sem_pc", password="pw-sem")
        r = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn("moderator has sent", r.content.decode().lower())
