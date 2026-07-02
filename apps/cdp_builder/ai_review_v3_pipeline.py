"""
CDP AI Review v3 — multi-stage evidence pipeline (Phase AI-5A).
"""

from __future__ import annotations

from typing import Any, Callable

from django.conf import settings

from apps.platform_ai import client as platform_ai_client

from .ai_review_v3_payload import parse_cdp_input_payload
from .ai_review_v3_prompts import (
    build_approver_synthesis_messages,
    build_assessment_alignment_messages,
    build_creator_synthesis_messages,
    build_practical_row_evidence_messages,
    build_resource_suitability_messages,
    build_theory_row_evidence_messages,
)
from .ai_review_v3_schema import (
    BUNDLE_VERSION,
    CDPAIReviewV3ValidationError,
    PRACTICAL_ROW_EVIDENCE_VERSION,
    align_row_evidence_reviews,
    build_review_v3_bundle,
    render_approver_review_v3_to_text,
    render_creator_review_v3_to_text,
    validate_approver_review_v3,
    validate_assessment_alignment_v1,
    validate_creator_review_v3,
    validate_practical_row_evidence_v1,
    validate_resource_suitability_v1,
    validate_theory_row_evidence_v1,
)
from .models import CDPAIReviewJob

JsonCall = Callable[..., tuple[dict[str, Any], str]]


def _cdp_model_and_timeout() -> tuple[str | None, int | None]:
    model = getattr(settings, "CDP_AI_REVIEW_MODEL", None) or getattr(settings, "PLATFORM_AI_MODEL", None)
    timeout = getattr(settings, "CDP_AI_REVIEW_TIMEOUT", None)
    if timeout is None:
        timeout = getattr(settings, "PLATFORM_AI_TIMEOUT", None)
    return model, timeout


def _call_stage(
    messages: list[dict[str, str]],
    *,
    purpose: str,
    call_json: JsonCall | None = None,
) -> tuple[dict[str, Any], str]:
    fn = call_json or platform_ai_client.call_openai_chat_json
    model, timeout = _cdp_model_and_timeout()
    parsed, used_model = fn(
        messages,
        purpose=purpose,
        model=model,
        timeout=timeout,
    )
    return parsed, used_model


def run_cdp_ai_review_v3_pipeline(
    job: CDPAIReviewJob,
    *,
    call_json: JsonCall | None = None,
) -> tuple[dict[str, Any], str, str]:
    """
    Run stages 1–4 (evidence) and stage 5 (synthesis).

    Returns (output_json bundle, full_review_text, model_used).
  """
    payload = job.input_payload_json or {}
    parsed_input = parse_cdp_input_payload(payload)
    purpose = job.purpose
    base_purpose = "cdp_builder_owner_ai_review" if purpose == CDPAIReviewJob.Purpose.OWNER_REVIEW else "cdp_builder_approval_ai_review"

    theory_parsed, model_used = _call_stage(
        build_theory_row_evidence_messages(parsed_input=parsed_input),
        purpose=f"{base_purpose}_theory_rows",
        call_json=call_json,
    )
    if isinstance(theory_parsed.get("row_reviews"), list):
        theory_parsed = {
            **theory_parsed,
            "row_reviews": align_row_evidence_reviews(
                theory_parsed["row_reviews"],
                expected_row_count=parsed_input["theory_row_count"],
                input_rows=parsed_input["weekly_theory_rows"],
                section="theory",
            ),
        }
    theory_evidence = validate_theory_row_evidence_v1(
        theory_parsed,
        expected_row_count=parsed_input["theory_row_count"],
    )

    if parsed_input.get("practical_lab_applicable", True):
        practical_parsed, m2 = _call_stage(
            build_practical_row_evidence_messages(parsed_input=parsed_input),
            purpose=f"{base_purpose}_practical_rows",
            call_json=call_json,
        )
        if isinstance(practical_parsed.get("row_reviews"), list):
            practical_parsed = {
                **practical_parsed,
                "row_reviews": align_row_evidence_reviews(
                    practical_parsed["row_reviews"],
                    expected_row_count=parsed_input["practical_row_count"],
                    input_rows=parsed_input["weekly_practical_rows"],
                    section="practical",
                ),
            }
        practical_evidence = validate_practical_row_evidence_v1(
            practical_parsed,
            expected_row_count=parsed_input["practical_row_count"],
        )
    else:
        m2 = model_used
        practical_evidence = validate_practical_row_evidence_v1(
            {
                "schema_version": PRACTICAL_ROW_EVIDENCE_VERSION,
                "overall_practical_judgement": (
                    "Not applicable — this course type has no lab/practical component."
                ),
                "row_reviews": [],
                "practical_priority_rows": [],
            },
            expected_row_count=0,
        )

    assessment_parsed, m3 = _call_stage(
        build_assessment_alignment_messages(
            parsed_input=parsed_input,
            theory_evidence=theory_evidence,
            practical_evidence=practical_evidence,
        ),
        purpose=f"{base_purpose}_assessment_alignment",
        call_json=call_json,
    )
    assessment_alignment = validate_assessment_alignment_v1(assessment_parsed)

    resource_parsed, m4 = _call_stage(
        build_resource_suitability_messages(parsed_input=parsed_input),
        purpose=f"{base_purpose}_resources",
        call_json=call_json,
    )
    resource_suitability = validate_resource_suitability_v1(resource_parsed)

    if purpose == CDPAIReviewJob.Purpose.APPROVAL_REVIEW:
        creator_context = payload.get("creator_context")
        if not isinstance(creator_context, dict):
            creator_context = None
        synth_parsed, m5 = _call_stage(
            build_approver_synthesis_messages(
                parsed_input=parsed_input,
                theory_evidence=theory_evidence,
                practical_evidence=practical_evidence,
                assessment_alignment=assessment_alignment,
                resource_suitability=resource_suitability,
                creator_context=creator_context,
            ),
            purpose=f"{base_purpose}_approver_synthesis",
            call_json=call_json,
        )
        synthesis = validate_approver_review_v3(synth_parsed)
        full_text = render_approver_review_v3_to_text(synthesis)
    else:
        synth_parsed, m5 = _call_stage(
            build_creator_synthesis_messages(
                parsed_input=parsed_input,
                theory_evidence=theory_evidence,
                practical_evidence=practical_evidence,
                assessment_alignment=assessment_alignment,
                resource_suitability=resource_suitability,
            ),
            purpose=f"{base_purpose}_creator_synthesis",
            call_json=call_json,
        )
        synthesis = validate_creator_review_v3(synth_parsed)
        full_text = render_creator_review_v3_to_text(synthesis)

    model_used_final = m5 or m4 or m3 or m2 or model_used
    bundle = build_review_v3_bundle(
        purpose=purpose,
        course_code=parsed_input["course_code"],
        course_title=parsed_input["course_title"],
        model_used=model_used_final,
        theory_evidence=theory_evidence,
        practical_evidence=practical_evidence,
        assessment_alignment=assessment_alignment,
        resource_suitability=resource_suitability,
        synthesis=synthesis,
    )
    if bundle.get("schema_version") != BUNDLE_VERSION:
        _fail_bundle_schema()
    return bundle, full_text, model_used_final


def _fail_bundle_schema() -> None:
    raise CDPAIReviewV3ValidationError("Internal bundle schema_version mismatch.")
