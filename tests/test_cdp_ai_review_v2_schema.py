"""CDP AI Review v2 schema validators (no OpenAI, no Celery)."""

from __future__ import annotations

from django.test import SimpleTestCase

from apps.cdp_builder.ai_review_v2_schema import (
    CDPAIReviewV2ValidationError,
    normalize_checklist_value,
    render_approver_review_v2_to_text,
    render_creator_review_v2_to_text,
    validate_approver_review_v2,
    validate_creator_review_v2,
)


def _creator_base_checklist(partial_theory: bool = False) -> dict[str, str]:
    t = "partial" if partial_theory else "pass"
    return {
        "theory_weekly_plan_coherence": t,
        "practical_weekly_plan_coherence": "pass",
        "clo_coverage_clarity": "pass",
        "ga_mapping_realism": "pass",
        "methods_activities_assessment_alignment": "pass",
        "assessment_plan_consistency": "pass",
        "reference_resource_suitability": "pass",
    }


def _approver_base_checklist(partial_theory: bool = False) -> dict[str, str]:
    t = "partial" if partial_theory else "pass"
    return {
        "theory_weekly_plan_coherence": t,
        "practical_weekly_plan_coherence": "pass",
        "clo_coverage_sufficiency": "pass",
        "ga_realism": "pass",
        "methods_activities_assessment_alignment": "pass",
        "assessment_plan_consistency": "pass",
        "reference_resource_suitability": "pass",
    }


def _creator_valid() -> dict:
    return {
        "schema_version": "cdp_ai_creator_review_v2",
        "quick_summary": "Weekly plans are mostly coherent; a few rows need clearer evidence for GA mapping.",
        "improvement_priority": "medium",
        "creator_guidance": "Tighten method descriptions where CLOs are listed without matching activities.",
        "strengths": ["Assessment weights align with weekly topics.", "References are relevant."],
        "improvement_findings": [
            {
                "area": "Theory week 3",
                "issue": "Methods line is vague.",
                "why_it_matters": "Reviewers cannot verify GA4 from the text alone.",
                "suggested_fix": "Name the activity that evidences creativity (e.g., open-ended design task).",
                "severity": "important",
            }
        ],
        "checklist": _creator_base_checklist(),
        "next_steps_for_creator": ["Update week 3 methods row.", "Re-scan GA claims across theory weeks."],
        "final_note": "With targeted edits to weekly evidence wording, the CDP will read stronger before sign-off.",
    }


def _approver_valid_return() -> dict:
    return {
        "schema_version": "cdp_ai_approver_review_v2",
        "quick_summary": "Assessment plan does not match weekly claims; return for alignment fixes.",
        "approval_recommendation": "RETURN_FOR_REVISION",
        "approval_risk_level": "high",
        "decision_rationale": "Multiple checklist failures and missing evidence for stated CLO coverage.",
        "critical_findings": [
            {
                "area": "Assessment plan",
                "issue": "Weights do not sum consistently with weekly assessment mentions.",
                "evidence": "Theory row 5 claims a quiz not listed in the assessment table.",
                "required_fix": "Reconcile assessment components with weekly rows.",
            }
        ],
        "important_findings": [
            {
                "area": "Practical week 2",
                "issue": "GA list is broad without method support.",
                "suggested_fix": "Tie each GA to a concrete lab activity.",
            }
        ],
        "enhancement_findings": [
            {
                "area": "References",
                "issue": "Textbooks are generic.",
                "optional_improvement": "Add one recent edition per stream.",
            }
        ],
        "pc_enforceable_actions": ["Require resubmission after assessment plan reconciliation."],
        "suggested_return_remarks": "Please align the assessment plan with weekly theory and practical rows, "
        "especially where quizzes or labs are referenced. Resubmit when reconciled.",
        "checklist": {
            "theory_weekly_plan_coherence": "fail",
            "practical_weekly_plan_coherence": "pass",
            "clo_coverage_sufficiency": "fail",
            "ga_realism": "partial",
            "methods_activities_assessment_alignment": "fail",
            "assessment_plan_consistency": "fail",
            "reference_resource_suitability": "partial",
        },
        "final_decision_note": "Return for revision is appropriate until assessment alignment is fixed.",
    }


class CDPAIReviewV2SchemaTests(SimpleTestCase):
    def test_creator_valid_fixture_accepted(self):
        d = validate_creator_review_v2(_creator_valid())
        self.assertEqual(d["schema_version"], "cdp_ai_creator_review_v2")
        self.assertEqual(d["checklist"]["theory_weekly_plan_coherence"], "pass")

    def test_creator_renderer_contains_sections(self):
        text = render_creator_review_v2_to_text(_creator_valid())
        self.assertIn("Quick Summary", text)
        self.assertIn("Improvement Priority", text)
        self.assertIn("medium", text)

    def test_creator_rejects_approval_recommendation_key(self):
        bad = _creator_valid()
        bad["approval_recommendation"] = "APPROVE"
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_creator_review_v2(bad)

    def test_creator_rejects_suggested_return_remarks_key(self):
        bad = _creator_valid()
        bad["suggested_return_remarks"] = "Return the CDP."
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_creator_review_v2(bad)

    def test_creator_rejects_pc_enforceable_actions_key(self):
        bad = _creator_valid()
        bad["pc_enforceable_actions"] = ["x"]
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_creator_review_v2(bad)

    def test_creator_rejects_return_for_revision_in_final_note(self):
        bad = _creator_valid()
        bad["final_note"] = "You should return for revision before submitting."
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_creator_review_v2(bad)

    def test_creator_rejects_pc_should_reject_in_guidance(self):
        bad = _creator_valid()
        bad["creator_guidance"] = "The PC should reject this until you fix week 2."
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_creator_review_v2(bad)

    def test_creator_rejects_missing_checklist_key(self):
        bad = _creator_valid()
        bad["checklist"] = {"theory_weekly_plan_coherence": "pass"}
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_creator_review_v2(bad)

    def test_creator_rejects_invalid_checklist_value(self):
        bad = _creator_valid()
        bad["checklist"] = _creator_base_checklist()
        bad["checklist"]["clo_coverage_clarity"] = "maybe"
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_creator_review_v2(bad)

    def test_creator_rejects_critical_severity(self):
        bad = _creator_valid()
        bad["improvement_findings"][0]["severity"] = "critical"
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_creator_review_v2(bad)

    def test_approver_valid_return_accepted(self):
        d = validate_approver_review_v2(_approver_valid_return())
        self.assertEqual(d["approval_recommendation"], "RETURN_FOR_REVISION")

    def test_approver_renderer_contains_sections(self):
        text = render_approver_review_v2_to_text(_approver_valid_return())
        self.assertIn("Approval Recommendation", text)
        self.assertIn("Suggested Return Remarks", text)
        self.assertIn("RETURN_FOR_REVISION", text)

    def test_approver_rejects_approve_with_checklist_fail(self):
        bad = _approver_valid_return()
        bad["approval_recommendation"] = "APPROVE"
        bad["critical_findings"] = []
        bad["suggested_return_remarks"] = "x" * 25
        bad["checklist"] = _approver_base_checklist()
        bad["checklist"]["assessment_plan_consistency"] = "fail"
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_approver_review_v2(bad)

    def test_approver_rejects_approve_with_high_risk(self):
        bad = _approver_valid_return()
        bad["approval_recommendation"] = "APPROVE"
        bad["approval_risk_level"] = "high"
        bad["critical_findings"] = []
        bad["checklist"] = {k: "pass" for k in bad["checklist"]}
        bad["suggested_return_remarks"] = "x" * 25
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_approver_review_v2(bad)

    def test_approver_rejects_approve_with_critical_findings(self):
        bad = _approver_valid_return()
        bad["approval_recommendation"] = "APPROVE"
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_approver_review_v2(bad)

    def test_approver_rejects_return_with_blank_remarks(self):
        bad = _approver_valid_return()
        bad["suggested_return_remarks"] = "   "
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_approver_review_v2(bad)

    def test_approver_rejects_return_with_too_short_remarks(self):
        bad = _approver_valid_return()
        bad["suggested_return_remarks"] = "Too short — fix it."
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_approver_review_v2(bad)

    def test_approver_rejects_invalid_recommendation(self):
        bad = _approver_valid_return()
        bad["approval_recommendation"] = "MAYBE"
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_approver_review_v2(bad)

    def test_approver_rejects_invalid_checklist_value(self):
        bad = _approver_valid_return()
        bad["checklist"]["ga_realism"] = "nope"
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_approver_review_v2(bad)

    def test_non_dict_rejected_creator(self):
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_creator_review_v2([])  # type: ignore[arg-type]

    def test_non_dict_rejected_approver(self):
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_approver_review_v2("x")  # type: ignore[arg-type]

    def test_wrong_schema_version_creator(self):
        bad = _creator_valid()
        bad["schema_version"] = "other"
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_creator_review_v2(bad)

    def test_wrong_schema_version_approver(self):
        bad = _approver_valid_return()
        bad["schema_version"] = "cdp_ai_creator_review_v2"
        with self.assertRaises(CDPAIReviewV2ValidationError):
            validate_approver_review_v2(bad)

    def test_normalize_checklist_value_accepts_casing(self):
        self.assertEqual(normalize_checklist_value("PASS"), "pass")
        self.assertEqual(normalize_checklist_value(" Partial "), "partial")

    def test_normalize_checklist_value_rejects_invalid(self):
        with self.assertRaises(CDPAIReviewV2ValidationError):
            normalize_checklist_value("maybe")
