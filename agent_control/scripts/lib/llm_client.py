"""OpenAI Chat Completions client for Dev Control Tower (requests-based, no Django)."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Callable

import requests

OPENAI_CHAT_COMPLETIONS_URL = "https://api.openai.com/v1/chat/completions"

DEFAULT_LLM_MODEL = "gpt-4o-mini"
DEFAULT_LLM_TIMEOUT_SECONDS = 90

ChatJsonCaller = Callable[..., dict[str, Any]]


class LLMClientError(Exception):
    pass


def get_openai_api_key() -> str:
    return os.environ.get("OPENAI_API_KEY", "").strip()


def get_llm_model() -> str:
    return os.environ.get("AGENT_CONTROL_LLM_MODEL", DEFAULT_LLM_MODEL).strip() or DEFAULT_LLM_MODEL


def get_llm_timeout() -> int:
    raw = os.environ.get("AGENT_CONTROL_LLM_TIMEOUT", str(DEFAULT_LLM_TIMEOUT_SECONDS)).strip()
    try:
        return max(5, int(raw))
    except ValueError:
        return DEFAULT_LLM_TIMEOUT_SECONDS


def _parse_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise LLMClientError("Model JSON was not an object.")
    return data


def call_openai_chat_json(
    messages: list[dict[str, str]],
    *,
    api_key: str | None = None,
    model: str | None = None,
    timeout: int | None = None,
) -> dict[str, Any]:
    key = (api_key or get_openai_api_key()).strip()
    if not key:
        raise LLMClientError("OPENAI_API_KEY is not set or is blank.")

    resolved_model = (model or get_llm_model()).strip() or DEFAULT_LLM_MODEL
    resolved_timeout = timeout if timeout is not None else get_llm_timeout()

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    body = {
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
        raise LLMClientError(f"OpenAI request timed out after {resolved_timeout}s.") from exc
    except requests.RequestException as exc:
        raise LLMClientError(f"OpenAI request failed: {type(exc).__name__}: {exc}") from exc

    if not resp.ok:
        raise LLMClientError(f"OpenAI HTTP {resp.status_code}: {(resp.text or '')[:800]}")

    try:
        payload = resp.json()
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise LLMClientError(f"Malformed OpenAI response envelope: {exc}") from exc

    if not isinstance(content, str) or not content.strip():
        raise LLMClientError("OpenAI response missing assistant message content.")

    try:
        return _parse_json_object(content)
    except json.JSONDecodeError as exc:
        raise LLMClientError(f"Invalid JSON in model response: {exc}") from exc
