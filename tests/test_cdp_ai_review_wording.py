"""
CDP AI review: first-section heading is Quick Summary (legacy: Quick verdict in stored text).
"""

from pathlib import Path

from django.test import TestCase


def _split_first_section_like_approval_view(content: str) -> str:
    """Mirror apps.cdp_builder.views.cdp_ai_approval_review extraction (no heading string match)."""
    quick = content
    idx = quick.find("\n2)")
    if idx == -1:
        idx = quick.find("\n2) ")
    if idx > 0:
        quick = quick[:idx].strip()
    else:
        parts = quick.split("\n\n")
        quick = (parts[0] if parts else quick).strip()
    return quick


class CDPAIReviewPromptWordingTests(TestCase):
    """CDP AI prompts ship as final Creator / Approver Review v2 contracts (inspect file; no live API)."""

    def test_prompts_include_final_v2_contract_markers(self):
        prompts_path = Path(__file__).resolve().parents[1] / "apps" / "cdp_builder" / "ai_prompts.py"
        text = prompts_path.read_text(encoding="utf-8")
        self.assertIn("CDP_AI_CREATOR_REVIEW_V2_SYSTEM_PROMPT", text)
        self.assertIn("You are a rigorous academic quality reviewer for UTAS Course Delivery Plans.", text)
        self.assertIn('"schema_version": "cdp_ai_creator_review_v2"', text)
        self.assertIn("CDP_AI_APPROVER_REVIEW_V2_SYSTEM_PROMPT", text)
        self.assertIn("assisting the Program Coordinator with approval-readiness decision support", text)
        self.assertIn('"schema_version": "cdp_ai_approver_review_v2"', text)
        self.assertIn("clo_coverage_sufficiency", text)
        self.assertNotIn("1) Quick Summary", text)

    def test_v3_staged_prompts_include_row_evidence_contracts(self):
        v3_path = Path(__file__).resolve().parents[1] / "apps" / "cdp_builder" / "ai_review_v3_prompts.py"
        text = v3_path.read_text(encoding="utf-8")
        self.assertIn("THEORY_ROW_EVIDENCE_SYSTEM_PROMPT", text)
        self.assertIn('"schema_version": "cdp_ai_theory_row_evidence_v1"', text)
        self.assertIn("CREATOR_SYNTHESIS_SYSTEM_PROMPT", text)
        self.assertIn('"schema_version": "cdp_ai_creator_review_v3"', text)
        self.assertIn("APPROVER_SYNTHESIS_SYSTEM_PROMPT", text)
        self.assertIn('"schema_version": "cdp_ai_approver_review_v3"', text)
        self.assertIn("overclaim_risk", text)


class CDPAIReviewFirstSectionExtractionTests(TestCase):
    def test_extraction_same_for_legacy_quick_verdict_and_new_quick_summary(self):
        body_old = (
            "1) Quick verdict\n\nThe plan is coherent.\n\n2) Major issues\n- none\n"
        )
        body_new = (
            "1) Quick Summary\n\nThe plan is coherent.\n\n2) Major issues\n- none\n"
        )
        for body in (body_old, body_new):
            first = _split_first_section_like_approval_view(body)
            self.assertIn("The plan is coherent.", first)
            self.assertNotIn("Major issues", first)

    def test_fallback_first_paragraph_when_no_section_2_marker(self):
        text = "1) Quick verdict\nSingle block without numbered section 2."
        first = _split_first_section_like_approval_view(text)
        self.assertIn("Single block", first)
