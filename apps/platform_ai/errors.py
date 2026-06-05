from __future__ import annotations

from enum import Enum


class AIErrorCode(str, Enum):
    """Stable codes for platform AI failures (logs, support, future UI mapping)."""

    AI_NOT_CONFIGURED = "AI_NOT_CONFIGURED"
    AI_TIMEOUT = "AI_TIMEOUT"
    AI_RATE_LIMITED = "AI_RATE_LIMITED"
    AI_UPSTREAM = "AI_UPSTREAM"
    AI_INVALID_OUTPUT = "AI_INVALID_OUTPUT"
    AI_SCHEMA_ERROR = "AI_SCHEMA_ERROR"
    AI_SCHEMA_VALIDATION_FAILED = "AI_SCHEMA_VALIDATION_FAILED"
    AI_UNKNOWN = "AI_UNKNOWN"


DEFAULT_USER_MESSAGES: dict[AIErrorCode, str] = {
    AIErrorCode.AI_NOT_CONFIGURED: (
        "AI assistance is not configured for this environment. Please contact your administrator."
    ),
    AIErrorCode.AI_TIMEOUT: (
        "The AI service took too long to respond. Please try again in a few minutes."
    ),
    AIErrorCode.AI_RATE_LIMITED: (
        "The AI service is temporarily busy. Please wait a moment and try again."
    ),
    AIErrorCode.AI_UPSTREAM: (
        "The AI service reported an error. If this continues, contact your administrator."
    ),
    AIErrorCode.AI_INVALID_OUTPUT: (
        "The AI returned an unexpected response. Please try again or contact support if it persists."
    ),
    AIErrorCode.AI_SCHEMA_ERROR: (
        "The AI response did not match the expected structure. Please try again or contact support."
    ),
    AIErrorCode.AI_SCHEMA_VALIDATION_FAILED: (
        "The AI response did not match the expected structure. Please try again or contact support."
    ),
    AIErrorCode.AI_UNKNOWN: (
        "Something went wrong while contacting the AI service. Please try again later."
    ),
}


class PlatformAIError(Exception):
    """
    Raised by ``apps.platform_ai.client`` on OpenAI transport or parse failures.

    ``user_message`` is safe for staff-facing surfaces; ``admin_message`` may include
    truncated provider hints and must never contain API keys.
    """

    def __init__(
        self,
        *,
        code: AIErrorCode,
        user_message: str,
        admin_message: str,
        correlation_id: str,
        provider: str = "openai",
        model: str | None = None,
    ) -> None:
        self.code = code
        self.user_message = user_message
        self.admin_message = admin_message
        self.correlation_id = correlation_id
        self.provider = provider
        self.model = model
        super().__init__(user_message)
