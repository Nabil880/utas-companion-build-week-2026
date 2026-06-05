"""
Program Coordinator Step 4 ToS (Approved by) sign-off: permissions, storage, bundle integrity, Step 5 gate.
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
from apps.exam_moderation.views import (
    _pc_tos_signoff_ok,
    _tos_signing_bundle,
)
from apps.workflows.models import WorkflowInstance

User = get_user_model()

MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class ExamModerationPcTosSignoffTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.owner = User.objects.create_user(
            username="pctos_owner",
            email="pctos_owner@example.com",
            password="pw-pctos",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Owner",
            email=self.owner.email,
            branch=UtasBranch.MUSCAT,
        )
        self.pc = User.objects.create_user(
            username="pctos_pc",
            email="pctos_pc@example.com",
            password="pw-pctos",
        )
        StaffProfile.objects.create(
            user=self.pc,
            name="PC",
            email=self.pc.email,
            branch=UtasBranch.MUSCAT,
        )
        self.other_pc = User.objects.create_user(
            username="pctos_pc2",
            email="pctos_pc2@example.com",
            password="pw-pctos",
        )
        StaffProfile.objects.create(
            user=self.other_pc,
            name="PC2",
            email=self.other_pc.email,
            branch=UtasBranch.MUSCAT,
        )
        self.moderator = User.objects.create_user(
            username="pctos_mod",
            email="pctos_mod@example.com",
            password="pw-pctos",
        )
        StaffProfile.objects.create(
            user=self.moderator,
            name="Mod",
            email=self.moderator.email,
            branch=UtasBranch.MUSCAT,
        )

    def _minimal_png_post(self):
        return {"signature_data": "data:image/png;base64," + MIN_PNG_B64}

    def _request_mod_accepted_with_mod_step5_no_pc_tos(self) -> ExamModerationRequest:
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
            course_code="PCTOS",
            course_title="PC ToS",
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
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="m.png"),
            original_name="m.png",
            metadata={"tos_signing_bundle": bundle},
        )
        req.tos_prepared_by_signature = prep
        req.tos_moderated_by_signature = mod_tos
        req.save()
        return req

    def test_pc_can_sign_tos_in_allowed_state(self):
        req = self._request_mod_accepted_with_mod_step5_no_pc_tos()
        self.client.login(username="pctos_pc", password="pw-pctos")
        r = self.client.post(
            reverse("exam_moderation_pc_sign_tos", args=[req.pk]),
            self._minimal_png_post(),
        )
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertIsNotNone(req.tos_approved_by_pc_signature_id)
        self.assertIsNotNone(req.tos_pc_signed_at)
        self.assertEqual(req.tos_approved_by_pc_signature.metadata.get("tos_signing_bundle"), _tos_signing_bundle(req))

    def test_owner_cannot_post_pc_tos_signoff(self):
        req = self._request_mod_accepted_with_mod_step5_no_pc_tos()
        self.client.login(username="pctos_owner", password="pw-pctos")
        r = self.client.post(
            reverse("exam_moderation_pc_sign_tos", args=[req.pk]),
            self._minimal_png_post(),
        )
        self.assertEqual(r.status_code, 403)

    def test_moderator_cannot_post_pc_tos_signoff(self):
        req = self._request_mod_accepted_with_mod_step5_no_pc_tos()
        self.client.login(username="pctos_mod", password="pw-pctos")
        r = self.client.post(
            reverse("exam_moderation_pc_sign_tos", args=[req.pk]),
            self._minimal_png_post(),
        )
        self.assertEqual(r.status_code, 403)

    def test_wrong_pc_cannot_post_pc_tos_signoff(self):
        req = self._request_mod_accepted_with_mod_step5_no_pc_tos()
        self.client.login(username="pctos_pc2", password="pw-pctos")
        r = self.client.post(
            reverse("exam_moderation_pc_sign_tos", args=[req.pk]),
            self._minimal_png_post(),
        )
        self.assertEqual(r.status_code, 403)

    def test_review_renders_pc_tos_signature(self):
        req = self._request_mod_accepted_with_mod_step5_no_pc_tos()
        self.client.login(username="pctos_pc", password="pw-pctos")
        self.client.post(
            reverse("exam_moderation_pc_sign_tos", args=[req.pk]),
            self._minimal_png_post(),
        )
        req.refresh_from_db()
        r = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('alt="Approved by Program Coordinator signature"', body)

    def test_stale_pc_tos_not_signoff_ok_until_resign(self):
        req = self._request_mod_accepted_with_mod_step5_no_pc_tos()
        self.client.login(username="pctos_pc", password="pw-pctos")
        self.client.post(
            reverse("exam_moderation_pc_sign_tos", args=[req.pk]),
            self._minimal_png_post(),
        )
        req.refresh_from_db()
        self.assertTrue(_pc_tos_signoff_ok(req))
        req.tos_snapshot = {"rows": [{"k": "v"}], "cognitiveSummary": {"totalMarks": 0}}
        req.save(update_fields=["tos_snapshot"])
        req.refresh_from_db()
        self.assertFalse(_pc_tos_signoff_ok(req))

    def test_step5_sign_blocked_without_pc_tos_when_moderator_step5_done(self):
        req = self._request_mod_accepted_with_mod_step5_no_pc_tos()
        self.client.login(username="pctos_pc", password="pw-pctos")
        d = {
            "moderation_form_pc_remarks": "r",
            "signature_data": "data:image/png;base64," + MIN_PNG_B64,
        }
        r = self.client.post(reverse("exam_moderation_pc_step5_sign", args=[req.pk]), d)
        self.assertEqual(r.status_code, 403)

    def test_lecturer_tos_sign_url_still_exists_and_rejects_wrong_role(self):
        """Regression: lecturer ToS POST endpoint still exists and rejects wrong roles."""
        req = self._request_mod_accepted_with_mod_step5_no_pc_tos()
        self.client.login(username="pctos_owner", password="pw-pctos")
        r = self.client.post(
            reverse("exam_moderation_sign_tos", args=[req.pk]),
            self._minimal_png_post(),
        )
        self.assertEqual(r.status_code, 403)
