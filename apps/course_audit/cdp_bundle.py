"""
Map a Django CDPDocument into the `cdp_bundle` shape expected by `audit_pipeline.prepare_llm_payload`.
"""

from __future__ import annotations

from typing import Any

from apps.cdp_builder.models import CDPDocument


def _weekly_rows_from_cdp(data: dict[str, Any]) -> dict[str, Any]:
    def map_rows(rows: list | None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            out.append(
                {
                    "week": str(r.get("week_no", "") or r.get("week", "") or ""),
                    "topic": str(r.get("topic", "") or ""),
                    "hours": str(r.get("contact_hours", "") or r.get("hours", "") or ""),
                    "methods": str(r.get("methods", "") or ""),
                    "assessment": str(r.get("assessment_methods", "") or r.get("assessment", "") or ""),
                    "clos": str(r.get("clos_covered", "") or ""),
                    "gas": str(r.get("gas_covered", "") or ""),
                }
            )
        return out

    return {
        "theory_rows": map_rows(data.get("weekly_theory")),
        "practical_rows": map_rows(data.get("weekly_practical")),
    }


def _lecturer_name_from_data(data: dict[str, Any]) -> str:
    faculty = data.get("faculty") or []
    if isinstance(faculty, list) and faculty:
        first = faculty[0]
        if isinstance(first, dict):
            n = (first.get("name") or "").strip()
            if n:
                return n
    prepared = data.get("prepared_by") or []
    if isinstance(prepared, list) and prepared:
        first = prepared[0]
        if isinstance(first, dict):
            n = (first.get("staff_name") or "").strip()
            if n:
                return n
    return ""


def build_llm_cdp_bundle(doc: CDPDocument) -> dict[str, Any]:
    """Bundle for handout audit LLM (aligned with legacy Streamlit `prepare_llm_payload`)."""
    data = doc.data or {}
    objectives = data.get("course_objectives") or []
    if isinstance(objectives, list):
        goals_text = "\n".join(f"- {x}" for x in objectives if str(x).strip())
    else:
        goals_text = str(objectives or "")

    clos = data.get("clos") or []
    if isinstance(clos, list):
        clos_table = "\n".join(f"- {x}" for x in clos if str(x).strip())
    else:
        clos_table = str(clos or "")

    sources_parts: list[str] = []
    for key in (
        "references_textbooks",
        "references_books",
        "references_web",
        "references_software",
        "references_hardware",
    ):
        v = (data.get(key) or "").strip()
        if v:
            sources_parts.append(f"{key}: {v}")
    sources_text = "\n\n".join(sources_parts)

    lecturer_name = _lecturer_name_from_data(data)

    return {
        "course": {
            "course_code": doc.course_code,
            "course_title": doc.course_title,
            "semester": doc.semester,
            "academic_year": doc.academic_year,
            "lecturer_name": lecturer_name,
        },
        "doc": {
            "semester": doc.semester,
            "academic_year": doc.academic_year,
        },
        "lecturer_name": lecturer_name,
        "goals_text": goals_text,
        "clos_table": clos_table,
        "weekly": _weekly_rows_from_cdp(data),
        "sources_text": sources_text,
    }
