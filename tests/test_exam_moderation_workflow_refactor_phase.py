"""
Targeted tests for Exam Moderation workflow refactor: MODERATION_COMPLETED vs MODERATION_APPROVED gates.
"""

import base64

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.artifacts.models import Artifact
from apps.exam_moderation.models import ExamModerationRequest
from apps.exam_moderation.views import _tos_signing_bundle
from apps.workflows.models import WorkflowInstance

User = get_user_model()

MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _pc_step5_post_all_ck(sign=False):
    d = {
        "moderation_form_pc_remarks": "PC remarks.",
    }
    if sign:
        d["signature_data"] = "data:image/png;base64," + MIN_PNG_B64
    return d


class ExamModerationWorkflowRefactorPhaseTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.owner = User.objects.create_user("wrp_o", "wrp_o@example.com", "pw-wrp")
        self.pc = User.objects.create_user("wrp_pc", "wrp_pc@example.com", "pw-wrp")
        self.mod = User.objects.create_user("wrp_m", "wrp_m@example.com", "pw-wrp")
        for u, name in (
            (self.owner, "Owner"),
            (self.pc, "PC"),
            (self.mod, "Mod"),
        ):
            StaffProfile.objects.create(user=u, name=name, email=u.email, branch=UtasBranch.MUSCAT)

    def _base_req_submitted_to_pc_ready_for_pc_step5(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        mod_sig = Artifact.objects.create(
            artifact_type="MODERATION_FORM_MODERATOR_SIGNATURE",
            workflow=None,
            uploaded_by=self.mod,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="m.png"),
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
            course_code="WRP1",
            course_title="Workflow",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="SUBMITTED_TO_PROGRAM_COORDINATOR",
            workflow=wf,
            moderator=self.mod,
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
            uploaded_by=self.mod,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="mt.png"),
            original_name="mt.png",
            metadata={"tos_signing_bundle": bundle},
        )
        req.tos_prepared_by_signature = prep
        req.tos_moderated_by_signature = mod_tos
        req.save()
        return req

    def test_pc_cannot_final_approve_step5_before_moderation_completed(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        mod_sig = Artifact.objects.create(
            artifact_type="MODERATION_FORM_MODERATOR_SIGNATURE",
            workflow=None,
            uploaded_by=self.mod,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="m.png"),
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
            course_code="WRP2",
            course_title="Early",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATOR_ASSIGNED",
            workflow=wf,
            moderator=self.mod,
            moderation_form_moderator_signature=mod_sig,
            moderation_form_moderator_signed_at=timezone.now(),
            course_outcomes_complete=True,
            mapping_matrix_complete=True,
            tos_generated_ok=True,
        )
        self.client.login(username="wrp_pc", password="pw-wrp")
        r = self.client.post(
            reverse("exam_moderation_pc_step5_sign", args=[req.pk]),
            _pc_step5_post_all_ck(sign=True),
        )
        self.assertEqual(r.status_code, 403)

    def test_pc_step5_sign_moves_to_moderation_approved(self):
        req = self._base_req_submitted_to_pc_ready_for_pc_step5()
        self.client.login(username="wrp_pc", password="pw-wrp")
        post = _pc_step5_post_all_ck(sign=True)
        from apps.exam_moderation.step5_pc import MODERATION_FORM_PC_CHECKLIST_KEYS
        post.update({f"mf5_pc_ck_{k}": "YES" for k in MODERATION_FORM_PC_CHECKLIST_KEYS})
        r = self.client.post(
            reverse("exam_moderation_pc_sign_package", args=[req.pk]),
            post,
        )
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "MODERATION_APPROVED")
        self.assertIsNotNone(req.approved_at)
