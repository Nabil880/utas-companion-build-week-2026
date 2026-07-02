"""
CDP AI Review v3 — presentation payloads for status JSON / UI (Phase AI-5B).

Read-only helpers; does not validate or call AI.
"""

from __future__ import annotations

import re
from typing import Any

from .ai_review_v2_schema import CREATOR_CHECKLIST_KEYS, APPROVER_CHECKLIST_KEYS
from .ai_review_v3_schema import (
    APPROVER_REVIEW_V3_VERSION,
    BUNDLE_VERSION,
    CREATOR_REVIEW_V3_VERSION,
)
from .ai_review_followup_schema import FOLLOW_UP_BUNDLE_VERSION, FOLLOW_UP_REVIEW_VERSION
from .models import CDPAIReviewJob

DISPLAY_FORMAT_LEGACY = "legacy_text"
DISPLAY_FORMAT_CREATOR_V3 = "creator_v3"
DISPLAY_FORMAT_APPROVER_V3 = "approver_v3"
DISPLAY_FORMAT_FOLLOWUP_V1 = "followup_v1"

# Stable staff-facing labels for checklist keys (creator + approver).
_CHECKLIST_KEY_LABELS: dict[str, str] = {
    "theory_weekly_plan_coherence": "Theory weekly plan coherence",
    "practical_weekly_plan_coherence": "Practical weekly plan coherence",
    "clo_coverage_clarity": "CLO coverage clarity",
    "clo_coverage_sufficiency": "CLO coverage sufficiency",
    "ga_mapping_realism": "GA mapping realism",
    "ga_realism": "GA realism",
    "methods_activities_assessment_alignment": "Methods, activities & assessment alignment",
    "assessment_plan_consistency": "Assessment plan consistency",
    "reference_resource_suitability": "References & resource suitability",
}

_ACRONYM_TOKENS = frozenset({"clo", "ga", "pc", "cdp", "utas"})

_APPROVAL_RECOMMENDATION_LABELS: dict[str, str] = {
    "APPROVE": "Approve",
    "APPROVE_WITH_MINOR_NOTES": "Approve with minor notes",
    "RETURN_FOR_REVISION": "Return for revision",
}


def checklist_key_to_label(key: str) -> str:
    """Human-readable checklist label with correct CLO / GA / PC capitalization."""
    k = (key or "").strip()
    if not k:
        return ""
    if k in _CHECKLIST_KEY_LABELS:
        return _CHECKLIST_KEY_LABELS[k]
    parts = [p for p in k.split("_") if p]
    words: list[str] = []
    for part in parts:
        low = part.lower()
        if low in _ACRONYM_TOKENS:
            words.append(low.upper())
        else:
            words.append(part.capitalize())
    return re.sub(r"\s+", " ", " ".join(words)).strip()


def approval_recommendation_to_label(recommendation: str) -> str:
    rec = (recommendation or "").strip().upper()
    if rec in _APPROVAL_RECOMMENDATION_LABELS:
        return _APPROVAL_RECOMMENDATION_LABELS[rec]
    return rec.replace("_", " ").strip().title() if rec else ""


def synthesis_area_to_label(area: str) -> str:
    mapping = {
        "theory_weekly_plan": "Theory weekly plan",
        "practical_weekly_plan": "Practical weekly plan",
        "clo_coverage": "CLO coverage",
        "ga_mapping": "GA mapping",
        "methods_assessment_alignment": "Methods & assessment alignment",
        "assessment_plan": "Assessment plan",
        "resources": "References & resources",
    }
    return mapping.get(area, checklist_key_to_label(area))


def _priority_badge_class(priority: str) -> str:
    p = (priority or "").strip().lower()
    if p == "high":
        return "cdp-ai-badge cdp-ai-badge--danger"
    if p == "medium":
        return "cdp-ai-badge cdp-ai-badge--warning"
    return "cdp-ai-badge cdp-ai-badge--neutral"


def _risk_badge_class(risk: str) -> str:
    r = (risk or "").strip().lower()
    if r == "high":
        return "cdp-ai-badge cdp-ai-badge--danger"
    if r == "medium":
        return "cdp-ai-badge cdp-ai-badge--warning"
    return "cdp-ai-badge cdp-ai-badge--success"


def _recommendation_badge_class(rec: str) -> str:
    r = (rec or "").strip().upper()
    if r == "APPROVE":
        return "cdp-ai-badge cdp-ai-badge--success"
    if r == "APPROVE_WITH_MINOR_NOTES":
        return "cdp-ai-badge cdp-ai-badge--info"
    if r == "RETURN_FOR_REVISION":
        return "cdp-ai-badge cdp-ai-badge--danger"
    return "cdp-ai-badge cdp-ai-badge--neutral"


def _checklist_status_class(value: str) -> str:
    v = (value or "").strip().lower()
    if v == "pass":
        return "cdp-ai-checklist__item cdp-ai-checklist__item--pass"
    if v == "partial":
        return "cdp-ai-checklist__item cdp-ai-checklist__item--partial"
    if v == "fail":
        return "cdp-ai-checklist__item cdp-ai-checklist__item--fail"
    return "cdp-ai-checklist__item"


def _severity_class(severity: str) -> str:
    if (severity or "").strip().lower() == "important":
        return "cdp-ai-finding cdp-ai-finding--important"
    return "cdp-ai-finding cdp-ai-finding--improvement"


def _finding_block_class(kind: str) -> str:
    if kind == "critical":
        return "cdp-ai-finding cdp-ai-finding--critical"
    if kind == "important":
        return "cdp-ai-finding cdp-ai-finding--important"
    return "cdp-ai-finding cdp-ai-finding--enhancement"


def _weekly_section_label(section: str) -> str:
    s = (section or "").strip().lower()
    if s == "practical":
        return "Practical"
    if s == "theory":
        return "Theory"
    if s == "assessment":
        return "Assessment plan"
    if s == "resources":
        return "References & resources"
    if s == "general":
        return "General"
    return synthesis_area_to_label(s) if s else "Theory"


def _extract_synthesis(output_json: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(output_json, dict):
        return None
    if output_json.get("schema_version") == BUNDLE_VERSION:
        stages = output_json.get("stages")
        if isinstance(stages, dict) and isinstance(stages.get("synthesis"), dict):
            return stages["synthesis"]
        return None
    if output_json.get("schema_version") in (
        CREATOR_REVIEW_V3_VERSION,
        APPROVER_REVIEW_V3_VERSION,
        "cdp_ai_creator_review_v2",
        "cdp_ai_approver_review_v2",
    ):
        return output_json
    return None


def build_creator_display_payload(synthesis: dict[str, Any]) -> dict[str, Any]:
    checklist_raw = synthesis.get("checklist") if isinstance(synthesis.get("checklist"), dict) else {}
    checklist = []
    for key in CREATOR_CHECKLIST_KEYS:
        val = str(checklist_raw.get(key, "") or "")
        checklist.append(
            {
                "key": key,
                "label": checklist_key_to_label(key),
                "value": val,
                "status_class": _checklist_status_class(val),
            }
        )
    priority_rows = []
    for row in synthesis.get("priority_weekly_rows") or []:
        if not isinstance(row, dict):
            continue
        sec = str(row.get("section") or "theory")
        priority_rows.append(
            {
                "section": sec,
                "section_label": _weekly_section_label(sec),
                "week_no": str(row.get("week_no") or ""),
                "topic": str(row.get("topic") or ""),
                "problem": str(row.get("problem") or ""),
                "suggested_fix": str(row.get("suggested_fix") or ""),
            }
        )
    findings = []
    for row in synthesis.get("improvement_findings") or []:
        if not isinstance(row, dict):
            continue
        area = str(row.get("area") or "")
        findings.append(
            {
                "area": area,
                "area_label": synthesis_area_to_label(area),
                "issue": str(row.get("issue") or ""),
                "why_it_matters": str(row.get("why_it_matters") or ""),
                "suggested_fix": str(row.get("suggested_fix") or ""),
                "severity": str(row.get("severity") or ""),
                "item_class": _severity_class(str(row.get("severity") or "")),
            }
        )
    ip = str(synthesis.get("improvement_priority") or "low")
    main_problem = str(synthesis.get("main_problem") or "").strip()
    return {
        "format": DISPLAY_FORMAT_CREATOR_V3,
        "quick_summary": str(synthesis.get("quick_summary") or ""),
        "improvement_priority": ip,
        "priority_badge_class": _priority_badge_class(ip),
        "main_problem": main_problem,
        "has_main_problem": bool(main_problem),
        "creator_guidance": str(synthesis.get("creator_guidance") or ""),
        "strengths": [str(s) for s in (synthesis.get("strengths") or []) if isinstance(s, str) and s.strip()],
        "priority_weekly_rows": priority_rows,
        "improvement_findings": findings,
        "checklist": checklist,
        "next_steps": [
            str(s) for s in (synthesis.get("next_steps_for_creator") or []) if isinstance(s, str) and s.strip()
        ],
        "final_note": str(synthesis.get("final_note") or ""),
    }


def build_approver_display_payload(synthesis: dict[str, Any]) -> dict[str, Any]:
    checklist_raw = synthesis.get("checklist") if isinstance(synthesis.get("checklist"), dict) else {}
    checklist = []
    for key in APPROVER_CHECKLIST_KEYS:
        val = str(checklist_raw.get(key, "") or "")
        checklist.append(
            {
                "key": key,
                "label": checklist_key_to_label(key),
                "value": val,
                "status_class": _checklist_status_class(val),
            }
        )

    def _map_findings(items: Any, *, kind: str) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for row in items or []:
            if not isinstance(row, dict):
                continue
            area = str(row.get("area") or "")
            base = {
                "area": area,
                "area_label": synthesis_area_to_label(area),
                "issue": str(row.get("issue") or ""),
                "item_class": _finding_block_class(kind),
            }
            if kind == "critical":
                base["evidence"] = str(row.get("evidence") or "")
                base["required_fix"] = str(row.get("required_fix") or "")
            elif kind == "important":
                base["evidence"] = str(row.get("evidence") or "")
                base["suggested_fix"] = str(row.get("suggested_fix") or "")
            else:
                base["optional_improvement"] = str(row.get("optional_improvement") or "")
            out.append(base)
        return out

    priority_rows = []
    for row in synthesis.get("priority_rows_for_pc_attention") or []:
        if not isinstance(row, dict):
            continue
        sec = str(row.get("section") or "theory")
        priority_rows.append(
            {
                "section": sec,
                "section_label": _weekly_section_label(sec),
                "week_no": str(row.get("week_no") or ""),
                "topic": str(row.get("topic") or ""),
                "reason": str(row.get("reason") or ""),
                "required_fix": str(row.get("required_fix") or ""),
            }
        )

    rec = str(synthesis.get("approval_recommendation") or "")
    risk = str(synthesis.get("approval_risk_level") or "")
    remarks = str(synthesis.get("suggested_return_remarks") or "").strip()
    return {
        "format": DISPLAY_FORMAT_APPROVER_V3,
        "quick_summary": str(synthesis.get("quick_summary") or ""),
        "approval_recommendation": rec,
        "recommendation_label": approval_recommendation_to_label(rec),
        "recommendation_badge_class": _recommendation_badge_class(rec),
        "approval_risk_level": risk,
        "risk_badge_class": _risk_badge_class(risk),
        "decision_rationale": str(synthesis.get("decision_rationale") or ""),
        "critical_findings": _map_findings(synthesis.get("critical_findings"), kind="critical"),
        "important_findings": _map_findings(synthesis.get("important_findings"), kind="important"),
        "enhancement_findings": _map_findings(synthesis.get("enhancement_findings"), kind="enhancement"),
        "priority_rows": priority_rows,
        "pc_enforceable_actions": [
            str(a) for a in (synthesis.get("pc_enforceable_actions") or []) if isinstance(a, str) and a.strip()
        ],
        "suggested_return_remarks": remarks,
        "has_return_remarks": bool(remarks),
        "checklist": checklist,
        "final_decision_note": str(synthesis.get("final_decision_note") or ""),
    }


def _suggestion_status_class(status: str) -> str:
    s = (status or "").strip().lower()
    if s == "addressed":
        return "cdp-ai-badge cdp-ai-badge--success"
    if s == "partially_addressed":
        return "cdp-ai-badge cdp-ai-badge--warning"
    if s == "no_longer_applicable":
        return "cdp-ai-badge cdp-ai-badge--neutral"
    return "cdp-ai-badge cdp-ai-badge--danger"


def _suggestion_status_label(status: str) -> str:
    s = (status or "").strip().lower()
    labels = {
        "addressed": "Addressed",
        "partially_addressed": "Partially addressed",
        "not_addressed": "Not addressed",
        "no_longer_applicable": "No longer applicable",
    }
    return labels.get(s, s.replace("_", " ").title())


def build_followup_display_payload(review: dict[str, Any]) -> dict[str, Any]:
    addressed = []
    for row in review.get("suggestions_addressed") or []:
        if not isinstance(row, dict):
            continue
        area = str(row.get("area") or "")
        status = str(row.get("status") or "")
        addressed.append(
            {
                "area": area,
                "area_label": synthesis_area_to_label(area),
                "original_issue": str(row.get("original_issue") or ""),
                "status": status,
                "status_label": _suggestion_status_label(status),
                "status_badge_class": _suggestion_status_class(status),
                "evidence": str(row.get("evidence") or ""),
                "notes": str(row.get("notes") or ""),
            }
        )
    remaining = []
    for row in review.get("remaining_suggestions") or []:
        if not isinstance(row, dict):
            continue
        area = str(row.get("area") or "")
        remaining.append(
            {
                "area": area,
                "area_label": synthesis_area_to_label(area),
                "issue": str(row.get("issue") or ""),
                "suggested_fix": str(row.get("suggested_fix") or ""),
            }
        )
    pct = int(review.get("improvement_percent") or 0)
    return {
        "format": DISPLAY_FORMAT_FOLLOWUP_V1,
        "review_summary": str(review.get("review_summary") or ""),
        "improvement_percent": pct,
        "improvement_percent_display": f"{pct}%",
        "improvement_badge_class": _priority_badge_class("low" if pct >= 75 else "medium" if pct >= 40 else "high"),
        "suggestions_addressed": addressed,
        "remaining_suggestions": remaining,
        "has_remaining_suggestions": bool(remaining),
        "strengths": [str(s) for s in (review.get("strengths") or []) if isinstance(s, str) and s.strip()],
        "guidance": str(review.get("guidance") or ""),
    }


def structured_display_for_job(job: CDPAIReviewJob) -> dict[str, Any] | None:
    """Build UI-safe structured display dict, or None for legacy text-only rendering."""
    if job.status != CDPAIReviewJob.Status.COMPLETED:
        return None
    oj = job.output_json if isinstance(getattr(job, "output_json", None), dict) else {}
    return structured_display_for_output_bundle(oj, purpose=job.purpose)


def structured_display_for_output_bundle(
    output_json: dict[str, Any],
    *,
    purpose: str,
) -> dict[str, Any] | None:
    """Build UI-safe structured display from a stored review bundle."""
    if not isinstance(output_json, dict):
        return None
    if output_json.get("schema_version") == FOLLOW_UP_BUNDLE_VERSION:
        followup = output_json.get("followup_review")
        if isinstance(followup, dict):
            return build_followup_display_payload(followup)
        return None
    synthesis = _extract_synthesis(output_json)
    if not synthesis:
        return None
    schema = str(synthesis.get("schema_version") or "")
    if schema == FOLLOW_UP_REVIEW_VERSION:
        return build_followup_display_payload(synthesis)
    if schema == CREATOR_REVIEW_V3_VERSION:
        return build_creator_display_payload(synthesis)
    if schema == APPROVER_REVIEW_V3_VERSION:
        return build_approver_display_payload(synthesis)
    if schema == "cdp_ai_creator_review_v2" and purpose in (
        CDPAIReviewJob.Purpose.OWNER_REVIEW,
        CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW,
    ):
        return _creator_v2_compat_display(synthesis)
    if schema == "cdp_ai_approver_review_v2" and purpose == CDPAIReviewJob.Purpose.APPROVAL_REVIEW:
        return _approver_v2_compat_display(synthesis)
    return None


def _creator_v2_compat_display(synthesis: dict[str, Any]) -> dict[str, Any]:
    """Map creator v2 synthesis into v3-shaped display where possible."""
    payload = build_creator_display_payload(
        {
            **synthesis,
            "main_problem": synthesis.get("creator_guidance", ""),
            "priority_weekly_rows": [],
        }
    )
    payload["format"] = DISPLAY_FORMAT_CREATOR_V3
    return payload


def _approver_v2_compat_display(synthesis: dict[str, Any]) -> dict[str, Any]:
    important = []
    for row in synthesis.get("important_findings") or []:
        if isinstance(row, dict):
            important.append(
                {
                    **row,
                    "evidence": row.get("suggested_fix", ""),
                }
            )
    payload = build_approver_display_payload(
        {
            **synthesis,
            "priority_rows_for_pc_attention": [],
            "important_findings": important,
        }
    )
    payload["format"] = DISPLAY_FORMAT_APPROVER_V3
    return payload
