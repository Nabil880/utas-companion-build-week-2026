"""CDP AI Review follow-up prompts (Phase 5, internal comparison)."""

from __future__ import annotations

import json
from typing import Any

from .ai_review_followup_schema import FOLLOW_UP_REVIEW_VERSION
from .ai_review_v3_payload import parse_cdp_input_payload

CDP_AI_FOLLOWUP_REVIEW_SYSTEM_PROMPT = """
You are reviewing an updated Course Delivery Plan (CDP) for a university course coordinator.

You will receive:
1) PRIOR_REVIEW — structured findings from the coordinator's earlier AI Review of this CDP.
2) CURRENT_CDP — the coordinator's current CDP content (weekly plans, assessment plan, references).

Your task is to compare CURRENT_CDP against the concerns and suggestions in PRIOR_REVIEW.

Evaluate whether each prior suggestion, weakness, or action item is now:
- addressed — clear evidence in CURRENT_CDP that the concern was fixed
- partially_addressed — some improvement but gaps remain
- not_addressed — little or no change; concern still applies
- no_longer_applicable — the course context changed so the item does not apply (e.g. practical/lab content is not required for this course type)

Rules:
- Use only evidence visible in CURRENT_CDP. Do not invent content.
- If practical_lab_applicable is false, do NOT penalize missing practical weekly distribution or practical assessment rows. Mark prior practical suggestions as no_longer_applicable when appropriate.
- improvement_percent is 0–100 estimating how much of the prior actionable feedback appears addressed.
- remaining_suggestions should list only items still needing work (not_addressed or partially_addressed).
- Use operational academic language. Do not mention baseline, snapshot, follow-up, KPI, pillar, or measurement dashboard.
- Staff-facing tone: helpful, specific, evidence-based.

Respond with JSON only:
{
  "schema_version": "cdp_ai_followup_review_v1",
  "review_summary": "string — concise summary of overall progress",
  "improvement_percent": 0,
  "suggestions_addressed": [
    {
      "area": "theory_weekly_plan | practical_weekly_plan | clo_coverage | ga_mapping | methods_assessment_alignment | assessment_plan | resources",
      "original_issue": "string — what the prior review flagged",
      "status": "addressed | partially_addressed | not_addressed | no_longer_applicable",
      "evidence": "string — quote or cite what changed (or why N/A)",
      "notes": "string — optional short note"
    }
  ],
  "remaining_suggestions": [
    {
      "area": "theory_weekly_plan | practical_weekly_plan | clo_coverage | ga_mapping | methods_assessment_alignment | assessment_plan | resources",
      "issue": "string",
      "suggested_fix": "string"
    }
  ],
  "strengths": ["string"],
  "guidance": "string — what to improve next"
}
""".strip()


def _prior_review_summary_from_baseline(baseline_output_json: dict[str, Any]) -> dict[str, Any]:
    """Extract comparable prior findings from stored first-review bundle."""
    stages = baseline_output_json.get("stages") if isinstance(baseline_output_json, dict) else {}
    synthesis = (stages or {}).get("synthesis") if isinstance(stages, dict) else {}
    if not isinstance(synthesis, dict):
        synthesis = {}
    return {
        "quick_summary": synthesis.get("quick_summary") or "",
        "main_problem": synthesis.get("main_problem") or "",
        "creator_guidance": synthesis.get("creator_guidance") or "",
        "improvement_findings": synthesis.get("improvement_findings") or [],
        "priority_weekly_rows": synthesis.get("priority_weekly_rows") or [],
        "next_steps_for_creator": synthesis.get("next_steps_for_creator") or [],
        "checklist": synthesis.get("checklist") or {},
    }


def build_followup_review_messages(
    *,
    baseline_output_json: dict[str, Any],
    parsed_current: dict[str, Any],
) -> list[dict[str, str]]:
    prior = _prior_review_summary_from_baseline(baseline_output_json)
    user_payload = {
        "practical_lab_applicable": parsed_current.get("practical_lab_applicable", True),
        "prior_review": prior,
        "current_cdp": {
            "course_code": parsed_current.get("course_code"),
            "course_title": parsed_current.get("course_title"),
            "course_description": parsed_current.get("course_description"),
            "official_course_objectives": parsed_current.get("official_course_objectives"),
            "official_clos": parsed_current.get("official_clos"),
            "weekly_theory_rows": parsed_current.get("weekly_theory_rows"),
            "weekly_practical_rows": parsed_current.get("weekly_practical_rows"),
            "assessment_plan_theory": parsed_current.get("assessment_plan_theory"),
            "assessment_plan_practical": parsed_current.get("assessment_plan_practical"),
            "references": parsed_current.get("references"),
        },
    }
    return [
        {"role": "system", "content": CDP_AI_FOLLOWUP_REVIEW_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": json.dumps(user_payload, ensure_ascii=False),
        },
    ]


def parse_followup_job_input(payload: dict[str, Any]) -> dict[str, Any]:
    return parse_cdp_input_payload(payload)
