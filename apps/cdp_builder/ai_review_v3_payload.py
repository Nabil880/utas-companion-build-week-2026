"""
CDP AI Review v3 — normalize job input_payload_json for staged prompts.
"""

from __future__ import annotations

from typing import Any


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def normalize_weekly_rows(rows: list | None) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for i, row in enumerate(rows or []):
        if not isinstance(row, dict):
            row = {}
        out.append(
            {
                "row_index": i,
                "week_no": _s(row.get("week_no")),
                "topic": _s(row.get("topic")),
                "contact_hours": _s(row.get("contact_hours")),
                "clos_covered": _s(row.get("clos_covered")),
                "gas_covered": _s(row.get("gas_covered")),
                "methods": _s(row.get("methods")),
                "assessment_methods": _s(row.get("assessment_methods")),
            }
        )
    return out


def normalize_assessment_rows(rows: list | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        out.append(
            {
                "no": row.get("no"),
                "component": _s(row.get("component")),
                "weightage_percent": _s(row.get("weightage_percent")),
                "clos_covered": _s(row.get("clos_covered")),
            }
        )
    return out


def normalize_references(refs: dict | None, payload: dict[str, Any]) -> dict[str, str]:
    if isinstance(refs, dict):
        return {
            "textbooks": _s(refs.get("textbooks")),
            "books": _s(refs.get("books")),
            "web": _s(refs.get("web")),
            "software": _s(refs.get("software")),
            "hardware": _s(refs.get("hardware")),
        }
    return {
        "textbooks": _s(payload.get("references_textbooks")),
        "books": _s(payload.get("references_books")),
        "web": _s(payload.get("references_web")),
        "software": _s(payload.get("references_software")),
        "hardware": _s(payload.get("references_hardware")),
    }


def parse_cdp_input_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Structured view of CDPAIReviewJob.input_payload_json for v3 stages."""
    p = payload or {}
    practical_applicable = p.get("practical_lab_applicable")
    if practical_applicable is None:
        practical_applicable = True
    theory = normalize_weekly_rows(p.get("weekly_theory"))
    if practical_applicable:
        practical = normalize_weekly_rows(p.get("weekly_practical"))
        assessment_plan_practical = normalize_assessment_rows(p.get("assessments_practical"))
    else:
        practical = []
        assessment_plan_practical = []
    return {
        "course_code": _s(p.get("course_code")),
        "course_title": _s(p.get("course_title")),
        "course_description": _s(p.get("course_description")),
        "official_course_objectives": p.get("course_objectives") or [],
        "official_clos": p.get("clos") or [],
        "weekly_theory_rows": theory,
        "weekly_practical_rows": practical,
        "assessment_plan_theory": normalize_assessment_rows(p.get("assessments_theory")),
        "assessment_plan_practical": assessment_plan_practical,
        "references": normalize_references(p.get("references"), p),
        "theory_row_count": len(theory),
        "practical_row_count": len(practical),
        "practical_lab_applicable": bool(practical_applicable),
    }
