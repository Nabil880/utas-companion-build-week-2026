"""FYP report review AI providers — mock and platform_ai (C6F)."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings

from apps.platform_ai.client import call_openai_chat_json, new_correlation_id
from apps.platform_ai.errors import AIErrorCode, PlatformAIError

from .ai_review_provider import sanitize_staff_facing_text

_MOCK_MODEL_LABEL = "fyp-report-review-mock-v1"
_FAILURE_USER_MESSAGE = (
    "AI-assisted report review could not be completed. "
    "You may retry or continue with human review."
)


def configured_report_review_ai_provider() -> str:
    if bool(getattr(settings, "AI_DEMO_MODE", False)):
        return "mock"
    provider = (
        getattr(settings, "FYP_REPORT_REVIEW_AI_PROVIDER", "mock") or "mock"
    ).strip().lower()
    if provider not in ("mock", "platform_ai"):
        return "mock"
    return provider


def configured_report_review_ai_model() -> str:
    model = (getattr(settings, "FYP_REPORT_REVIEW_AI_MODEL", None) or "").strip()
    if model:
        return model
    fallback = (getattr(settings, "FYP_AI_MODEL", None) or "").strip()
    if fallback:
        return fallback
    return (getattr(settings, "PLATFORM_AI_MODEL", None) or "gpt-4o-mini").strip() or "gpt-4o-mini"


def configured_report_review_ai_timeout() -> int:
    timeout = getattr(settings, "FYP_REPORT_REVIEW_AI_TIMEOUT", None)
    if timeout is not None:
        return int(timeout)
    fallback = getattr(settings, "FYP_AI_TIMEOUT", None)
    if fallback is not None:
        return int(fallback)
    return int(getattr(settings, "PLATFORM_AI_TIMEOUT", 60))


def _parse_mark(value: Any, *, maximum: Decimal) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if parsed < 0 or parsed > maximum:
        return None
    return parsed


def build_report_review_messages(*, payload: dict[str, Any]) -> list[dict[str, str]]:
    system = (
        "You provide advisory review guidance for university Final Year Project (FYP) final reports. "
        "You are not approving marks and you are not a reviewer. "
        "Human Reviewer 1 (Level Project Coordinator) and Reviewer 2 (Program Coordinator) "
        "must confirm all marks. "
        "Return concise staff-facing JSON only. "
        "Do not include chain-of-thought, hidden reasoning, or markdown fences."
    )
    schema = {
        "summary": "string",
        "chapter_section_feedback": "string",
        "spelling_feedback": "string",
        "structure_formatting_feedback": "string",
        "citations_references_feedback": "string",
        "suggested_chapter_section_mark": "number 0-8",
        "suggested_spelling_mark": "number 0-2",
        "suggested_structure_formatting_mark": "number 0-3",
        "suggested_citations_references_mark": "number 0-2",
        "suggested_total_mark": "number 0-15",
        "suggested_reviewer_comments": "string",
        "limitations": "string",
        "human_review_required": True,
    }
    user = (
        "Review the final report payload against the criteria. "
        "Respond with one JSON object using exactly these keys:\n"
        f"{json.dumps(schema, ensure_ascii=False)}\n\n"
        "Report payload:\n"
        f"{json.dumps(payload, ensure_ascii=False, sort_keys=True)}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def normalize_report_review_output(raw: dict[str, Any]) -> dict[str, Any]:
    chapter = _parse_mark(raw.get("suggested_chapter_section_mark"), maximum=Decimal("8"))
    spelling = _parse_mark(raw.get("suggested_spelling_mark"), maximum=Decimal("2"))
    structure = _parse_mark(raw.get("suggested_structure_formatting_mark"), maximum=Decimal("3"))
    citations = _parse_mark(raw.get("suggested_citations_references_mark"), maximum=Decimal("2"))
    total = _parse_mark(raw.get("suggested_total_mark"), maximum=Decimal("15"))
    if total is None and all(v is not None for v in (chapter, spelling, structure, citations)):
        total = chapter + spelling + structure + citations
    summary = sanitize_staff_facing_text(raw.get("summary"))
    if not summary:
        summary = (
            "AI-assisted report review guidance: advisory comments on report quality. "
            "Human reviewers must confirm all marks."
        )
    return {
        "summary": summary,
        "chapter_section_feedback": sanitize_staff_facing_text(raw.get("chapter_section_feedback")),
        "spelling_feedback": sanitize_staff_facing_text(raw.get("spelling_feedback")),
        "structure_formatting_feedback": sanitize_staff_facing_text(
            raw.get("structure_formatting_feedback")
        ),
        "citations_references_feedback": sanitize_staff_facing_text(
            raw.get("citations_references_feedback")
        ),
        "suggested_chapter_section_mark": chapter,
        "suggested_spelling_mark": spelling,
        "suggested_structure_formatting_mark": structure,
        "suggested_citations_references_mark": citations,
        "suggested_total_mark": total,
        "suggested_reviewer_comments": sanitize_staff_facing_text(
            raw.get("suggested_reviewer_comments"), max_len=8000
        ),
        "limitations": sanitize_staff_facing_text(raw.get("limitations"), max_len=2000),
    }


def run_mock_report_review(*, payload: dict[str, Any], input_hash: str) -> dict[str, Any]:
    seed = int(input_hash[:4], 16) if input_hash else 0
    chapter = Decimal(str(5 + (seed % 4)))
    spelling = Decimal(str(1 + (seed % 2)))
    structure = Decimal(str(2 + (seed % 2)))
    citations = Decimal(str(1 + (seed % 2)))
    total = chapter + spelling + structure + citations
    return {
        "summary": (
            "AI-assisted report review guidance (mock): the submitted report was reviewed against "
            "chapter quality, spelling, structure, and references. This is advisory only."
        ),
        "chapter_section_feedback": "Chapter content appears generally complete; confirm scope alignment.",
        "spelling_feedback": "Minor spelling issues may remain; verify technical terms.",
        "structure_formatting_feedback": "Report structure is mostly consistent with department expectations.",
        "citations_references_feedback": "Reference formatting should be checked against department style.",
        "suggested_chapter_section_mark": chapter,
        "suggested_spelling_mark": spelling,
        "suggested_structure_formatting_mark": structure,
        "suggested_citations_references_mark": citations,
        "suggested_total_mark": total,
        "suggested_reviewer_comments": "AI draft comments for human reviewer confirmation.",
        "limitations": "Mock provider only; human reviewers must confirm all marks.",
        "model_used": _MOCK_MODEL_LABEL,
        "correlation_id": "",
    }


def run_platform_ai_report_review(
    *,
    payload: dict[str, Any],
    correlation_id: str | None = None,
) -> dict[str, Any]:
    cid = correlation_id or new_correlation_id()
    messages = build_report_review_messages(payload=payload)
    raw, model_used = call_openai_chat_json(
        messages,
        purpose="fyp_report_review",
        correlation_id=cid,
        model=configured_report_review_ai_model(),
        timeout=configured_report_review_ai_timeout(),
    )
    normalized = normalize_report_review_output(raw)
    normalized["model_used"] = model_used
    normalized["correlation_id"] = cid
    return normalized


def run_configured_report_review(
    *,
    payload: dict[str, Any],
    input_hash: str,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    if configured_report_review_ai_provider() == "platform_ai":
        return run_platform_ai_report_review(payload=payload, correlation_id=correlation_id)
    return run_mock_report_review(payload=payload, input_hash=input_hash)


def staff_safe_failure_message(exc: PlatformAIError | Exception) -> str:
    return _FAILURE_USER_MESSAGE


def failure_error_code(exc: Exception) -> str:
    if isinstance(exc, PlatformAIError):
        return exc.code.value
    return AIErrorCode.AI_UNKNOWN.value
