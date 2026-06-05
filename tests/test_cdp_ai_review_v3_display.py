"""Phase AI-5B/5C: structured v3 display payloads, labels, and regression guardrails."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.cdp_builder import ai_jobs
from apps.cdp_builder.ai_review_v2_schema import APPROVER_CHECKLIST_KEYS, CREATOR_CHECKLIST_KEYS
from apps.cdp_builder.ai_review_v3_display import (
    DISPLAY_FORMAT_APPROVER_V3,
    DISPLAY_FORMAT_CREATOR_V3,
    DISPLAY_FORMAT_LEGACY,
    approval_recommendation_to_label,
    build_approver_display_payload,
    build_creator_display_payload,
    checklist_key_to_label,
    structured_display_for_job,
)
from apps.cdp_builder.ai_review_v3_schema import BUNDLE_VERSION
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument
from tests.cdp_ai_v3_fixtures import approver_review_v3_ok, creator_review_v3_ok

User = get_user_model()

CREATOR_SECTION_KEYS = frozenset(
    {
        "quick_summary",
        "improvement_priority",
        "main_problem",
        "creator_guidance",
        "strengths",
        "priority_weekly_rows",
        "improvement_findings",
        "checklist",
        "next_steps",
        "final_note",
    }
)

APPROVER_ONLY_KEYS = frozenset(
    {
        "approval_recommendation",
        "approval_risk_level",
        "decision_rationale",
        "critical_findings",
        "important_findings",
        "enhancement_findings",
        "priority_rows",
        "pc_enforceable_actions",
        "suggested_return_remarks",
        "final_decision_note",
    }
)


class CDPAIReviewV3DisplayTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="disp_own", email="d@e.com", password="pw")
        self.doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code="DISP100",
            course_title="Display Course",
            semester="Spring",
            academic_year="2025-26",
            status="DRAFT",
            data={},
        )

    def _completed_job(self, *, purpose: str, synthesis: dict) -> CDPAIReviewJob:
        return CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=purpose,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json={
                "schema_version": BUNDLE_VERSION,
                "stages": {"synthesis": synthesis},
            },
            full_review_text="Full rendered review text.",
            quick_verdict="Quick verdict text.",
        )

    def test_checklist_labels_preserve_clo_and_ga_capitalization(self):
        self.assertEqual(checklist_key_to_label("clo_coverage_clarity"), "CLO coverage clarity")
        self.assertEqual(checklist_key_to_label("clo_coverage_sufficiency"), "CLO coverage sufficiency")
        self.assertEqual(checklist_key_to_label("ga_realism"), "GA realism")
        self.assertEqual(checklist_key_to_label("ga_mapping_realism"), "GA mapping realism")

    def test_checklist_labels_from_creator_and_approver_keys(self):
        for key in CREATOR_CHECKLIST_KEYS:
            label = checklist_key_to_label(key)
            self.assertNotIn("Clo ", label)
            self.assertNotIn("Ga ", label)
            if "clo" in key:
                self.assertIn("CLO", label)
            if "ga" in key:
                self.assertIn("GA", label)
        for key in APPROVER_CHECKLIST_KEYS:
            label = checklist_key_to_label(key)
            self.assertNotIn("Clo ", label)
            if "clo" in key:
                self.assertIn("CLO", label)

    def test_approval_recommendation_display_labels(self):
        self.assertEqual(approval_recommendation_to_label("APPROVE_WITH_MINOR_NOTES"), "Approve with minor notes")
        self.assertEqual(approval_recommendation_to_label("RETURN_FOR_REVISION"), "Return for revision")

    def test_creator_structured_display_includes_required_sections(self):
        display = build_creator_display_payload(creator_review_v3_ok())
        for key in CREATOR_SECTION_KEYS:
            self.assertIn(key, display, msg=f"missing creator section {key}")
        for key in APPROVER_ONLY_KEYS:
            self.assertNotIn(key, display, msg=f"creator must not expose {key}")

    def test_approver_structured_display_includes_required_sections(self):
        display = build_approver_display_payload(approver_review_v3_ok())
        self.assertIn("quick_summary", display)
        self.assertIn("approval_recommendation", display)
        self.assertIn("approval_risk_level", display)
        self.assertIn("decision_rationale", display)
        self.assertIn("critical_findings", display)
        self.assertIn("pc_enforceable_actions", display)
        self.assertIn("suggested_return_remarks", display)
        self.assertIn("checklist", display)
        self.assertIn("final_decision_note", display)
        self.assertNotIn("creator_guidance", display)
        self.assertNotIn("next_steps", display)

    def test_creator_structured_display_from_bundle(self):
        job = self._completed_job(
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            synthesis=creator_review_v3_ok(),
        )
        display = structured_display_for_job(job)
        self.assertIsNotNone(display)
        self.assertEqual(display["format"], DISPLAY_FORMAT_CREATOR_V3)
        self.assertTrue(display["priority_weekly_rows"])
        self.assertTrue(display["checklist"])

    def test_approver_structured_display_from_bundle(self):
        job = self._completed_job(
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            synthesis=approver_review_v3_ok(),
        )
        display = structured_display_for_job(job)
        self.assertIsNotNone(display)
        self.assertEqual(display["format"], DISPLAY_FORMAT_APPROVER_V3)
        self.assertEqual(display["recommendation_label"], "Approve with minor notes")

    def test_legacy_text_job_has_no_structured_display(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json={"schema_version": "legacy_plain", "notes": "old"},
            full_review_text="Plain text only.",
        )
        self.assertIsNone(structured_display_for_job(job))
        status = ai_jobs.owner_ai_job_status_dict(job)
        self.assertIsNone(status["structured_display"])
        self.assertEqual(status["review_format"], DISPLAY_FORMAT_LEGACY)
        self.assertEqual(status["review"], "Plain text only.")

    def test_empty_output_json_falls_back_to_legacy(self):
        job = CDPAIReviewJob.objects.create(
            cdp_document=self.doc,
            requested_by=self.owner,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            status=CDPAIReviewJob.Status.COMPLETED,
            output_json={},
            full_review_text="Text without bundle.",
        )
        self.assertIsNone(structured_display_for_job(job))
        status = ai_jobs.owner_ai_job_status_dict(job)
        self.assertEqual(status["review_format"], DISPLAY_FORMAT_LEGACY)

    def test_owner_status_includes_structured_display_not_admin_diagnostics(self):
        job = self._completed_job(
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            synthesis=creator_review_v3_ok(),
        )
        job.admin_diagnostic_json = {"provider": "openai", "tokens": 999}
        job.save(update_fields=["admin_diagnostic_json"])
        status = ai_jobs.owner_ai_job_status_dict(job)
        self.assertEqual(status["review_format"], DISPLAY_FORMAT_CREATOR_V3)
        self.assertTrue(status["has_structured_output"])
        self.assertIsNotNone(status["structured_display"])
        blob = json.dumps(status)
        self.assertNotIn("admin_diagnostic_json", blob)
        self.assertNotIn("admin_diagnostic", blob)

    def test_approval_status_includes_structured_display(self):
        job = self._completed_job(
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            synthesis=approver_review_v3_ok(),
        )
        status = ai_jobs.approval_ai_job_status_dict(job)
        self.assertEqual(status["review_format"], DISPLAY_FORMAT_APPROVER_V3)
        self.assertIsNotNone(status["structured_display"])
        self.assertEqual(status["full_review"], "Full rendered review text.")

    def test_creator_partial_template_section_titles(self):
        from django.template.loader import get_template

        html = get_template("cdp_builder/partials/ai_review_creator_structured.html").render({})
        self.assertIn("Quick summary", html)
        self.assertIn("Main issue", html)
        self.assertIn("Priority weekly rows", html)
        self.assertIn("Improvement findings", html)
        self.assertIn("Next steps", html)
        self.assertIn("structuredDisplay", html)

    def test_approver_partial_template_section_titles(self):
        from django.template.loader import get_template

        html = get_template("cdp_builder/partials/ai_review_approver_structured.html").render({})
        self.assertIn("Approval recommendation", html)
        self.assertIn("Risk level", html)
        self.assertIn("Decision rationale", html)
        self.assertIn("Critical findings", html)
        self.assertIn("PC-enforceable actions", html)
        self.assertIn("Return remarks draft", html)
        self.assertIn("copyReturnRemarks", html)
        self.assertIn("structuredDisplay", html)
