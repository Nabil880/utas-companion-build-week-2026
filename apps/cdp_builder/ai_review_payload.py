"""Build CDP owner AI review input payloads from persisted or posted CDP state."""

from __future__ import annotations

from apps.cdp_builder.cdp_practical_lab import cdp_requires_practical_lab_component
from apps.cdp_builder.models import CDPDocument


def _s(value) -> str:
    return "" if value is None else str(value).strip()


def references_from_cdp_data(data: dict | None) -> dict[str, str]:
    data = data or {}
    return {
        "textbooks": _s(data.get("references_textbooks")),
        "books": _s(data.get("references_books")),
        "web": _s(data.get("references_web")),
        "software": _s(data.get("references_software")),
        "hardware": _s(data.get("references_hardware")),
    }


def build_owner_ai_payload_from_doc(doc: CDPDocument) -> dict:
    """
    Owner AI review payload from persisted CDPDocument fields (post-save / submit_auto).

    Does not read request POST; use views._build_owner_ai_review_payload for unsaved form state.
    """
    if doc.data is None:
        doc.data = {}
    data = doc.data
    return {
        "course_code": _s(doc.course_code),
        "course_title": _s(doc.course_title),
        "course_description": _s(data.get("course_description")),
        "course_objectives": data.get("course_objectives") or [],
        "clos": data.get("clos") or [],
        "weekly_theory": data.get("weekly_theory") or [],
        "weekly_practical": data.get("weekly_practical") or [],
        "assessments_theory": data.get("assessments_theory") or [],
        "assessments_practical": data.get("assessments_practical") or [],
        "practical_lab_applicable": cdp_requires_practical_lab_component(doc),
        "references": references_from_cdp_data(data),
    }
