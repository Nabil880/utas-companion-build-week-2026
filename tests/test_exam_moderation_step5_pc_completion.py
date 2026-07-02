"""
Step 5 Moderation Form — Program Coordinator completion, final moderation package state.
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
from apps.exam_moderation.step5_pc import MODERATION_FORM_PC_CHECKLIST_KEYS
from apps.exam_moderation.views import _tos_signing_bundle
from apps.workflows.models import WorkflowInstance

User = get_user_model()

MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _minimal_pc_step5_post(sign=False):
    d = {
        "moderation_form_pc_remarks": "PC step 5 remarks.",
    }
    if sign:
        d["signature_data"] = "data:image/png;base64," + MIN_PNG_B64
    return d


def _all_yes_pc_checklist():
    return {f"mf5_pc_ck_{k}": "YES" for k in MODERATION_FORM_PC_CHECKLIST_KEYS}


class ExamModerationStep5PcCompletionTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.owner = User.objects.create_user(
            username="s5p_owner",
            email="s5p_owner@example.com",
            password="pw-s5p",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Owner",
            email=self.owner.email,
            branch=UtasBranch.MUSCAT,
        )
        self.pc = User.objects.create_user(
            username="s5p_pc",
            email="s5p_pc@example.com",
            password="pw-s5p",
        )
        StaffProfile.objects.create(
            user=self.pc,
            name="PC",
            email=self.pc.email,
            branch=UtasBranch.MUSCAT,
        )
        self.moderator = User.objects.create_user(
            username="s5p_mod",
            email="s5p_mod@example.com",
            password="pw-s5p",
        )
        StaffProfile.objects.create(
            user=self.moderator,
            name="Mod",
            email=self.moderator.email,
            branch=UtasBranch.MUSCAT,
        )
        self.other_pc = User.objects.create_user(
            username="s5p_pc2",
            email="s5p_pc2@example.com",
            password="pw-s5p",
        )
        StaffProfile.objects.create(
            user=self.other_pc,
            name="PC2",
            email=self.other_pc.email,
            branch=UtasBranch.MUSCAT,
        )

    def _attach_tos_sign_chain_with_pc(self, req: ExamModerationRequest) -> None:
        """Prepared + moderated + PC ToS artifacts with matching signing bundles (Step 4 gate for Step 5)."""
        req.tos_snapshot = {"rows": [], "cognitiveSummary": {"totalMarks": 0}}
        req.tos_generated_ok = True
        req.save(update_fields=["tos_snapshot", "tos_generated_ok"])
        req.refresh_from_db()
        bundle = _tos_signing_bundle(req)
        prep = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="p.png"),
            original_name="p.png",
        )
        mod = Artifact.objects.create(
            artifact_type="TOS_MODERATED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.moderator,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="m.png"),
            original_name="m.png",
            metadata={"tos_signing_bundle": bundle},
        )
        pc_tos = Artifact.objects.create(
            artifact_type="TOS_APPROVED_BY_PC_SIGNATURE",
            workflow=None,
            uploaded_by=self.pc,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="pc_tos.png"),
            original_name="pc_tos.png",
            metadata={"tos_signing_bundle": bundle},
        )
        req.tos_prepared_by_signature = prep
        req.tos_moderated_by_signature = mod
        req.tos_approved_by_pc_signature = pc_tos
        req.tos_pc_signed_at = timezone.now()
        req.save()

    def _approved_with_moderator_step5(self):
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
            file=ContentFile(b"\x89PNG fake", name="mod_sig.png"),
            original_name="mod_sig.png",
        )
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="S5PC",
            course_title="PC Step5",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_COMPLETED",
            workflow=wf,
            moderator=self.moderator,
            moderation_form_moderator_signature=mod_sig,
            moderation_form_moderator_signed_at=timezone.now(),
            course_outcomes_complete=True,
            mapping_matrix_complete=True,
            tos_generated_ok=True,
        )
        self._attach_tos_sign_chain_with_pc(req)
        return req

    def _submitted_to_pc_ready_for_package(self):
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
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="mod_sig.png"),
            original_name="mod_sig.png",
        )
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="S5PKG",
            course_title="PC package",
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
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="mt.png"),
            original_name="mt.png",
            metadata={"tos_signing_bundle": bundle},
        )
        req.tos_prepared_by_signature = prep
        req.tos_moderated_by_signature = mod_tos
        req.save(update_fields=["tos_prepared_by_signature", "tos_moderated_by_signature"])
        return req

    def _submitted_to_pc_with_shared_moderator_signature(self):
        """Matches moderator package sign: one artifact for ToS moderated + Step 5."""
        req = self._submitted_to_pc_ready_for_package()
        shared = req.tos_moderated_by_signature
        req.moderation_form_moderator_signature = shared
        req.save(update_fields=["moderation_form_moderator_signature"])
        return req

    def test_pc_return_succeeds_when_moderator_signatures_share_one_artifact(self):
        req = self._submitted_to_pc_with_shared_moderator_signature()
        shared_id = req.moderation_form_moderator_signature_id
        self.client.login(username="s5p_pc", password="pw-s5p")
        r = self.client.post(
            reverse("exam_moderation_pc_return_for_correction", args=[req.pk]),
            {"pc_return_remarks": "Please revise section 2."},
        )
        self.assertEqual(r.status_code, 302, msg=getattr(r, "content", b""))
        req.refresh_from_db()
        self.assertEqual(req.status, "RETURNED_FOR_REVISION")
        self.assertIsNone(req.moderation_form_moderator_signature_id)
        self.assertIsNone(req.tos_moderated_by_signature_id)
        self.assertFalse(Artifact.objects.filter(pk=shared_id).exists())

    def test_pc_can_save_and_sign_step5_and_package_complete(self):
        req = self._submitted_to_pc_ready_for_package()
        self.client.login(username="s5p_pc", password="pw-s5p")
        post = _minimal_pc_step5_post(sign=True)
        post.update(_all_yes_pc_checklist())
        r2 = self.client.post(reverse("exam_moderation_pc_sign_package", args=[req.pk]), post)
        self.assertEqual(r2.status_code, 302)
        req.refresh_from_db()
        self.assertIsNotNone(req.moderation_form_pc_signature_id)
        self.assertIsNotNone(req.moderation_form_pc_signed_at)
        self.assertEqual(req.status, "MODERATION_APPROVED")

        r3 = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(r3.status_code, 200)
        c = r3.content.decode()
        self.assertIn('alt="Program Coordinator Step 5 signature"', c)
        self.assertIn("Moderation is approved", c)

    def test_owner_cannot_post_pc_step5(self):
        req = self._approved_with_moderator_step5()
        self.client.login(username="s5p_owner", password="pw-s5p")
        r = self.client.post(
            reverse("exam_moderation_pc_step5_save", args=[req.pk]),
            _minimal_pc_step5_post(sign=False),
        )
        self.assertEqual(r.status_code, 403)

    def test_moderator_cannot_post_pc_step5(self):
        req = self._approved_with_moderator_step5()
        self.client.login(username="s5p_mod", password="pw-s5p")
        r = self.client.post(
            reverse("exam_moderation_pc_step5_sign", args=[req.pk]),
            _minimal_pc_step5_post(sign=True),
        )
        self.assertEqual(r.status_code, 403)

    def test_wrong_pc_cannot_post_pc_step5(self):
        req = self._approved_with_moderator_step5()
        self.client.login(username="s5p_pc2", password="pw-s5p")
        r = self.client.post(
            reverse("exam_moderation_pc_step5_save", args=[req.pk]),
            _minimal_pc_step5_post(sign=False),
        )
        self.assertEqual(r.status_code, 403)

    def test_pc_cannot_sign_without_moderator_step5(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="S5NX",
            course_title="No mod sig",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATOR_ASSIGNED",
            workflow=wf,
            moderator=self.moderator,
        )
        self.client.login(username="s5p_pc", password="pw-s5p")
        r = self.client.post(
            reverse("exam_moderation_pc_step5_sign", args=[req.pk]),
            _minimal_pc_step5_post(sign=True),
        )
        self.assertEqual(r.status_code, 403)

    def test_pc_cannot_repeat_save_after_sign(self):
        req = self._submitted_to_pc_ready_for_package()
        self.client.login(username="s5p_pc", password="pw-s5p")
        post = _minimal_pc_step5_post(sign=True)
        post.update(_all_yes_pc_checklist())
        self.client.post(reverse("exam_moderation_pc_sign_package", args=[req.pk]), post)
        req.refresh_from_db()
        r2 = self.client.post(
            reverse("exam_moderation_pc_step5_save", args=[req.pk]),
            _minimal_pc_step5_post(sign=False),
        )
        self.assertEqual(r2.status_code, 403)
        req.refresh_from_db()
        self.assertEqual(req.status, "MODERATION_APPROVED")

    def test_moderator_view_hides_pc_step5_section(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="S5RO",
            course_title="RO Step5",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATOR_ASSIGNED",
            workflow=wf,
            moderator=self.moderator,
        )
        self.client.login(username="s5p_mod", password="pw-s5p")
        r = self.client.get(reverse("exam_moderation_moderator_view", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertNotIn("Program Coordinator — Moderation Form", body)
        self.assertIn("Step 5 · Moderation Form", body)
        self.assertNotIn("/review/step5/save/", body)

    def test_moderator_step5_posts_unchanged_for_regression(self):
        """Moderator Step 5 save/sign still enforced for moderator only."""
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="S5RG",
            course_title="Reg Step5",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATOR_ASSIGNED",
            workflow=wf,
            moderator=self.moderator,
        )
        self.client.login(username="s5p_mod", password="pw-s5p")
        r = self.client.post(
            reverse("exam_moderation_moderator_step5_save", args=[req.pk]),
            {
                "moderation_form_moderator_remarks": "ok",
            },
        )
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.moderation_form_moderator_remarks, "ok")

    def test_pc_return_requires_remarks(self):
        req = self._submitted_to_pc_ready_for_package()
        self.client.login(username="s5p_pc", password="pw-s5p")
        r = self.client.post(
            reverse("exam_moderation_pc_return_for_correction", args=[req.pk]),
            {"pc_return_remarks": "  "},
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Please enter return remarks before returning the moderation request.")

    def test_pc_package_sign_requires_all_yes(self):
        req = self._submitted_to_pc_ready_for_package()
        self.client.login(username="s5p_pc", password="pw-s5p")
        post = _minimal_pc_step5_post(sign=True)
        post.update(_all_yes_pc_checklist())
        first_key = MODERATION_FORM_PC_CHECKLIST_KEYS[0]
        post[f"mf5_pc_ck_{first_key}"] = "NO"
        r = self.client.post(reverse("exam_moderation_pc_sign_package", args=[req.pk]), post, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "must be marked Yes")

    def test_pc_package_sign_sets_moderation_approved_and_approved_at(self):
        req = self._submitted_to_pc_ready_for_package()
        self.client.login(username="s5p_pc", password="pw-s5p")
        post = _minimal_pc_step5_post(sign=True)
        post.update(_all_yes_pc_checklist())
        r = self.client.post(reverse("exam_moderation_pc_sign_package", args=[req.pk]), post)
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "MODERATION_APPROVED")
        self.assertIsNotNone(req.approved_at)
