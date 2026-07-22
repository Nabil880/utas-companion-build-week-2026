"""
FYP proposal AI review providers — mock and platform_ai (C5E).

Advisory guidance only; Level Project Coordinator remains the official decision-maker.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings

from apps.platform_ai.client import call_openai_chat_json, new_correlation_id, safe_user_message_for_code
from apps.platform_ai.errors import AIErrorCode, PlatformAIError

from .fyp_ai_prompts import (
    SUGGESTED_ACTION_APPROVE,
    SUGGESTED_ACTION_REJECT,
    SUGGESTED_ACTION_REQUEST_MODIFICATIONS,
    _CONCERN_PREFIX,
    _STRENGTH_PREFIX,
    _VALID_SUGGESTED_ACTIONS,
    build_provider_messages,
    infer_mock_suggested_action_from_payload,
    pack_review_summary_for_storage,
    sanitize_staff_facing_text,
)
from .models import FYPProposalAIReviewRecommendation, FYPProposalAIReviewRisk

_VALID_PROVIDERS = frozenset({"mock", "platform_ai"})

_MOCK_MODEL_LABEL = "fyp-proposal-review-mock-v1"
_FYP_FAILURE_USER_MESSAGE = (
    "AI-assisted review could not be completed. "
    "You may retry or proceed according to department policy."
)

_VALID_RISKS = frozenset(
    {
        FYPProposalAIReviewRisk.LOW,
        FYPProposalAIReviewRisk.MEDIUM,
        FYPProposalAIReviewRisk.HIGH,
        FYPProposalAIReviewRisk.UNKNOWN,
    }
)
_VALID_RECOMMENDATIONS = frozenset(
    {
        FYPProposalAIReviewRecommendation.PROCEED,
        FYPProposalAIReviewRecommendation.REVISE,
        FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION,
        FYPProposalAIReviewRecommendation.UNKNOWN,
    }
)


class FYPProviderConfigurationError(ValueError):
    """Invalid or incomplete FYP AI provider configuration."""


def configured_fyp_ai_provider() -> str:
    if bool(getattr(settings, "AI_DEMO_MODE", False)):
        return "mock"
    provider = (getattr(settings, "FYP_AI_REVIEW_PROVIDER", "mock") or "mock").strip().lower()
    if provider not in _VALID_PROVIDERS:
        raise FYPProviderConfigurationError(
            "FYP AI review provider is not configured correctly. "
            f"Set FYP_AI_REVIEW_PROVIDER to 'mock' or 'platform_ai' (got {provider!r})."
        )
    return provider


def ensure_platform_ai_api_key_configured() -> None:
    """Fail before any platform_ai HTTP call when OPENAI_API_KEY is missing."""
    api_key = (getattr(settings, "OPENAI_API_KEY", None) or "").strip()
    if api_key:
        return
    raise PlatformAIError(
        code=AIErrorCode.AI_NOT_CONFIGURED,
        user_message=_FYP_FAILURE_USER_MESSAGE,
        admin_message="OPENAI_API_KEY is not set or is blank.",
        correlation_id=new_correlation_id(),
        model=None,
    )


def validate_fyp_ai_provider_ready() -> str:
    """
    Resolve the configured provider and verify platform_ai prerequisites.
    Raises FYPProviderConfigurationError or PlatformAIError before provider execution.
    """
    provider = configured_fyp_ai_provider()
    if provider == "platform_ai":
        ensure_platform_ai_api_key_configured()
    return provider


def configured_fyp_ai_model() -> str:
    model = (getattr(settings, "FYP_AI_MODEL", None) or "").strip()
    if model:
        return model
    return (getattr(settings, "PLATFORM_AI_MODEL", None) or "gpt-4o-mini").strip() or "gpt-4o-mini"


def configured_fyp_ai_timeout() -> int:
    timeout = getattr(settings, "FYP_AI_TIMEOUT", None)
    if timeout is not None:
        return int(timeout)
    return int(getattr(settings, "PLATFORM_AI_TIMEOUT", 60))


_INSUFFICIENT_ENGINEERING_DEPTH_SIGNAL_PHRASES = (
    "basic web application",
    "file-sharing",
    "file sharing",
    "upload and download",
    "limited algorithmic complexity",
    "limited technical innovation",
    "no hardware integration",
    "does not demonstrate sufficient engineering design depth",
    "insufficient engineering depth",
    "limited engineering design depth",
    "weak engineering prototype",
    "note-sharing",
    "notes library",
    "downloading engineering notes",
    "basic crud",
    "login/upload/download",
    "download portal",
    "brochure site",
    "information site",
)

_DEFAULT_REJECT_ACTION_REASON = (
    "Insufficient engineering depth for a Final Year Project in its current form."
)


def _proposal_text_blob(proposal_payload: dict[str, Any] | None) -> str:
    if not proposal_payload:
        return ""
    return " ".join(
        str(proposal_payload.get(key) or "")
        for key in (
            "title",
            "description",
            "objectives",
            "expected_outcomes",
            "nature_of_project",
            "software_used",
            "idea_source",
        )
    ).lower()


def _insufficient_engineering_depth_signal_count(
    *,
    proposal_payload: dict[str, Any] | None,
    raw: dict[str, Any],
) -> int:
    texts = [_proposal_text_blob(proposal_payload)]
    texts.append(sanitize_staff_facing_text(raw.get("action_reason"), max_len=2000).lower())
    for item in raw.get("concerns") or []:
        texts.append(sanitize_staff_facing_text(item, max_len=500).lower())
    combined = " ".join(texts)
    count = sum(1 for phrase in _INSUFFICIENT_ENGINEERING_DEPTH_SIGNAL_PHRASES if phrase in combined)
    nature = str((proposal_payload or {}).get("nature_of_project") or "").lower()
    if "weak engineering" in nature:
        count += 1
    return count


def _apply_insufficient_engineering_depth_guardrail(
    *,
    suggested_action: str,
    action_reason: str,
    proposal_payload: dict[str, Any] | None,
    raw: dict[str, Any],
) -> tuple[str, str]:
    if suggested_action != SUGGESTED_ACTION_REQUEST_MODIFICATIONS:
        return suggested_action, action_reason
    if _insufficient_engineering_depth_signal_count(proposal_payload=proposal_payload, raw=raw) < 2:
        return suggested_action, action_reason
    reason = action_reason
    if not reason or "engineering depth" not in reason.lower():
        reason = (
            "The proposal reads as a basic note-sharing/file-download website with limited "
            "technical complexity and innovation, and does not demonstrate sufficient "
            "engineering design depth for an engineering FYP in its current form."
        )
    return SUGGESTED_ACTION_REJECT, reason


def _normalize_risk(value: Any) -> str:
    raw = sanitize_staff_facing_text(value, max_len=16).upper()
    if raw in _VALID_RISKS:
        return raw
    return FYPProposalAIReviewRisk.UNKNOWN


def _normalize_recommendation(value: Any) -> str:
    raw = sanitize_staff_facing_text(value, max_len=32).upper()
    if raw in _VALID_RECOMMENDATIONS:
        return raw
    return FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION


def _normalize_suggested_action(value: Any) -> str:
    raw = sanitize_staff_facing_text(value, max_len=32).upper()
    if raw in _VALID_SUGGESTED_ACTIONS:
        return raw
    return ""


def _map_suggested_action_to_recommendation(action: str) -> str:
    mapping = {
        SUGGESTED_ACTION_APPROVE: FYPProposalAIReviewRecommendation.PROCEED,
        SUGGESTED_ACTION_REQUEST_MODIFICATIONS: FYPProposalAIReviewRecommendation.REVISE,
        SUGGESTED_ACTION_REJECT: FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION,
    }
    return mapping.get(action, FYPProposalAIReviewRecommendation.UNKNOWN)


def _normalize_string_list(value: Any, *, max_items: int = 8) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value[:max_items]:
        text = sanitize_staff_facing_text(item, max_len=500)
        if text:
            items.append(text)
    return items


def _extract_risk_levels(raw: dict[str, Any]) -> dict[str, str]:
    nested = raw.get("risk_levels")
    if isinstance(nested, dict):
        return {
            "originality_risk": nested.get("originality_risk"),
            "feasibility_risk": nested.get("feasibility_risk"),
            "scope_risk": nested.get("scope_risk"),
            "clarity_risk": nested.get("clarity_risk"),
            "engineering_depth_risk": nested.get("engineering_depth_risk"),
        }
    return {
        "originality_risk": raw.get("originality_risk"),
        "feasibility_risk": raw.get("feasibility_risk"),
        "scope_risk": raw.get("scope_risk"),
        "clarity_risk": raw.get("clarity_risk"),
        "engineering_depth_risk": raw.get("engineering_depth_risk"),
    }


def _build_improvements_with_strengths_concerns(
    *,
    improvements: list[str],
    strengths: list[str],
    concerns: list[str],
    engineering_depth_risk: str,
) -> list[str]:
    items: list[str] = []
    for text in strengths:
        items.append(f"{_STRENGTH_PREFIX}{text}")
    for text in concerns:
        items.append(f"{_CONCERN_PREFIX}{text}")
    if engineering_depth_risk == FYPProposalAIReviewRisk.HIGH:
        line = "Engineering depth may be insufficient for a Final Year Project."
        if line not in concerns:
            items.append(f"{_CONCERN_PREFIX}{line}")
    items.extend(improvements)
    return items[:12]


def _normalize_improvements(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value[:10]:
        text = sanitize_staff_facing_text(item, max_len=500)
        if text:
            items.append(text)
    return items


def _fold_optional_guidance_into_output(
    raw: dict[str, Any],
    *,
    summary: str,
    improvements: list[str],
) -> tuple[str, list[str]]:
    """Merge optional provider guidance strings into staff-facing summary/improvements."""
    folded_summary = summary
    folded_improvements = list(improvements)
    optional_blocks = [
        ("feasibility_guidance", "Feasibility guidance"),
        ("scope_guidance", "Scope guidance"),
        ("clarity_guidance", "Clarity guidance"),
    ]
    for key, label in optional_blocks:
        text = sanitize_staff_facing_text(raw.get(key), max_len=2000)
        if not text:
            continue
        block = f"{label}: {text}"
        if block not in folded_summary:
            folded_summary = f"{folded_summary}\n\n{block}".strip()
    focus = sanitize_staff_facing_text(raw.get("coordinator_focus_areas"), max_len=2000)
    if focus:
        focus_line = f"Coordinator focus areas: {focus}"
        if focus_line not in folded_improvements:
            folded_improvements.insert(0, focus_line)
    return folded_summary, folded_improvements[:12]


def normalize_provider_output(
    raw: dict[str, Any],
    *,
    fallback_similarity_summary: str,
    proposal_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    risks = _extract_risk_levels(raw)
    summary = sanitize_staff_facing_text(raw.get("summary"))
    action_reason = sanitize_staff_facing_text(raw.get("action_reason"), max_len=2000)
    # Deterministic bank-status message always wins over provider similarity prose.
    similarity_summary = fallback_similarity_summary
    if not summary:
        summary = (
            "AI-assisted review guidance: advisory comments on engineering depth, clarity, "
            "scope, feasibility, and originality. This is not an approval."
        )
    suggested_action = _normalize_suggested_action(raw.get("suggested_action"))
    suggested_action, action_reason = _apply_insufficient_engineering_depth_guardrail(
        suggested_action=suggested_action,
        action_reason=action_reason,
        proposal_payload=proposal_payload,
        raw=raw,
    )
    recommendation = _normalize_recommendation(raw.get("recommendation"))
    if suggested_action:
        recommendation = _map_suggested_action_to_recommendation(suggested_action)
    elif recommendation == FYPProposalAIReviewRecommendation.UNKNOWN:
        recommendation = FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION

    strengths = _normalize_string_list(raw.get("strengths"))
    concerns = _normalize_string_list(raw.get("concerns"))
    improvements = _normalize_improvements(raw.get("suggested_improvements"))
    engineering_depth_risk = _normalize_risk(risks.get("engineering_depth_risk"))
    if suggested_action == SUGGESTED_ACTION_REJECT and engineering_depth_risk == FYPProposalAIReviewRisk.UNKNOWN:
        engineering_depth_risk = FYPProposalAIReviewRisk.HIGH
    summary, improvements = _fold_optional_guidance_into_output(
        raw,
        summary=summary,
        improvements=_build_improvements_with_strengths_concerns(
            improvements=improvements,
            strengths=strengths,
            concerns=concerns,
            engineering_depth_risk=engineering_depth_risk,
        ),
    )
    summary = pack_review_summary_for_storage(
        summary=summary,
        action_reason=action_reason,
        suggested_action=suggested_action,
    )
    return {
        "summary": summary,
        "similarity_summary": similarity_summary,
        "originality_risk": _normalize_risk(risks.get("originality_risk")),
        "feasibility_risk": _normalize_risk(risks.get("feasibility_risk")),
        "scope_risk": _normalize_risk(risks.get("scope_risk")),
        "clarity_risk": _normalize_risk(risks.get("clarity_risk")),
        "suggested_improvements": improvements,
        "suggested_title_revision": sanitize_staff_facing_text(
            raw.get("suggested_title_revision"), max_len=512
        ),
        "recommendation": recommendation,
        "ethics_or_safety_notes": sanitize_staff_facing_text(
            raw.get("ethics_or_safety_notes"), max_len=2000
        ),
        "suggested_action": suggested_action,
        "action_reason": action_reason,
        "engineering_depth_risk": engineering_depth_risk,
    }


def _deterministic_mock_recommendation(content_hash: str) -> str:
    if content_hash[-1] in "02468ace":
        return FYPProposalAIReviewRecommendation.PROCEED
    return FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION


def _deterministic_mock_risk(content_hash: str, offset: int) -> str:
    risks = (
        FYPProposalAIReviewRisk.LOW,
        FYPProposalAIReviewRisk.MEDIUM,
        FYPProposalAIReviewRisk.HIGH,
    )
    idx = (int(content_hash[offset : offset + 2], 16) if len(content_hash) > offset + 1 else 0) % 3
    return risks[idx]


def run_mock_proposal_review(
    *,
    payload: dict[str, Any],
    similarity_matches: list[dict[str, Any]],
    content_hash: str,
    fallback_similarity_summary: str,
    current_cycle_matches: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    title = payload.get("title") or ""
    description = payload.get("description") or ""
    suggested_action = infer_mock_suggested_action_from_payload(payload)
    recommendation = _map_suggested_action_to_recommendation(suggested_action)
    originality_risk = _deterministic_mock_risk(content_hash, 0)
    combined_matches = list(similarity_matches) + list(current_cycle_matches or [])
    if combined_matches:
        top_score = max(match.get("similarity_score", 0) for match in combined_matches)
        if top_score >= 0.62:
            originality_risk = FYPProposalAIReviewRisk.HIGH
        elif top_score >= 0.38:
            originality_risk = FYPProposalAIReviewRisk.MEDIUM
    feasibility_risk = _deterministic_mock_risk(content_hash, 2)
    scope_risk = _deterministic_mock_risk(content_hash, 4)
    clarity_risk = _deterministic_mock_risk(content_hash, 6)
    engineering_depth_risk = FYPProposalAIReviewRisk.LOW
    if suggested_action == SUGGESTED_ACTION_REJECT:
        engineering_depth_risk = FYPProposalAIReviewRisk.HIGH
        scope_risk = FYPProposalAIReviewRisk.MEDIUM
    elif suggested_action == SUGGESTED_ACTION_REQUEST_MODIFICATIONS:
        scope_risk = FYPProposalAIReviewRisk.HIGH
        feasibility_risk = FYPProposalAIReviewRisk.MEDIUM

    action_reasons = {
        SUGGESTED_ACTION_APPROVE: (
            "Clear engineering problem with feasible scope and measurable prototype outcomes."
        ),
        SUGGESTED_ACTION_REQUEST_MODIFICATIONS: (
            "The idea is promising but combines too many subsystems for one FYP cycle."
        ),
        SUGGESTED_ACTION_REJECT: (
            "The proposal reads as a basic note-sharing/file-download website with limited "
            "technical complexity and innovation, and does not demonstrate sufficient "
            "engineering design depth for an engineering FYP in its current form."
        ),
    }
    strengths = []
    concerns = []
    improvements = [
        "Clarify measurable expected outcomes.",
        "Confirm software/tools align with project scope.",
    ]
    if suggested_action == SUGGESTED_ACTION_APPROVE:
        strengths = [
            "Clear problem statement with practical prototype scope.",
            "Measurable testing plan appears realistic.",
        ]
    elif suggested_action == SUGGESTED_ACTION_REQUEST_MODIFICATIONS:
        concerns = [
            "Scope combines multiple unrelated subsystems.",
            "Objectives are not focused enough for one prototype.",
        ]
        improvements = [
            "Narrow to one primary subsystem with measurable objectives.",
            "Remove optional features that are not essential to the core prototype.",
        ]
    else:
        concerns = [
            "Limited engineering design, integration, or technical contribution.",
            "Deliverables read as a basic website rather than an engineering project.",
        ]
        improvements = [
            "Add meaningful engineering design, testing, or analysis depth.",
        ]

    from . import title_bank_services as bank_services
    from . import current_cycle_similarity_services as cc_sim

    improvements.extend(bank_services.similarity_improvement_notes(similarity_matches))
    improvements.extend(cc_sim.current_cycle_similarity_improvement_notes(current_cycle_matches or []))
    raw = {
        "suggested_action": suggested_action,
        "action_reason": action_reasons[suggested_action],
        "summary": (
            "AI-assisted review guidance (mock): proposal reviewed for engineering depth, "
            "scope, feasibility, measurable outcomes, and similarity against previous "
            "completed FYP projects. This is advisory only."
        ),
        "strengths": strengths,
        "concerns": concerns,
        "similarity_summary": fallback_similarity_summary,
        "risk_levels": {
            "originality_risk": originality_risk,
            "feasibility_risk": feasibility_risk,
            "scope_risk": scope_risk,
            "clarity_risk": clarity_risk,
            "engineering_depth_risk": engineering_depth_risk,
        },
        "suggested_improvements": improvements,
        "suggested_title_revision": "",
        "recommendation": recommendation,
        "ethics_or_safety_notes": "",
    }
    normalized = normalize_provider_output(
        raw,
        fallback_similarity_summary=fallback_similarity_summary,
        proposal_payload=payload,
    )
    normalized["model_used"] = _MOCK_MODEL_LABEL
    normalized["correlation_id"] = ""
    return normalized


def run_platform_ai_proposal_review(
    *,
    payload: dict[str, Any],
    similarity_matches: list[dict[str, Any]],
    fallback_similarity_summary: str,
    correlation_id: str | None = None,
    current_cycle_matches: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ensure_platform_ai_api_key_configured()
    cid = correlation_id or new_correlation_id()
    messages = build_provider_messages(
        payload=payload,
        similarity_matches=similarity_matches,
        current_cycle_matches=current_cycle_matches,
    )
    raw, model_used = call_openai_chat_json(
        messages,
        purpose="fyp_proposal_review",
        correlation_id=cid,
        model=configured_fyp_ai_model(),
        timeout=configured_fyp_ai_timeout(),
    )
    normalized = normalize_provider_output(
        raw,
        fallback_similarity_summary=fallback_similarity_summary,
        proposal_payload=payload,
    )
    normalized["model_used"] = model_used
    normalized["correlation_id"] = cid
    return normalized


def run_configured_proposal_review(
    *,
    payload: dict[str, Any],
    similarity_matches: list[dict[str, Any]],
    content_hash: str,
    fallback_similarity_summary: str,
    correlation_id: str | None = None,
    current_cycle_matches: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if configured_fyp_ai_provider() == "platform_ai":
        return run_platform_ai_proposal_review(
            payload=payload,
            similarity_matches=similarity_matches,
            fallback_similarity_summary=fallback_similarity_summary,
            correlation_id=correlation_id,
            current_cycle_matches=current_cycle_matches,
        )
    return run_mock_proposal_review(
        payload=payload,
        similarity_matches=similarity_matches,
        content_hash=content_hash,
        fallback_similarity_summary=fallback_similarity_summary,
        current_cycle_matches=current_cycle_matches,
    )


def staff_safe_failure_message(exc: PlatformAIError | Exception) -> str:
    if isinstance(exc, FYPProviderConfigurationError):
        return str(exc)
    if isinstance(exc, RuntimeError) and str(exc) == "celery_enqueue_failed":
        return (
            "AI-assisted review could not be queued. "
            "You may retry or proceed according to department policy."
        )
    if isinstance(exc, PlatformAIError):
        return _FYP_FAILURE_USER_MESSAGE
    return _FYP_FAILURE_USER_MESSAGE


def failure_error_code(exc: Exception) -> str:
    if isinstance(exc, PlatformAIError):
        return exc.code.value
    if isinstance(exc, FYPProviderConfigurationError):
        return AIErrorCode.AI_NOT_CONFIGURED.value
    if isinstance(exc, RuntimeError) and str(exc) == "celery_enqueue_failed":
        return AIErrorCode.AI_UNKNOWN.value
    return AIErrorCode.AI_UNKNOWN.value
