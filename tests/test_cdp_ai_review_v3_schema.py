"""CDP AI Review v3 schema validators (no OpenAI)."""

from __future__ import annotations

from django.test import SimpleTestCase

from apps.cdp_builder.ai_review_v3_schema import (
    CDPAIReviewV3ValidationError,
    align_row_evidence_reviews,
    validate_approver_review_v3,
    validate_assessment_alignment_v1,
    validate_creator_review_v3,
    validate_practical_row_evidence_v1,
    validate_resource_suitability_v1,
    validate_theory_row_evidence_v1,
)
from tests.cdp_ai_v3_fixtures import (
    approver_review_v3_ok,
    assessment_alignment_ok,
    creator_review_v3_ok,
    practical_evidence_ok,
    resource_suitability_ok,
    theory_evidence_ok,
)


class CDPAIReviewV3SchemaTests(SimpleTestCase):
    def test_theory_row_validator_rejects_missing_row(self):
        data = theory_evidence_ok(row_count=1)
        data["row_reviews"] = []
        with self.assertRaises(CDPAIReviewV3ValidationError):
            validate_theory_row_evidence_v1(data, expected_row_count=1)

    def test_practical_row_validator_rejects_wrong_row_index(self):
        data = practical_evidence_ok(row_count=1)
        data["row_reviews"][0]["row_index"] = 9
        with self.assertRaises(CDPAIReviewV3ValidationError):
            validate_practical_row_evidence_v1(data, expected_row_count=1)

    def test_creator_v3_rejects_approval_language(self):
        data = dict(creator_review_v3_ok())
        data["final_note"] = "You should return for revision immediately."
        with self.assertRaises(CDPAIReviewV3ValidationError):
            validate_creator_review_v3(data)

    def test_approver_v3_rejects_approve_with_fail_checklist(self):
        data = dict(approver_review_v3_ok())
        data["approval_recommendation"] = "APPROVE"
        data["checklist"]["theory_weekly_plan_coherence"] = "fail"
        with self.assertRaises(CDPAIReviewV3ValidationError):
            validate_approver_review_v3(data)

    def test_approver_v3_rejects_approve_with_critical_findings(self):
        data = dict(approver_review_v3_ok())
        data["approval_recommendation"] = "APPROVE"
        data["critical_findings"] = [
            {
                "area": "clo_coverage",
                "issue": "CLO2 not assessed.",
                "evidence": "No assessment row maps to CLO2.",
                "required_fix": "Add an assessment component.",
            }
        ]
        with self.assertRaises(CDPAIReviewV3ValidationError):
            validate_approver_review_v3(data)

    def test_assessment_alignment_normalizes_not_visible_alignment_status(self):
        data = dict(assessment_alignment_ok())
        rows = list(data["assessment_plan_findings"])
        if not rows:
            rows = [
                {
                    "component": "Final",
                    "weightage_percent": "40",
                    "claimed_clos": "CLO1",
                    "assessment_type": "theory",
                    "alignment_status": "aligned",
                    "issue": "ok",
                    "required_improvement": "none",
                }
            ]
        rows[0] = dict(rows[0])
        rows[0]["alignment_status"] = "not_visible"
        data["assessment_plan_findings"] = rows
        out = validate_assessment_alignment_v1(data)
        self.assertEqual(out["assessment_plan_findings"][0]["alignment_status"], "unclear")

    def test_approver_v3_normalizes_resource_suitability_finding_area(self):
        data = dict(approver_review_v3_ok())
        data["important_findings"] = [
            {
                "area": "resource_suitability",
                "issue": "References are generic.",
                "evidence": "Resource stage flagged weak topic support.",
                "suggested_fix": "Add one current reference per major topic.",
            }
        ]
        out = validate_approver_review_v3(data)
        self.assertEqual(out["important_findings"][0]["area"], "resources")

    def test_approver_v3_accepts_assessment_section_in_priority_rows(self):
        data = dict(approver_review_v3_ok())
        data["priority_rows_for_pc_attention"] = [
            {
                "section": "assessment",
                "week_no": "n/a",
                "topic": "Final exam weighting",
                "reason": "Theory/practical weights do not sum to 100%.",
                "required_fix": "Reconcile assessment components before approval.",
            }
        ]
        out = validate_approver_review_v3(data)
        self.assertEqual(out["priority_rows_for_pc_attention"][0]["section"], "assessment")

    def test_align_row_reviews_pads_missing_theory_row(self):
        base = theory_evidence_ok(row_count=2)
        partial = [base["row_reviews"][0]]
        input_rows = [
            {"week_no": "1", "topic": "A", "clos_covered": "CLO1", "gas_covered": "GA1"},
            {"week_no": "2", "topic": "B", "clos_covered": "CLO2", "gas_covered": "GA2"},
        ]
        aligned = align_row_evidence_reviews(
            partial,
            expected_row_count=2,
            input_rows=input_rows,
            section="theory",
        )
        data = dict(base)
        data["row_reviews"] = aligned
        out = validate_theory_row_evidence_v1(data, expected_row_count=2)
        self.assertEqual(len(out["row_reviews"]), 2)
        self.assertEqual(out["row_reviews"][1]["topic"], "B")

    def test_resource_suitability_normalizes_reference_currency_area(self):
        data = dict(resource_suitability_ok())
        data["resource_findings"] = list(data["resource_findings"]) + [
            {
                "area": "reference currency",
                "issue": "Some references appear dated.",
                "why_it_matters": "Students may rely on obsolete material.",
                "suggested_improvement": "Add one current industry reference per major topic.",
            }
        ]
        out = validate_resource_suitability_v1(data)
        self.assertEqual(out["resource_findings"][-1]["area"], "references")
