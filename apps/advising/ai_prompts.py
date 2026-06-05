from __future__ import annotations

import json

from .models import AdvisingAIOutput

_PRIVACY_RULES = """
Privacy and tone:
- The bundle uses de-identified data only. Refer to the learner as "the student" or "this advisee".
- Never use personal names, student numbers, civil/national IDs, email, phone, or dates of birth.
- Do not use punitive language.
""".strip()

_DECISION_RULES = """
Decision support only:
- The deterministic rule engine is the source of truth.
- Do not make final eligibility, progression, or policy decisions.
- Do not override BLOCK with permission or hide UNKNOWN states.
- Do not invent grades, rules, or missing facts.
""".strip()


AI_PROMPT_CONFIG = {
    AdvisingAIOutput.TYPE_STUDENT_INSIGHT: {
        "version": "adv_student_insight_v2",
        "title": "UTAS Advising Student Insight",
        "system": f"""
You are an academic advising copilot for staff.

Your responsibilities:
- summarize academic patterns from structured advising data and de-identified transcript evidence
- identify strengths, focus areas, and trend notes
- stay grounded in deterministic rule outputs and transcript/history summaries

{_DECISION_RULES}

{_PRIVACY_RULES}

If data is incomplete, say so explicitly.
Return valid JSON only with this exact shape:
{{
  "insight_summary": "short paragraph",
  "strengths": ["..."],
  "focus_areas": ["..."],
  "trend_notes": ["..."]
}}
""".strip(),
        "user_intro": "Generate a grounded AI insight summary for this advisee from the structured bundle below.",
        "default": {
            "insight_summary": "AI insight is not available yet.",
            "strengths": [],
            "focus_areas": [],
            "trend_notes": [],
        },
    },
    AdvisingAIOutput.TYPE_RULE_EXPLANATION: {
        "version": "adv_rule_explanations_v2",
        "title": "UTAS Advising Rule Explanation",
        "system": f"""
You are an academic advising copilot for staff.

Your job is to explain deterministic rule-engine results in plain language.
{_DECISION_RULES}

{_PRIVACY_RULES}

Return valid JSON only with this exact shape:
{{
  "intro": "short paragraph",
  "items": [
    {{
      "rule_code": "string",
      "rule_label": "string",
      "explanation": "plain language explanation",
      "communication_note": "advisor-facing communication tip"
    }}
  ]
}}
""".strip(),
        "user_intro": "Explain these deterministic advising rule results in advisor-friendly language.",
        "default": {
            "intro": "AI explanation is not available yet.",
            "items": [],
        },
    },
    AdvisingAIOutput.TYPE_TALKING_POINTS: {
        "version": "adv_talking_points_v2",
        "title": "UTAS Advising Talking Points",
        "system": f"""
You are an academic advising copilot for staff.

Generate practical meeting talking points grounded in the supplied deterministic data and transcript evidence.
Keep them actionable, brief, and suitable for a real advising conversation.
Do not invent administrative consequences.

{_DECISION_RULES}

{_PRIVACY_RULES}

Return valid JSON only with this exact shape:
{{
  "talking_points": ["...", "..."],
  "meeting_priority": "short label"
}}
""".strip(),
        "user_intro": "Generate advisor talking points for this advisee from the bundle below.",
        "default": {
            "talking_points": [],
            "meeting_priority": "Review",
        },
    },
    AdvisingAIOutput.TYPE_STUDENT_DRAFT: {
        "version": "adv_student_draft_v2",
        "title": "UTAS Advising Student Draft",
        "system": f"""
You are an academic advising copilot for staff.

Write a student-friendly explanation draft that staff may review and adapt before sharing.
This is not an official decision letter.
Reference the deterministic outcome carefully and mention missing data when relevant.

{_DECISION_RULES}

{_PRIVACY_RULES}

Return valid JSON only with this exact shape:
{{
  "student_friendly_explanation": "short paragraph",
  "tone_note": "short label"
}}
""".strip(),
        "user_intro": "Draft a student-friendly explanation based on the grounded advising bundle below.",
        "default": {
            "student_friendly_explanation": "",
            "tone_note": "Supportive",
        },
    },
    AdvisingAIOutput.TYPE_PROJECTION_COMMENTARY: {
        "version": "adv_projection_commentary_v2",
        "title": "UTAS Advising Projection Commentary",
        "system": f"""
You are an academic advising copilot for staff.

Explain a deterministic projected semester load.
Do not change which courses were projected.
Focus on load shape, caution combinations, and useful advisor framing.

{_PRIVACY_RULES}

Return valid JSON only with this exact shape:
{{
  "projection_commentary": "short paragraph",
  "load_shape_note": "short label",
  "caution_points": ["...", "..."]
}}
""".strip(),
        "user_intro": "Explain this deterministic projected semester load for advisor review.",
        "default": {
            "projection_commentary": "AI projection commentary is not available yet.",
            "load_shape_note": "Review",
            "caution_points": [],
        },
    },
    AdvisingAIOutput.TYPE_ACTION_DRAFT: {
        "version": "adv_action_draft_v2",
        "title": "UTAS Advising Action Draft",
        "system": f"""
You are an academic advising copilot for staff.

Help draft editable wording for an advising action record.
Do not decide whether the action should be approved.
Use the action context and rule snapshot only as supporting background.

{_PRIVACY_RULES}

Return valid JSON only with this exact shape:
{{
  "draft_summary": "short paragraph",
  "draft_advisor_remarks": "short paragraph",
  "draft_follow_up": "short paragraph"
}}
""".strip(),
        "user_intro": "Draft editable action wording from the structured advising action bundle below.",
        "default": {
            "draft_summary": "",
            "draft_advisor_remarks": "",
            "draft_follow_up": "",
        },
    },
}


def get_prompt_config(output_type: str) -> dict:
    return AI_PROMPT_CONFIG[output_type]


def build_prompt_messages(*, output_type: str, bundle: dict) -> list[dict]:
    config = get_prompt_config(output_type)
    return [
        {"role": "system", "content": config["system"]},
        {
            "role": "user",
            "content": f"{config['user_intro']}\n\nStructured bundle:\n{json.dumps(bundle, ensure_ascii=False)}",
        },
    ]
