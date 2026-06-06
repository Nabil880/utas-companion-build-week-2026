"""Validate and parse LLM review JSON payloads."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .rule_checks import Decision

ALLOWED_DECISIONS = {d.value for d in Decision}
ALLOWED_CONFIDENCE = {"low", "medium", "high"}
ALLOWED_FINDING_SEVERITIES = {"info", "warning", "error", "human_review"}


@dataclass
class LLMFinding:
    severity: str
    code: str
    message: str
    evidence: str = ""


@dataclass
class LLMReviewPayload:
    decision: Decision
    confidence: str
    summary: str
    findings: list[LLMFinding] = field(default_factory=list)
    next_cursor_prompt_notes: list[str] = field(default_factory=list)
    human_review_reason: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class LLMReviewValidationError(ValueError):
    pass


def _require_str(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise LLMReviewValidationError(f"Missing or invalid string field: {key}")
    return value.strip()


def _parse_findings(raw_findings: Any) -> list[LLMFinding]:
    if raw_findings is None:
        return []
    if not isinstance(raw_findings, list):
        raise LLMReviewValidationError("findings must be a list")
    findings: list[LLMFinding] = []
    for item in raw_findings:
        if not isinstance(item, dict):
            raise LLMReviewValidationError("each finding must be an object")
        severity = item.get("severity")
        if severity not in ALLOWED_FINDING_SEVERITIES:
            raise LLMReviewValidationError(f"invalid finding severity: {severity!r}")
        code = item.get("code")
        message = item.get("message")
        if not isinstance(code, str) or not code.strip():
            raise LLMReviewValidationError("finding.code must be a non-empty string")
        if not isinstance(message, str) or not message.strip():
            raise LLMReviewValidationError("finding.message must be a non-empty string")
        evidence = item.get("evidence", "")
        if evidence is not None and not isinstance(evidence, str):
            raise LLMReviewValidationError("finding.evidence must be a string")
        findings.append(
            LLMFinding(
                severity=str(severity),
                code=code.strip(),
                message=message.strip(),
                evidence=(evidence or "").strip(),
            )
        )
    return findings


def _parse_string_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise LLMReviewValidationError(f"{field_name} must be a list")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise LLMReviewValidationError(f"{field_name} items must be non-empty strings")
        out.append(item.strip())
    return out


def parse_llm_review_payload(data: dict[str, Any]) -> LLMReviewPayload:
    if not isinstance(data, dict):
        raise LLMReviewValidationError("LLM output must be a JSON object")

    decision_raw = _require_str(data, "decision").upper()
    if decision_raw not in ALLOWED_DECISIONS:
        raise LLMReviewValidationError(f"invalid decision: {decision_raw!r}")

    confidence = _require_str(data, "confidence").lower()
    if confidence not in ALLOWED_CONFIDENCE:
        raise LLMReviewValidationError(f"invalid confidence: {confidence!r}")

    summary = _require_str(data, "summary")
    findings = _parse_findings(data.get("findings"))
    notes = _parse_string_list(data.get("next_cursor_prompt_notes"), "next_cursor_prompt_notes")
    human_review_reason = data.get("human_review_reason", "")
    if human_review_reason is not None and not isinstance(human_review_reason, str):
        raise LLMReviewValidationError("human_review_reason must be a string")

    return LLMReviewPayload(
        decision=Decision(decision_raw),
        confidence=confidence,
        summary=summary,
        findings=findings,
        next_cursor_prompt_notes=notes,
        human_review_reason=(human_review_reason or "").strip(),
        raw=data,
    )
