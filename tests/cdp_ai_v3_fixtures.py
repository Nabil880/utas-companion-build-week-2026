"""Shared fixtures for CDP AI Review v3 pipeline tests."""

from __future__ import annotations

import json
from typing import Any

from apps.cdp_builder.ai_review_v3_schema import (
    validate_approver_review_v3,
    validate_assessment_alignment_v1,
    validate_creator_review_v3,
    validate_practical_row_evidence_v1,
    validate_resource_suitability_v1,
    validate_theory_row_evidence_v1,
)


def _theory_row(i: int) -> dict[str, Any]:
    return {
        "row_index": i,
        "week_no": str(i + 1),
        "topic": f"Topic {i + 1}",
        "claimed_clos": "CLO1",
        "claimed_gas": "GA1",
        "clo_alignment": "adequate",
        "ga_alignment": "adequate",
        "methods_evidence": "adequate",
        "assessment_evidence": "adequate",
        "overclaim_risk": "low",
        "row_verdict": "acceptable",
        "specific_issue": "Minor clarity gap.",
        "required_improvement": "Name one formative check.",
        "evidence_reasoning": "Methods mention a quiz aligned to CLO1.",
    }


def _practical_row(i: int) -> dict[str, Any]:
    return {
        "row_index": i,
        "week_no": str(i + 1),
        "topic": f"Lab {i + 1}",
        "claimed_clos": "CLO1",
        "claimed_gas": "GA2",
        "hands_on_activity_evidence": "adequate",
        "clo_alignment": "adequate",
        "ga_alignment": "adequate",
        "assessment_evidence": "adequate",
        "theory_practical_connection": "adequate",
        "overclaim_risk": "low",
        "row_verdict": "acceptable",
        "specific_issue": "Activity could be more explicit.",
        "required_improvement": "State the hands-on task.",
        "evidence_reasoning": "Practical row describes a lab exercise.",
    }


def theory_evidence_ok(*, row_count: int = 1) -> dict:
    d = {
        "schema_version": "cdp_ai_theory_row_evidence_v1",
        "overall_theory_judgement": "Theory rows are mostly evidenced.",
        "row_reviews": [_theory_row(i) for i in range(row_count)],
        "theory_priority_rows": [],
    }
    return validate_theory_row_evidence_v1(d, expected_row_count=row_count)


def practical_evidence_ok(*, row_count: int = 0) -> dict:
    d = {
        "schema_version": "cdp_ai_practical_row_evidence_v1",
        "overall_practical_judgement": "Practical rows are acceptable.",
        "row_reviews": [_practical_row(i) for i in range(row_count)],
        "practical_priority_rows": [],
    }
    return validate_practical_row_evidence_v1(d, expected_row_count=row_count)


def assessment_alignment_ok() -> dict:
    d = {
        "schema_version": "cdp_ai_assessment_alignment_v1",
        "overall_assessment_judgement": "Assessment plan aligns with weekly claims.",
        "assessment_plan_findings": [],
        "weekly_assessment_gaps": [],
        "clo_assessment_coverage": [],
        "assessment_priority_actions": [],
    }
    return validate_assessment_alignment_v1(d)


def resource_suitability_ok() -> dict:
    d = {
        "schema_version": "cdp_ai_resource_suitability_v1",
        "overall_resource_judgement": "Resources are adequate.",
        "resource_fit": "adequate",
        "resource_findings": [],
        "topics_with_resource_gaps": [],
        "resource_priority_actions": [],
    }
    return validate_resource_suitability_v1(d)


def creator_review_v3_ok() -> dict:
    d = {
        "schema_version": "cdp_ai_creator_review_v3",
        "quick_summary": "Week 2 theory over-claims CLO2 without assessment evidence.",
        "improvement_priority": "medium",
        "creator_guidance": "Tighten week 2 methods and assessment linkage.",
        "main_problem": "CLO/GA claims in theory week 2 lack supporting assessment evidence.",
        "strengths": ["Week 1 topic and methods are specific."],
        "priority_weekly_rows": [
            {
                "section": "theory",
                "week_no": "2",
                "topic": "Topic 2",
                "problem": "CLO2 claimed without quiz or task evidence.",
                "suggested_fix": "Add a named formative assessment in assessment_methods.",
            }
        ],
        "improvement_findings": [
            {
                "area": "clo_coverage",
                "issue": "Week 2 CLO claim is thin.",
                "why_it_matters": "Reviewers cannot verify CLO2 coverage.",
                "suggested_fix": "Link CLO2 to a specific activity and assessment.",
                "severity": "important",
            }
        ],
        "checklist": {
            "theory_weekly_plan_coherence": "pass",
            "practical_weekly_plan_coherence": "pass",
            "clo_coverage_clarity": "partial",
            "ga_mapping_realism": "pass",
            "methods_activities_assessment_alignment": "partial",
            "assessment_plan_consistency": "pass",
            "reference_resource_suitability": "pass",
        },
        "next_steps_for_creator": ["Revise theory week 2 assessment_methods."],
        "final_note": "Address week 2 evidence before submission.",
    }
    return validate_creator_review_v3(d)


def approver_review_v3_ok() -> dict:
    d = {
        "schema_version": "cdp_ai_approver_review_v3",
        "quick_summary": "Minor documentation edits only.",
        "approval_recommendation": "APPROVE_WITH_MINOR_NOTES",
        "approval_risk_level": "low",
        "decision_rationale": "Row-level evidence is adequate with minor week 1 gaps.",
        "critical_findings": [],
        "important_findings": [
            {
                "area": "theory_weekly_plan",
                "issue": "Week 1 methods line is terse.",
                "evidence": "Theory row 1 methods field is one word.",
                "suggested_fix": "Expand methods to name one formative check.",
            }
        ],
        "enhancement_findings": [],
        "priority_rows_for_pc_attention": [],
        "pc_enforceable_actions": [],
        "suggested_return_remarks": "",
        "checklist": {
            "theory_weekly_plan_coherence": "pass",
            "practical_weekly_plan_coherence": "pass",
            "clo_coverage_sufficiency": "pass",
            "ga_realism": "pass",
            "methods_activities_assessment_alignment": "pass",
            "assessment_plan_consistency": "pass",
            "reference_resource_suitability": "pass",
        },
        "final_decision_note": "Consistent with APPROVE_WITH_MINOR_NOTES.",
    }
    return validate_approver_review_v3(d)


def followup_review_ok(*, improvement_percent: int = 80) -> dict:
    from apps.cdp_builder.ai_review_followup_schema import validate_followup_review_v1

    d = {
        "schema_version": "cdp_ai_followup_review_v1",
        "review_summary": "Several previous concerns appear to have been addressed.",
        "improvement_percent": improvement_percent,
        "suggestions_addressed": [
            {
                "area": "theory_weekly_plan",
                "original_issue": "Week 2 CLO claim is thin.",
                "status": "addressed",
                "evidence": "Week 2 now names a formative quiz.",
                "notes": "",
            }
        ],
        "remaining_suggestions": [
            {
                "area": "assessment_plan",
                "issue": "Midterm CLO mapping still vague.",
                "suggested_fix": "Name assessed CLOs explicitly.",
            }
        ],
        "strengths": ["Assessment alignment is stronger."],
        "guidance": "Tighten midterm CLO mapping before submission.",
    }
    return validate_followup_review_v1(d)


def followup_review_no_lab_ok() -> dict:
    """Follow-up result for no-lab courses: practical items marked not applicable."""
    from apps.cdp_builder.ai_review_followup_schema import validate_followup_review_v1

    d = {
        "schema_version": "cdp_ai_followup_review_v1",
        "review_summary": "Earlier practical concerns no longer apply for this course type.",
        "improvement_percent": 90,
        "suggestions_addressed": [
            {
                "area": "practical_weekly_plan",
                "original_issue": "Practical weekly distribution was missing.",
                "status": "no_longer_applicable",
                "evidence": "This course type has no lab/practical component.",
                "notes": "",
            }
        ],
        "remaining_suggestions": [
            {
                "area": "assessment_plan",
                "issue": "Midterm CLO mapping still vague.",
                "suggested_fix": "Name assessed CLOs explicitly.",
            }
        ],
        "strengths": ["Theory weekly plan is clearer."],
        "guidance": "Tighten midterm CLO mapping before submission.",
    }
    return validate_followup_review_v1(d)


def openai_json_side_effect_for_followup_no_lab():
    def _side_effect(messages, **kwargs):
        return followup_review_no_lab_ok(), "gpt-test-followup-nolab"

    return _side_effect


def openai_json_side_effect_for_followup(*, improvement_percent: int = 80):
    def _side_effect(messages, **kwargs):
        return followup_review_ok(improvement_percent=improvement_percent), "gpt-test-followup"

    return _side_effect


def openai_json_side_effect_for_owner(*, theory_rows: int | None = None, practical_rows: int | None = None):
    """Return call_openai_chat_json side_effect for OWNER_REVIEW (5 calls)."""

    def _side_effect(messages, **kwargs):
        user = json.loads(messages[1]["content"])
        stage = user.get("review_stage")
        n_theory = theory_rows if theory_rows is not None else len(user.get("weekly_theory_rows") or [])
        n_practical = practical_rows if practical_rows is not None else len(user.get("weekly_practical_rows") or [])
        if stage == "theory_row_evidence":
            return theory_evidence_ok(row_count=n_theory), "gpt-cdp-v3"
        if stage == "practical_row_evidence":
            return practical_evidence_ok(row_count=n_practical), "gpt-cdp-v3"
        if stage == "assessment_alignment":
            return assessment_alignment_ok(), "gpt-cdp-v3"
        if stage == "resource_suitability":
            return resource_suitability_ok(), "gpt-cdp-v3"
        if stage == "creator_synthesis":
            return creator_review_v3_ok(), "gpt-cdp-v3"
        raise AssertionError(f"Unexpected review_stage: {stage}")

    return _side_effect


def openai_json_side_effect_for_approval(*, theory_rows: int | None = None, practical_rows: int | None = None):
    """Return call_openai_chat_json side_effect for APPROVAL_REVIEW (5 calls)."""

    def _side_effect(messages, **kwargs):
        user = json.loads(messages[1]["content"])
        stage = user.get("review_stage")
        n_theory = theory_rows if theory_rows is not None else len(user.get("weekly_theory_rows") or [])
        n_practical = practical_rows if practical_rows is not None else len(user.get("weekly_practical_rows") or [])
        if stage == "theory_row_evidence":
            return theory_evidence_ok(row_count=n_theory), "gpt-cdp-v3"
        if stage == "practical_row_evidence":
            return practical_evidence_ok(row_count=n_practical), "gpt-cdp-v3"
        if stage == "assessment_alignment":
            return assessment_alignment_ok(), "gpt-cdp-v3"
        if stage == "resource_suitability":
            return resource_suitability_ok(), "gpt-cdp-v3"
        if stage == "approver_synthesis":
            return approver_review_v3_ok(), "gpt-cdp-v3"
        raise AssertionError(f"Unexpected review_stage: {stage}")

    return _side_effect
