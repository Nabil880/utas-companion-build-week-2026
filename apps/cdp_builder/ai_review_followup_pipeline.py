"""CDP AI Review follow-up pipeline — single comparison call (Phase 5)."""

from __future__ import annotations

from typing import Any, Callable

from django.conf import settings

from apps.platform_ai import client as platform_ai_client

from .ai_baseline import get_cdp_ai_baseline
from .ai_review_followup_prompts import build_followup_review_messages, parse_followup_job_input
from .ai_review_followup_schema import (
    CDPAIFollowUpValidationError,
    build_followup_bundle,
    render_followup_review_to_text,
    validate_followup_review_v1,
)
from .models import CDPAIReviewJob

JsonCall = Callable[..., tuple[dict[str, Any], str]]


def _cdp_model_and_timeout() -> tuple[str | None, int | None]:
    model = getattr(settings, "CDP_AI_REVIEW_MODEL", None) or getattr(settings, "PLATFORM_AI_MODEL", None)
    timeout = getattr(settings, "CDP_AI_REVIEW_TIMEOUT", None)
    if timeout is None:
        timeout = getattr(settings, "PLATFORM_AI_TIMEOUT", None)
    return model, timeout


def run_cdp_ai_followup_pipeline(
    job: CDPAIReviewJob,
    *,
    call_json: JsonCall | None = None,
) -> tuple[dict[str, Any], str, str]:
    """
    Compare current CDP against the immutable stored first-review output.

    Returns (output_json bundle, full_review_text, model_used).
    """
    baseline = get_cdp_ai_baseline(job.cdp_document)
    if baseline is None:
        raise CDPAIFollowUpValidationError("No stored first review exists for follow-up comparison.")

    payload = job.input_payload_json or {}
    parsed_current = parse_followup_job_input(payload)
    messages = build_followup_review_messages(
        baseline_output_json=baseline.baseline_output_json or {},
        parsed_current=parsed_current,
    )

    fn = call_json or platform_ai_client.call_openai_chat_json
    model, timeout = _cdp_model_and_timeout()
    parsed, used_model = fn(
        messages,
        purpose="cdp_builder_owner_ai_followup_review",
        model=model,
        timeout=timeout,
    )
    validated = validate_followup_review_v1(parsed)
    bundle = build_followup_bundle(
        followup_review=validated,
        model_used=used_model or "",
        baseline_id=baseline.pk,
    )
    text = render_followup_review_to_text(validated)
    return bundle, text, used_model or ""
