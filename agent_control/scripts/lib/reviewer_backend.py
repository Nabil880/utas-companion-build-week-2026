"""Reviewer backends for Dev Control Tower."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable

from .git_context import GitContext
from .llm_client import ChatJsonCaller, LLMClientError, call_openai_chat_json, get_llm_model, get_openai_api_key
from .llm_context import build_llm_context_bundle
from .llm_review_schema import LLMReviewPayload, LLMReviewValidationError, parse_llm_review_payload
from .report_parser import ParsedReport
from .rule_checks import Decision, Finding, aggregate_decision, run_rule_checks

LLM_SYSTEM_PROMPT = """You are the Dev Control Tower implementation reviewer for UTAS Companion.
Review the provided run context against UTAS governance and product rules.
Return ONLY valid JSON matching this schema:
{
  "decision": "ACCEPTED" | "FIX REQUIRED" | "HUMAN REVIEW REQUIRED",
  "confidence": "low" | "medium" | "high",
  "summary": "short explanation",
  "findings": [
    {"severity": "info|warning|error|human_review", "code": "CODE", "message": "...", "evidence": "..."}
  ],
  "next_cursor_prompt_notes": ["only when FIX REQUIRED"],
  "human_review_reason": "only when HUMAN REVIEW REQUIRED or useful context"
}
Be conservative. Do not approve scope creep, missing tests, migration mismatches, UI contract violations,
or missing audit notes for workflow changes. This is advisory only — not an auto-merge authority.
"""


@dataclass
class ReviewResult:
    decision: Decision
    findings: list[Finding]
    reviewer_name: str


@dataclass
class CompositeReviewResult:
    final_decision: Decision
    final_findings: list[Finding]
    reviewer_name: str
    reviewer_mode: str
    rule_based_decision: Decision
    rule_based_findings: list[Finding]
    llm_payload: LLMReviewPayload | None = None
    llm_suggested_decision: Decision | None = None
    llm_fallback_reason: str | None = None
    llm_context_bundle: dict[str, str] = field(default_factory=dict)


class ReviewerBackend(ABC):
    @abstractmethod
    def review(
        self,
        *,
        original_request: str | None,
        report: ParsedReport | None,
        test_output: str | None,
        git_ctx: GitContext | None,
    ) -> ReviewResult:
        raise NotImplementedError


class RuleBasedReviewer(ReviewerBackend):
    def review(
        self,
        *,
        original_request: str | None,
        report: ParsedReport | None,
        test_output: str | None,
        git_ctx: GitContext | None,
    ) -> ReviewResult:
        findings = run_rule_checks(
            original_request=original_request,
            report=report,
            test_output=test_output,
            git_ctx=git_ctx,
        )
        return ReviewResult(
            decision=aggregate_decision(findings),
            findings=findings,
            reviewer_name="RuleBasedReviewer",
        )


def merge_decisions_conservatively(rule_decision: Decision, llm_decision: Decision) -> Decision:
    if rule_decision == Decision.HUMAN_REVIEW_REQUIRED:
        return Decision.HUMAN_REVIEW_REQUIRED
    if rule_decision == Decision.FIX_REQUIRED:
        if llm_decision == Decision.ACCEPTED:
            return Decision.FIX_REQUIRED
        return llm_decision
    return llm_decision


class LLMReviewer:
    def __init__(self, *, chat_json_caller: ChatJsonCaller | None = None) -> None:
        self._chat_json = chat_json_caller or call_openai_chat_json

    def review(
        self,
        *,
        context_bundle: dict[str, str],
        rule_decision: Decision,
        rule_findings: list[Finding],
    ) -> LLMReviewPayload:
        user_content = (
            "Review this Dev Control Tower run.\n\n"
            f"Rule-based decision: {rule_decision.value}\n\n"
            f"Rule-based findings:\n{context_bundle.get('rule_based_findings', '')}\n\n"
            "Context bundle JSON:\n"
            f"{json.dumps(context_bundle, indent=2)}"
        )
        messages = [
            {"role": "system", "content": LLM_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]
        raw = self._chat_json(messages, model=get_llm_model())
        return parse_llm_review_payload(raw)


class CompositeReviewer:
    """Run rule-based review first, optionally enrich with LLM, merge conservatively."""

    def __init__(self, *, chat_json_caller: ChatJsonCaller | None = None) -> None:
        self._rule_reviewer = RuleBasedReviewer()
        self._llm_reviewer = LLMReviewer(chat_json_caller=chat_json_caller)

    def review(
        self,
        *,
        original_request: str | None,
        report: ParsedReport | None,
        test_output: str | None,
        git_ctx: GitContext | None,
        git_context_md: str | None = None,
        use_llm: bool = False,
    ) -> CompositeReviewResult:
        rule_result = self._rule_reviewer.review(
            original_request=original_request,
            report=report,
            test_output=test_output,
            git_ctx=git_ctx,
        )

        if not use_llm:
            return CompositeReviewResult(
                final_decision=rule_result.decision,
                final_findings=rule_result.findings,
                reviewer_name=rule_result.reviewer_name,
                reviewer_mode="Rule-based only",
                rule_based_decision=rule_result.decision,
                rule_based_findings=rule_result.findings,
            )

        if not get_openai_api_key():
            return CompositeReviewResult(
                final_decision=rule_result.decision,
                final_findings=rule_result.findings,
                reviewer_name="RuleBasedReviewer",
                reviewer_mode="Rule-based only",
                rule_based_decision=rule_result.decision,
                rule_based_findings=rule_result.findings,
                llm_fallback_reason="OPENAI_API_KEY is not set; fell back to rule-based review.",
            )

        context_bundle = build_llm_context_bundle(
            original_request=original_request,
            report=report,
            test_output=test_output,
            git_ctx=git_ctx,
            git_context_md=git_context_md,
            rule_decision=rule_result.decision,
            rule_findings=rule_result.findings,
        )

        try:
            llm_payload = self._llm_reviewer.review(
                context_bundle=context_bundle,
                rule_decision=rule_result.decision,
                rule_findings=rule_result.findings,
            )
        except (LLMClientError, LLMReviewValidationError) as exc:
            return CompositeReviewResult(
                final_decision=rule_result.decision,
                final_findings=rule_result.findings,
                reviewer_name="RuleBasedReviewer",
                reviewer_mode="Rule-based only",
                rule_based_decision=rule_result.decision,
                rule_based_findings=rule_result.findings,
                llm_fallback_reason=str(exc),
                llm_context_bundle=context_bundle,
            )

        final_decision = merge_decisions_conservatively(rule_result.decision, llm_payload.decision)
        return CompositeReviewResult(
            final_decision=final_decision,
            final_findings=rule_result.findings,
            reviewer_name="CompositeReviewer (Rule-based + LLM)",
            reviewer_mode="Rule-based + LLM",
            rule_based_decision=rule_result.decision,
            rule_based_findings=rule_result.findings,
            llm_payload=llm_payload,
            llm_suggested_decision=llm_payload.decision,
            llm_context_bundle=context_bundle,
        )
