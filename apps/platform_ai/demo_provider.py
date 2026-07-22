"""Deterministic, network-free AI responses for the Build Week judging mode."""

from __future__ import annotations

import json
from typing import Any


DEMO_MODEL = "utas-companion-build-week-demo-v1"

_PC_CRITERIA = (
    "coverage_vs_outcomes",
    "updated_vs_previous",
    "innovative_methods",
    "logical_sequence",
)
_CC_CRITERIA = (
    "template_utilized",
    "outcomes_per_chapter",
    "numbering_structure",
    "linguistic_clarity",
    "organization",
    "captions_present",
    "proper_citation",
    "relevant_references",
)


def _message_payload(messages: list[dict[str, str]]) -> dict[str, Any]:
    for message in reversed(messages or []):
        content = str(message.get("content") or "").strip()
        if not content:
            continue
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            start = content.find("{")
            end = content.rfind("}")
            if start < 0 or end <= start:
                continue
            try:
                parsed = json.loads(content[start : end + 1])
            except json.JSONDecodeError:
                continue
        if isinstance(parsed, dict):
            return parsed
    return {}


def _theory_row(row: dict[str, Any], index: int) -> dict[str, Any]:
    return {
        "row_index": index,
        "week_no": str(row.get("week_no") or index + 1),
        "topic": str(row.get("topic") or f"Theory topic {index + 1}"),
        "claimed_clos": str(row.get("clos_covered") or "CLO1"),
        "claimed_gas": str(row.get("gas_covered") or "GA1"),
        "clo_alignment": "adequate",
        "ga_alignment": "adequate",
        "methods_evidence": "adequate",
        "assessment_evidence": "adequate",
        "overclaim_risk": "low",
        "row_verdict": "acceptable",
        "specific_issue": "Demonstration review found a minor opportunity to name the formative check.",
        "required_improvement": "Name one observable learning check for this week.",
        "evidence_reasoning": "The topic, method, CLO and assessment fields provide connected evidence.",
    }


def _practical_row(row: dict[str, Any], index: int) -> dict[str, Any]:
    return {
        "row_index": index,
        "week_no": str(row.get("week_no") or index + 1),
        "topic": str(row.get("topic") or f"Practical activity {index + 1}"),
        "claimed_clos": str(row.get("clos_covered") or "CLO1"),
        "claimed_gas": str(row.get("gas_covered") or "GA2"),
        "hands_on_activity_evidence": "adequate",
        "clo_alignment": "adequate",
        "ga_alignment": "adequate",
        "assessment_evidence": "adequate",
        "theory_practical_connection": "adequate",
        "overclaim_risk": "low",
        "row_verdict": "acceptable",
        "specific_issue": "The practical deliverable could be stated more explicitly.",
        "required_improvement": "Name the submitted lab evidence or checkpoint.",
        "evidence_reasoning": "The practical activity is connected to the weekly theory and a stated CLO.",
    }


def _cdp_response(payload: dict[str, Any], purpose: str) -> dict[str, Any]:
    if "followup" in purpose:
        return {
            "schema_version": "cdp_ai_followup_review_v1",
            "review_summary": "Demonstration follow-up: the main evidence links are clearer than in the baseline.",
            "improvement_percent": 85,
            "suggestions_addressed": [
                {
                    "area": "methods_assessment_alignment",
                    "original_issue": "Weekly formative checks used broad labels.",
                    "status": "addressed",
                    "evidence": "Revised rows name quizzes and practical checkpoints.",
                    "notes": "Deterministic demonstration comparison.",
                }
            ],
            "remaining_suggestions": [],
            "strengths": ["Weekly evidence is now easier for a human reviewer to trace."],
            "guidance": "Keep the named checks current when delivery changes.",
        }
    stage = str(payload.get("review_stage") or "")
    theory_rows = payload.get("weekly_theory_rows") or payload.get("weekly_theory") or []
    practical_rows = payload.get("weekly_practical_rows") or payload.get("weekly_practical") or []
    if stage == "theory_row_evidence" or purpose.endswith("_theory_rows"):
        return {
            "schema_version": "cdp_ai_theory_row_evidence_v1",
            "overall_theory_judgement": "Demonstration review: theory rows are coherent and mostly well evidenced.",
            "row_reviews": [_theory_row(row, i) for i, row in enumerate(theory_rows)],
            "theory_priority_rows": [],
        }
    if stage == "practical_row_evidence" or purpose.endswith("_practical_rows"):
        return {
            "schema_version": "cdp_ai_practical_row_evidence_v1",
            "overall_practical_judgement": "Demonstration review: practical work is connected to course outcomes.",
            "row_reviews": [_practical_row(row, i) for i, row in enumerate(practical_rows)],
            "practical_priority_rows": [],
        }
    if stage == "assessment_alignment" or purpose.endswith("_assessment_alignment"):
        return {
            "schema_version": "cdp_ai_assessment_alignment_v1",
            "overall_assessment_judgement": "Demonstration review: the assessment plan samples the stated outcomes.",
            "assessment_plan_findings": [],
            "weekly_assessment_gaps": [],
            "clo_assessment_coverage": [],
            "assessment_priority_actions": [
                "Retain explicit CLO labels when assessment details are revised."
            ],
        }
    if stage == "resource_suitability" or purpose.endswith("_resources"):
        return {
            "schema_version": "cdp_ai_resource_suitability_v1",
            "overall_resource_judgement": "Demonstration review: the listed resources support the planned delivery.",
            "resource_fit": "adequate",
            "resource_findings": [],
            "topics_with_resource_gaps": [],
            "resource_priority_actions": ["Confirm editions and access links before the first teaching week."],
        }
    if stage == "approver_synthesis" or purpose.endswith("_approver_synthesis"):
        return {
            "schema_version": "cdp_ai_approver_review_v3",
            "quick_summary": "Demonstration output: the plan is suitable for approval with minor documentation notes.",
            "approval_recommendation": "APPROVE_WITH_MINOR_NOTES",
            "approval_risk_level": "low",
            "decision_rationale": "Weekly delivery, outcomes, assessments and resources provide a traceable evidence chain.",
            "critical_findings": [],
            "important_findings": [
                {
                    "area": "methods_assessment_alignment",
                    "issue": "Some weekly checks could be named more precisely.",
                    "evidence": "The demonstration rows use general quiz and lab-check labels.",
                    "suggested_fix": "Retain a named formative check in each revised weekly row.",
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
            "final_decision_note": "This is deterministic demonstration guidance; the Program Coordinator remains accountable.",
        }
    return {
        "schema_version": "cdp_ai_creator_review_v3",
        "quick_summary": "Demonstration output: the CDP is coherent, with small opportunities to sharpen weekly evidence.",
        "improvement_priority": "medium",
        "creator_guidance": "Keep each weekly method, activity and assessment explicitly connected to the stated CLO.",
        "main_problem": "A few formative checks use broad labels rather than observable evidence.",
        "strengths": [
            "Theory and practical delivery follow a visible progression.",
            "Assessment components are connected to course outcomes.",
        ],
        "priority_weekly_rows": [],
        "improvement_findings": [
            {
                "area": "methods_assessment_alignment",
                "issue": "Some formative checks could be more specific.",
                "why_it_matters": "Specific evidence makes human review and follow-up easier.",
                "suggested_fix": "Name the quiz, lab checkpoint or submitted artefact.",
                "severity": "important",
            }
        ],
        "checklist": {
            "theory_weekly_plan_coherence": "pass",
            "practical_weekly_plan_coherence": "pass",
            "clo_coverage_clarity": "pass",
            "ga_mapping_realism": "pass",
            "methods_activities_assessment_alignment": "partial",
            "assessment_plan_consistency": "pass",
            "reference_resource_suitability": "pass",
        },
        "next_steps_for_creator": ["Name one observable formative check in each revised weekly row."],
        "final_note": "This deterministic demonstration output is advisory and requires human confirmation.",
    }


def _course_audit_final(schema_version: str) -> dict[str, Any]:
    return {
        "schema_version": schema_version,
        "overall_summary": "Demonstration audit: the four material sets are usable, with minor citation improvements recommended.",
        "pc_notes": "Coverage and sequence are suitable for Program Coordinator review.",
        "cc_notes": "Template use and organization are visible in the fictional materials.",
        "severity": "medium",
        "action_items": ["Add a reference note to the current laboratory material."],
        "pc_review": {
            criterion: {
                "rating": "meet",
                "remarks": f"Demonstration checklist result for {criterion.replace('_', ' ')}.",
                "evidence": "Build Week fictional current and previous theory/lab material files.",
            }
            for criterion in _PC_CRITERIA
        },
        "cc_review": {
            criterion: {
                "answer": "yes",
                "remarks": f"Demonstration checklist result for {criterion.replace('_', ' ')}.",
                "evidence": "Build Week fictional material heading and content structure.",
            }
            for criterion in _CC_CRITERIA
        },
    }


def _course_audit_response(purpose: str) -> dict[str, Any]:
    if "stage_chunk_map" in purpose:
        return {
            "schema_version": "course_audit_chunk_evidence_map_v1",
            "reviewed_chunks": ["THEORY_CURRENT|demo-theory-current.txt|0"],
            "material_topics_detected": ["data modelling", "SQL", "networked data systems"],
            "matched_cdp_rows": [],
            "practical_evidence_detected": "yes",
            "assessment_evidence_detected": "partial",
            "cdps_topics_not_found_in_this_batch": [],
            "concerns_for_pc_checklist": ["Confirm the current lab reference note."],
            "concerns_for_cc_checklist": [],
            "limitations": ["Deterministic demonstration output; no external model was called."],
        }
    if "stage_1_material_overview" in purpose:
        return {
            "schema_version": "course_audit_material_overview_v1",
            "topic_sketch": ["data modelling", "SQL", "intelligent data systems"],
            "week_guesses": [],
            "coverage_notes": ["Current and previous theory/lab material sets are present."],
            "limitations": ["Demonstration material only."],
            "confidence": "medium",
        }
    if "stage_2_cdp_alignment" in purpose:
        return {
            "schema_version": "course_audit_cdp_alignment_v1",
            "theory_rows": [],
            "practical_rows": [],
            "clo_ga_alignment": [],
            "missing_or_weak_evidence": [],
            "refs": ["Build Week fictional material set"],
        }
    if "stage_final_review" in purpose:
        return _course_audit_final("course_audit_final_review_v2")
    return _course_audit_final("course_audit_direct_review_v1")


def _advising_response(purpose: str) -> dict[str, Any]:
    if purpose.endswith("student_insight"):
        return {
            "insight_summary": "Demonstration analysis: review recent GPA movement, failed attempts and current registration before agreeing the next study plan.",
            "strengths": ["The student has completed several foundational courses."],
            "focus_areas": ["Confirm a manageable load and address repeated or failed courses first."],
            "trend_notes": ["The fictional record is designed to demonstrate risk-sensitive advising."],
        }
    if purpose.endswith("rule_explanation"):
        return {
            "intro": "Demonstration explanation of the rules visible in this fictional advising record.",
            "items": [],
        }
    if purpose.endswith("talking_points"):
        return {
            "talking_points": [
                "Review the latest GPA trend and agree which course should receive the earliest support.",
                "Confirm the proposed load is realistic before finalising the advising action.",
            ],
            "meeting_priority": "Priority review",
        }
    if purpose.endswith("student_draft"):
        return {
            "student_friendly_explanation": "This fictional demonstration draft explains the next academic steps in supportive language and must be reviewed by the advisor before use.",
            "tone_note": "Supportive and accountable",
        }
    if purpose.endswith("projection_commentary"):
        return {
            "projection_commentary": "Demonstration projection commentary: balance prerequisite recovery with a sustainable semester load.",
            "load_shape_note": "Review load balance",
            "caution_points": ["Do not treat this advisory projection as registrar approval."],
        }
    return {
        "draft_summary": "Demonstration action draft for advisor review.",
        "draft_advisor_remarks": "Discuss the evidence, agree a realistic load and record the follow-up date.",
        "draft_follow_up": "Review progress after the first assessment checkpoint.",
    }


def call_demo_chat_json(
    messages: list[dict[str, str]],
    *,
    purpose: str,
    **_: Any,
) -> tuple[dict[str, Any], str]:
    """Return a schema-shaped response without reading credentials or using the network."""
    normalized = str(purpose or "").strip().lower()
    payload = _message_payload(messages)
    if normalized.startswith("cdp_builder_"):
        data = _cdp_response(payload, normalized)
    elif normalized.startswith("advising_"):
        data = _advising_response(normalized)
    elif normalized.startswith("course_audit_"):
        data = _course_audit_response(normalized)
    else:
        data = {
            "demo_output": True,
            "summary": "Deterministic UTAS Companion demonstration output.",
            "purpose": normalized,
        }
    return data, DEMO_MODEL


def call_demo_chat_text(*, purpose: str, **_: Any) -> tuple[str, str]:
    return (
        f"Deterministic UTAS Companion demonstration output for {purpose}; human review remains required.",
        DEMO_MODEL,
    )


def observatory_demo_response(purpose: str) -> tuple[dict[str, Any], str]:
    if purpose == "observatory_synthesis":
        return (
            {
                "overall_interpretation": "Demonstration evidence is strongest in teaching workflows and intentionally incomplete in research measurement.",
                "strongest_pillar": "teaching_learning",
                "weakest_pillar": "research_knowledge",
                "biggest_bottleneck": "Dedicated research outcome evidence is not yet instrumented.",
                "leadership_priorities": ["Preserve human approval while improving evidence coverage."],
                "short_term_actions": ["Review the fictional teaching and advising signals."],
                "medium_term_actions": ["Add dedicated research and employability evidence sources."],
                "evidence_gaps": ["Research outputs and graduate placement data are intentionally under-evidenced."],
                "risk_level": "medium",
                "confidence_level": "medium",
                "coverage_warning": "Build Week fictional demonstration data only; not institutional performance.",
            },
            DEMO_MODEL,
        )
    pillar = purpose.split(":", 1)[-1]
    return (
        {
            "executive_summary": f"Demonstration interpretation for {pillar.replace('_', ' ')}; not actual UTAS performance.",
            "strengths": ["Connected fictional evidence is visible in the seeded workflows."],
            "weak_areas": ["Coverage is intentionally limited to demonstrate evidence gaps."],
            "bottlenecks": ["Some strategic outcomes still require dedicated source modules."],
            "evidence_gaps": ["No claim should be treated as institution-wide evidence."],
            "recommended_actions": ["Validate source records with accountable human owners."],
            "risk_level": "medium" if pillar == "research_knowledge" else "low",
            "confidence_level": "low" if pillar == "research_knowledge" else "medium",
            "source_metrics_used": ["Build Week fictional metric snapshot"],
            "limitations": ["Deterministic demonstration output; no external OpenAI request was made."],
        },
        DEMO_MODEL,
    )
