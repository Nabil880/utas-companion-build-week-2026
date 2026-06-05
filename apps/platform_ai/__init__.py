"""OpenAI-first shared AI foundation (Phase AI-0+). CDP AI reviews use this package (Phase AI-1); OpenRouter remains on Course Audit / Advising until migrated."""

from apps.platform_ai.client import (
    admin_diagnostic_payload,
    call_openai_chat_json,
    call_openai_chat_text,
    new_correlation_id,
    raise_schema_error,
    safe_user_message_for_code,
)
from apps.platform_ai.errors import AIErrorCode, PlatformAIError

__all__ = [
    "AIErrorCode",
    "PlatformAIError",
    "admin_diagnostic_payload",
    "call_openai_chat_json",
    "call_openai_chat_text",
    "new_correlation_id",
    "raise_schema_error",
    "safe_user_message_for_code",
]
