"""
OpenAI Chat Completions boundary for Observatory AI (Phase 2D.2).

Uses the OpenAI API only — no OpenRouter, no silent stub fallback.
"""

from __future__ import annotations

import json
import re
from typing import Any

import requests
from django.conf import settings


class ObservatoryAIError(Exception):
    """Raised when the model response is unusable (parse, schema, or transport wrapped)."""


class ObservatoryAIConfigError(Exception):
    """Raised when Observatory AI is not configured (e.g. missing API key)."""


OPENAI_CHAT_COMPLETIONS_URL = "https://api.openai.com/v1/chat/completions"


def parse_observatory_ai_json_text(raw: str) -> dict[str, Any]:
    """
    Parse JSON from model output; tolerate markdown fences and trailing junk.

    Raises ObservatoryAIError if no JSON object can be parsed.
    """
    if not isinstance(raw, str):
        raise ObservatoryAIError("Model response was not text.")
    text = raw.strip()
    if not text:
        raise ObservatoryAIError("Empty model response.")
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ObservatoryAIError(f"Invalid JSON in model response: {exc}") from exc
    if not isinstance(data, dict):
        raise ObservatoryAIError("Model JSON was not an object.")
    return data


def call_observatory_ai_json(
    *,
    messages: list[dict[str, str]],
    purpose: str,
) -> tuple[dict[str, Any], str]:
    """
    Call OpenAI chat completions and return (parsed_json_object, model_used_slug).

    Does not log or persist full prompts. ``purpose`` is for debugging/metadata only.

    Raises:
        ObservatoryAIConfigError: missing API key.
        ObservatoryAIError: HTTP failure, malformed response envelope, or unparseable content.
    """
    if bool(getattr(settings, "AI_DEMO_MODE", False)):
        from apps.platform_ai.demo_provider import observatory_demo_response

        return observatory_demo_response(purpose)

    _ = purpose  # reserved for future logging filters; not sent to API
    api_key = (getattr(settings, "OPENAI_API_KEY", None) or "").strip()
    if not api_key:
        raise ObservatoryAIConfigError(
            "OPENAI_API_KEY is not set; Observatory AI calls are disabled."
        )

    model = (getattr(settings, "OBSERVATORY_OPENAI_MODEL", None) or "gpt-4o-mini").strip()
    if not model:
        model = "gpt-4o-mini"

    timeout = int(getattr(settings, "OBSERVATORY_OPENAI_TIMEOUT", 60))

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "response_format": {"type": "json_object"},
    }

    try:
        resp = requests.post(
            OPENAI_CHAT_COMPLETIONS_URL,
            headers=headers,
            json=body,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise ObservatoryAIError(f"OpenAI request failed: {exc}") from exc

    if not resp.ok:
        raise ObservatoryAIError(f"OpenAI HTTP {resp.status_code}: {(resp.text or '')[:500]}")

    try:
        payload = resp.json()
        choice0 = (payload.get("choices") or [])[0]
        msg = choice0.get("message") or {}
        content = msg.get("content")
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ObservatoryAIError(f"Malformed OpenAI response: {exc}") from exc

    if content is None or (isinstance(content, str) and not str(content).strip()):
        raise ObservatoryAIError("OpenAI response missing assistant message content.")

    parsed = parse_observatory_ai_json_text(str(content))
    return parsed, model
