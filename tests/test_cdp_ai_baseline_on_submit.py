"""Phase 6B: submit-time internal creator AI baseline preparation."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.ai_baseline import get_cdp_ai_baseline, try_create_baseline_from_owner_job
from apps.cdp_builder.ai_baseline_submit import ensure_creator_baseline_on_submit
from apps.cdp_builder.ai_jobs import (
    CREATOR_AI_TRIGGER_SUBMIT_AUTO,
    count_manual_creator_ai_runs,
    create_cdp_ai_review_job,
    mark_cdp_ai_job_completed,
)
from apps.cdp_builder.ai_review_payload import build_owner_ai_payload_from_doc
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument, CDPSignOff
from apps.cdp_builder.tasks import run_cdp_ai_review_job
from apps.workflows.models import AuditLog, Task
from tests.cdp_ai_v3_fixtures import creator_review_v3_ok, openai_json_side_effect_for_owner

User = get_user_model()

_EECE_UNIT = "Electrical, Electronics & Computer Engineering"
_SPEC = "Computer Engineering"


def _ensure_staff_profile(user, *, role=None, branch=UtasBranch.MUSCAT):
    role_obj = role
    if role_obj is None:
        role_obj, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})
    StaffProfile.objects.update_or_create(
        user=user,
        defaults={
            "name": user.username,
            "email": user.email or f"{user.username}@example.com",
            "role": role_obj,
            "branch": branch,
            "unit": _EECE_UNIT,
            "specialization": _SPEC,
        },
    )


def _pc_role():
    return Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"})[0]



def _owner_bundle():
    return {
        "schema_version": "cdp_ai_review_v3_bundle",
        "stages": {"synthesis": creator_review_v3_ok()},
    }


class CDPAIBaselineOnSubmitHelperTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="sub_own", email="sub@e.com", password="pw-sub")
        self.pc = User.objects.create_user(username="sub_pc", email="pc@e.com", password="pw-pc")
        _ensure_staff_profile(self.owner)
        _ensure_staff_profile(self.pc, role=_pc_role())
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="SUB101",
            course_title="Submit baseline course",
            semester="Fall",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="PREPARER_SIGNED",
            data={
                **default_cdp_data(),
                "approved_by_user_id": str(self.pc.id),
                "course_description": "Persisted description for submit_auto",
            },
        )
        CDPSignOff.objects.create(
            cdp_document=self.doc,
            signoff_key="PREPARED_BY_1",
            assigned_to=self.owner,
            status="SIGNED",
            signed_by=self.owner,
        )

    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="cel-sub"))
    def test_ensure_queues_owner_review_with_submit_auto(self, mock_delay):
        job = ensure_creator_baseline_on_submit(doc=self.doc, actor=self.owner)
        self.assertIsNotNone(job)
        self.assertEqual(job.purpose, CDPAIReviewJob.Purpose.OWNER_REVIEW)
        self.assertEqual(job.requested_by_id, self.owner.id)
        self.assertEqual(job.input_payload_json.get("trigger"), CREATOR_AI_TRIGGER_SUBMIT_AUTO)
        self.assertEqual(job.input_payload_json.get("course_description"), "Persisted description for submit_auto")
        mock_delay.assert_called_once_with(job.id)
        self.assertTrue(
            AuditLog.objects.filter(
                action="CDP_AI_BASELINE_PREP_QUEUED",
                entity_type="CDPAIReviewJob",
                entity_id=str(job.pk),
            ).exists()
        )

    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="cel-sub"))
    def test_skips_when_baseline_exists(self, mock_delay):
        existing = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "SUB101"},
        )
        mark_cdp_ai_job_completed(
            existing,
            full_review_text="done",
            model_used="gpt",
            output_json=_owner_bundle(),
        )
        try_create_baseline_from_owner_job(existing)
        self.assertIsNone(ensure_creator_baseline_on_submit(doc=self.doc, actor=self.owner))
        mock_delay.assert_not_called()

    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="cel-sub"))
    def test_skips_when_active_creator_job_exists(self, mock_delay):
        CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.QUEUED,
            input_payload_json={"course_code": "SUB101", "trigger": "manual"},
        )
        self.assertIsNone(ensure_creator_baseline_on_submit(doc=self.doc, actor=self.owner))
        mock_delay.assert_not_called()

    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", side_effect=RuntimeError("broker down"))
    def test_enqueue_failure_does_not_raise_and_audits_failure(self, _mock_delay):
        job = ensure_creator_baseline_on_submit(doc=self.doc, actor=self.owner)
        self.assertIsNone(job)
        failed = CDPAIReviewJob.objects.filter(cdp_document=self.doc).first()
        self.assertEqual(failed.status, CDPAIReviewJob.Status.FAILED)
        self.assertTrue(
            AuditLog.objects.filter(
                action="CDP_AI_BASELINE_PREP_FAILED",
                entity_type="CDPAIReviewJob",
            ).exists()
        )


class CDPAIBaselineOnSubmitViewTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="subv_own", email="sv@e.com", password="pw-sv")
        self.pc = User.objects.create_user(username="subv_pc", email="svpc@e.com", password="pw-svpc")
        _ensure_staff_profile(self.owner)
        _ensure_staff_profile(self.pc, role=_pc_role())
        self.data = {
            **default_cdp_data(),
            "approved_by_user_id": str(self.pc.id),
            "course_description": "Submitted via view",
        }
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="SUBV01",
            course_title="Submit view course",
            semester="Fall",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="PREPARER_SIGNED",
            data=dict(self.data),
        )
        CDPSignOff.objects.create(
            cdp_document=self.doc,
            signoff_key="PREPARED_BY_1",
            assigned_to=self.owner,
            status="SIGNED",
            signed_by=self.owner,
        )
        self.client.login(username="subv_own", password="pw-sv")

    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="cel-view"))
    def test_standalone_submit_enqueues_submit_auto(self, mock_delay):
        r = self.client.post(
            reverse("cdp_submit", args=[self.doc.id]),
            {"approved_by_user_id": str(self.pc.id)},
        )
        self.assertEqual(r.status_code, 302)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, "SUBMITTED")
        job = CDPAIReviewJob.objects.get(cdp_document=self.doc)
        self.assertEqual(job.input_payload_json.get("trigger"), CREATOR_AI_TRIGGER_SUBMIT_AUTO)
        self.assertEqual(job.requested_by_id, self.owner.id)
        mock_delay.assert_called_once()

    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="cel-edit"))
    def test_edit_post_submit_for_approval_enqueues_submit_auto(self, mock_delay):
        r = self.client.post(
            reverse("cdp_edit", args=[self.doc.id]),
            {
                "submit_for_approval": "1",
                "approved_by_user_id": str(self.pc.id),
            },
        )
        self.assertEqual(r.status_code, 302)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, "SUBMITTED")
        job = CDPAIReviewJob.objects.get(cdp_document=self.doc)
        self.assertEqual(job.input_payload_json.get("trigger"), CREATOR_AI_TRIGGER_SUBMIT_AUTO)
        mock_delay.assert_called_once()

    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", side_effect=RuntimeError("broker down"))
    def test_submit_succeeds_when_enqueue_raises(self, _mock_delay):
        r = self.client.post(
            reverse("cdp_submit", args=[self.doc.id]),
            {"approved_by_user_id": str(self.pc.id)},
        )
        self.assertEqual(r.status_code, 302)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, "SUBMITTED")
        self.assertTrue(Task.objects.filter(task_type="CDP_APPROVAL_SIGN").exists())

    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="cel-view"))
    def test_submit_with_existing_baseline_does_not_enqueue(self, mock_delay):
        job = create_cdp_ai_review_job(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={"course_code": "SUBV01", "trigger": "manual"},
        )
        mark_cdp_ai_job_completed(
            job,
            full_review_text="done",
            model_used="gpt",
            output_json=_owner_bundle(),
        )
        try_create_baseline_from_owner_job(job)
        r = self.client.post(
            reverse("cdp_submit", args=[self.doc.id]),
            {"approved_by_user_id": str(self.pc.id)},
        )
        self.assertEqual(r.status_code, 302)
        mock_delay.assert_not_called()
        self.assertEqual(CDPAIReviewJob.objects.filter(cdp_document=self.doc).count(), 1)

    @override_settings(OPENAI_API_KEY="sk-test", CDP_AI_REVIEW_MODEL="gpt-test")
    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    @patch("apps.platform_ai.client.call_openai_chat_text")
    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="cel-sync"))
    def test_submit_auto_job_completion_creates_baseline(self, _mock_delay, _mock_text, _mock_json):
        self.client.post(
            reverse("cdp_submit", args=[self.doc.id]),
            {"approved_by_user_id": str(self.pc.id)},
        )
        job = CDPAIReviewJob.objects.get(cdp_document=self.doc)
        run_cdp_ai_review_job(job.id)
        baseline = get_cdp_ai_baseline(self.doc)
        self.assertIsNotNone(baseline)
        self.assertEqual(baseline.source_job_id, job.id)

    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="cel-limit"))
    def test_submit_auto_does_not_consume_manual_limit(self, _mock_delay):
        self.client.post(
            reverse("cdp_submit", args=[self.doc.id]),
            {"approved_by_user_id": str(self.pc.id)},
        )
        self.assertEqual(count_manual_creator_ai_runs(cdp_document=self.doc), 0)
        with patch("apps.cdp_builder.views.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="m1")):
            r = self.client.post(
                reverse("cdp_ai_review", args=[self.doc.id]),
                {"course_code": "SUBV01", "course_title": self.doc.course_title},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
        self.assertEqual(r.status_code, 202)


class CDPAIBaselineOnSubmitPayloadTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="pay_own", email="pay@e.com", password="pw-pay")
        Course.objects.create(code="NOLABSUB", title="No lab submit", course_type=4)
        Course.objects.create(code="WITHLABSUB", title="With lab submit", course_type=1)
        self.base_data = default_cdp_data()
        self.base_data["course_description"] = "From persisted doc.data"

    def test_payload_from_persisted_doc_data(self):
        doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="WITHLABSUB",
            course_title="Lab course",
            semester="Fall",
            academic_year="2025-26",
            status="SUBMITTED",
            data=dict(self.base_data),
        )
        payload = build_owner_ai_payload_from_doc(doc)
        self.assertEqual(payload["course_description"], "From persisted doc.data")
        self.assertTrue(payload["practical_lab_applicable"])

    def test_no_lab_course_payload_practical_false(self):
        doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="NOLABSUB",
            course_title="Theory course",
            semester="Fall",
            academic_year="2025-26",
            status="SUBMITTED",
            data=dict(self.base_data),
        )
        payload = build_owner_ai_payload_from_doc(doc)
        self.assertFalse(payload["practical_lab_applicable"])

    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="cel-nolab"))
    def test_submit_auto_includes_practical_lab_from_catalog(self, _mock_delay):
        owner = User.objects.create_user(username="nolab_sub", email="nl@e.com", password="pw-nl")
        pc = User.objects.create_user(username="nolab_pc", email="nlpc@e.com", password="pw-nlpc")
        _ensure_staff_profile(owner)
        _ensure_staff_profile(pc, role=_pc_role())
        doc = CDPDocument.objects.create(
            owner=owner,
            course_code="NOLABSUB",
            course_title="Theory course",
            semester="Fall",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="PREPARER_SIGNED",
            data={**default_cdp_data(), "approved_by_user_id": str(pc.id)},
        )
        CDPSignOff.objects.create(
            cdp_document=doc,
            signoff_key="PREPARED_BY_1",
            assigned_to=owner,
            status="SIGNED",
            signed_by=owner,
        )
        self.client.login(username="nolab_sub", password="pw-nl")
        self.client.post(reverse("cdp_submit", args=[doc.id]), {"approved_by_user_id": str(pc.id)})
        job = CDPAIReviewJob.objects.get(cdp_document=doc)
        self.assertFalse(job.input_payload_json.get("practical_lab_applicable"))


class CDPAIBaselineOnSubmitWorkflowTests(TestCase):
    @patch("apps.cdp_builder.ai_baseline_submit.run_cdp_ai_review_job_task.delay", return_value=MagicMock(id="cel-wf"))
    def test_submit_creates_approval_task_and_workflow(self, _mock_delay):
        owner = User.objects.create_user(username="wf_own", email="wf@e.com", password="pw-wf")
        pc = User.objects.create_user(username="wf_pc", email="wfpc@e.com", password="pw-wfpc")
        _ensure_staff_profile(owner)
        _ensure_staff_profile(pc, role=_pc_role())
        doc = CDPDocument.objects.create(
            owner=owner,
            course_code="WFSUB1",
            course_title="Workflow submit",
            semester="Fall",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="PREPARER_SIGNED",
            data={**default_cdp_data(), "approved_by_user_id": str(pc.id)},
        )
        CDPSignOff.objects.create(
            cdp_document=doc,
            signoff_key="PREPARED_BY_1",
            assigned_to=owner,
            status="SIGNED",
            signed_by=owner,
        )
        self.client.login(username="wf_own", password="pw-wf")
        r = self.client.post(reverse("cdp_submit", args=[doc.id]), {"approved_by_user_id": str(pc.id)})
        self.assertEqual(r.status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "SUBMITTED")
        self.assertIsNotNone(doc.workflow_id)
        self.assertTrue(
            Task.objects.filter(
                workflow_id=doc.workflow_id,
                task_type="CDP_APPROVAL_SIGN",
                assigned_to=pc,
                status="TODO",
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action="CDP_SUBMITTED", entity_type="CDPDocument", entity_id=str(doc.id)).exists()
        )
