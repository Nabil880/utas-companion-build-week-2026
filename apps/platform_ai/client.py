"""
OpenAI-first HTTP boundary for shared platform AI (Phase AI-0).

The Observatory continues to use ``apps.observatory.services.ai_client`` unchanged;
this module is the consolidation target for future callers.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

import requests
from django.conf import settings

from apps.platform_ai.errors import AIErrorCode, DEFAULT_USER_MESSAGES, PlatformAIError

OPENAI_CHAT_COMPLETIONS_URL = "https://api.openai.com/v1/chat/completions"


def new_correlation_id() -> str:
    return str(uuid.uuid4())


def safe_user_message_for_code(code: AIErrorCode) -> str:
    """Staff-safe copy; no provider secrets or raw HTTP bodies."""
    return DEFAULT_USER_MESSAGES.get(code, DEFAULT_USER_MESSAGES[AIErrorCode.AI_UNKNOWN])


def admin_diagnostic_payload(
    exc: PlatformAIError,
    *,
    http_status: int | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Structured diagnostics for logs or superuser tooling (non-secret)."""
    out: dict[str, Any] = {
        "correlation_id": exc.correlation_id,
        "code": exc.code.value,
        "provider": exc.provider,
        "model": exc.model,
        "http_status": http_status,
        "admin_message": (exc.admin_message or "")[:4000],
    }
    if extra:
        out["extra"] = extra
    return out


def _parse_json_object_from_model_text(raw: str, *, correlation_id: str, model: str | None) -> dict[str, Any]:
    if not isinstance(raw, str):
        raise PlatformAIError(
            code=AIErrorCode.AI_INVALID_OUTPUT,
            user_message=safe_user_message_for_code(AIErrorCode.AI_INVALID_OUTPUT),
            admin_message="Model content was not a string.",
            correlation_id=correlation_id,
            model=model,
        )
    text = raw.strip()
    if not text:
        raise PlatformAIError(
            code=AIErrorCode.AI_INVALID_OUTPUT,
            user_message=safe_user_message_for_code(AIErrorCode.AI_INVALID_OUTPUT),
            admin_message="Empty model content after strip.",
            correlation_id=correlation_id,
            model=model,
        )
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PlatformAIError(
            code=AIErrorCode.AI_INVALID_OUTPUT,
            user_message=safe_user_message_for_code(AIErrorCode.AI_INVALID_OUTPUT),
            admin_message=f"Invalid JSON in model response: {exc}",
            correlation_id=correlation_id,
            model=model,
        ) from exc
    if not isinstance(data, dict):
        raise PlatformAIError(
            code=AIErrorCode.AI_INVALID_OUTPUT,
            user_message=safe_user_message_for_code(AIErrorCode.AI_INVALID_OUTPUT),
            admin_message="Model JSON was not an object.",
            correlation_id=correlation_id,
            model=model,
        )
    return data


def call_openai_chat_json(
    messages: list[dict[str, str]],
    *,
    purpose: str,
    correlation_id: str | None = None,
    model: str | None = None,
    timeout: int | None = None,
) -> tuple[dict[str, Any], str]:
    """
    POST Chat Completions with ``response_format: json_object`` and return (parsed dict, model_used).

    ``purpose`` is for correlation/diagnostics only (not sent to OpenAI as a distinct field).
    """
    if bool(getattr(settings, "AI_DEMO_MODE", False)):
        from apps.platform_ai.demo_provider import call_demo_chat_json

        return call_demo_chat_json(
            messages,
            purpose=purpose,
            correlation_id=correlation_id,
            model=model,
            timeout=timeout,
        )

    _ = purpose  # reserved for future structured logging
    cid = correlation_id or new_correlation_id()
    api_key = (getattr(settings, "OPENAI_API_KEY", None) or "").strip()
    if not api_key:
        raise PlatformAIError(
            code=AIErrorCode.AI_NOT_CONFIGURED,
            user_message=safe_user_message_for_code(AIErrorCode.AI_NOT_CONFIGURED),
            admin_message="OPENAI_API_KEY is not set or is blank.",
            correlation_id=cid,
            model=None,
        )

    resolved_model = (model or getattr(settings, "PLATFORM_AI_MODEL", None) or "gpt-4o-mini").strip()
    if not resolved_model:
        resolved_model = "gpt-4o-mini"

    resolved_timeout = int(timeout if timeout is not None else getattr(settings, "PLATFORM_AI_TIMEOUT", 60))

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    body: dict[str, Any] = {
        "model": resolved_model,
        "messages": messages,
        "response_format": {"type": "json_object"},
    }

    try:
        resp = requests.post(
            OPENAI_CHAT_COMPLETIONS_URL,
            headers=headers,
            json=body,
            timeout=resolved_timeout,
        )
    except requests.Timeout as exc:
        raise PlatformAIError(
            code=AIErrorCode.AI_TIMEOUT,
            user_message=safe_user_message_for_code(AIErrorCode.AI_TIMEOUT),
            admin_message=f"OpenAI request timed out after {resolved_timeout}s.",
            correlation_id=cid,
            model=resolved_model,
        ) from exc
    except requests.RequestException as exc:
        raise PlatformAIError(
            code=AIErrorCode.AI_UPSTREAM,
            user_message=safe_user_message_for_code(AIErrorCode.AI_UPSTREAM),
            admin_message=f"OpenAI request failed: {type(exc).__name__}: {exc}",
            correlation_id=cid,
            model=resolved_model,
        ) from exc

    if resp.status_code == 429:
        raise PlatformAIError(
            code=AIErrorCode.AI_RATE_LIMITED,
            user_message=safe_user_message_for_code(AIErrorCode.AI_RATE_LIMITED),
            admin_message=f"OpenAI HTTP 429: {(resp.text or '')[:800]}",
            correlation_id=cid,
            model=resolved_model,
        )
    if not resp.ok:
        code = AIErrorCode.AI_UPSTREAM
        raise PlatformAIError(
            code=code,
            user_message=safe_user_message_for_code(code),
            admin_message=f"OpenAI HTTP {resp.status_code}: {(resp.text or '')[:800]}",
            correlation_id=cid,
            model=resolved_model,
        )

    try:
        payload = resp.json()
        choice0 = (payload.get("choices") or [])[0]
        msg = choice0.get("message") or {}
        content = msg.get("content")
    except (IndexError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise PlatformAIError(
            code=AIErrorCode.AI_INVALID_OUTPUT,
            user_message=safe_user_message_for_code(AIErrorCode.AI_INVALID_OUTPUT),
            admin_message=f"Malformed OpenAI envelope: {exc}",
            correlation_id=cid,
            model=resolved_model,
        ) from exc

    if content is None or (isinstance(content, str) and not str(content).strip()):
        raise PlatformAIError(
            code=AIErrorCode.AI_INVALID_OUTPUT,
            user_message=safe_user_message_for_code(AIErrorCode.AI_INVALID_OUTPUT),
            admin_message="OpenAI response missing assistant message content.",
            correlation_id=cid,
            model=resolved_model,
        )

    parsed = _parse_json_object_from_model_text(str(content), correlation_id=cid, model=resolved_model)
    return parsed, resolved_model


def call_openai_chat_text(
    messages: list[dict[str, str]],
    *,
    purpose: str,
    correlation_id: str | None = None,
    model: str | None = None,
    timeout: int | None = None,
) -> tuple[str, str]:
    """
    Skeleton: Chat Completions without ``json_object`` enforcement.

    Not used by production modules in Phase AI-0; provided for future text completions.
    """
    if bool(getattr(settings, "AI_DEMO_MODE", False)):
        from apps.platform_ai.demo_provider import call_demo_chat_text

        return call_demo_chat_text(
            messages=messages,
            purpose=purpose,
            correlation_id=correlation_id,
            model=model,
            timeout=timeout,
        )

    _ = purpose
    cid = correlation_id or new_correlation_id()
    api_key = (getattr(settings, "OPENAI_API_KEY", None) or "").strip()
    if not api_key:
        raise PlatformAIError(
            code=AIErrorCode.AI_NOT_CONFIGURED,
            user_message=safe_user_message_for_code(AIErrorCode.AI_NOT_CONFIGURED),
            admin_message="OPENAI_API_KEY is not set or is blank.",
            correlation_id=cid,
            model=None,
        )
    resolved_model = (model or getattr(settings, "PLATFORM_AI_MODEL", None) or "gpt-4o-mini").strip() or "gpt-4o-mini"
    resolved_timeout = int(timeout if timeout is not None else getattr(settings, "PLATFORM_AI_TIMEOUT", 60))
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    body: dict[str, Any] = {"model": resolved_model, "messages": messages}
    try:
        resp = requests.post(
            OPENAI_CHAT_COMPLETIONS_URL,
            headers=headers,
            json=body,
            timeout=resolved_timeout,
        )
    except requests.Timeout as exc:
        raise PlatformAIError(
            code=AIErrorCode.AI_TIMEOUT,
            user_message=safe_user_message_for_code(AIErrorCode.AI_TIMEOUT),
            admin_message=f"OpenAI request timed out after {resolved_timeout}s.",
            correlation_id=cid,
            model=resolved_model,
        ) from exc
    except requests.RequestException as exc:
        raise PlatformAIError(
            code=AIErrorCode.AI_UPSTREAM,
            user_message=safe_user_message_for_code(AIErrorCode.AI_UPSTREAM),
            admin_message=f"OpenAI request failed: {type(exc).__name__}: {exc}",
            correlation_id=cid,
            model=resolved_model,
        ) from exc
    if resp.status_code == 429:
        raise PlatformAIError(
            code=AIErrorCode.AI_RATE_LIMITED,
            user_message=safe_user_message_for_code(AIErrorCode.AI_RATE_LIMITED),
            admin_message=f"OpenAI HTTP 429: {(resp.text or '')[:800]}",
            correlation_id=cid,
            model=resolved_model,
        )
    if not resp.ok:
        raise PlatformAIError(
            code=AIErrorCode.AI_UPSTREAM,
            user_message=safe_user_message_for_code(AIErrorCode.AI_UPSTREAM),
            admin_message=f"OpenAI HTTP {resp.status_code}: {(resp.text or '')[:800]}",
            correlation_id=cid,
            model=resolved_model,
        )
    try:
        payload = resp.json()
        choice0 = (payload.get("choices") or [])[0]
        msg = choice0.get("message") or {}
        content = msg.get("content")
    except (IndexError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise PlatformAIError(
            code=AIErrorCode.AI_INVALID_OUTPUT,
            user_message=safe_user_message_for_code(AIErrorCode.AI_INVALID_OUTPUT),
            admin_message=f"Malformed OpenAI envelope: {exc}",
            correlation_id=cid,
            model=resolved_model,
        ) from exc
    if not isinstance(content, str):
        raise PlatformAIError(
            code=AIErrorCode.AI_INVALID_OUTPUT,
            user_message=safe_user_message_for_code(AIErrorCode.AI_INVALID_OUTPUT),
            admin_message="Assistant message content was not a string.",
            correlation_id=cid,
            model=resolved_model,
        )
    return content, resolved_model


def raise_schema_error(*, message: str, correlation_id: str, model: str | None) -> None:
    """Helper for future JSON-schema validation steps."""
    raise PlatformAIError(
        code=AIErrorCode.AI_SCHEMA_ERROR,
        user_message=safe_user_message_for_code(AIErrorCode.AI_SCHEMA_ERROR),
        admin_message=message[:4000],
        correlation_id=correlation_id,
        model=model,
    )
