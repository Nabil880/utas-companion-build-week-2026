"""Reviewer backends for Dev Control Tower."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from .git_context import GitContext
from .report_parser import ParsedReport
from .rule_checks import Decision, Finding, aggregate_decision, run_rule_checks


@dataclass
class ReviewResult:
    decision: Decision
    findings: list[Finding]
    reviewer_name: str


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


class LLMReviewer(ReviewerBackend):
    """Placeholder for a future LLM-backed reviewer (Phase 1+)."""

    def review(
        self,
        *,
        original_request: str | None,
        report: ParsedReport | None,
        test_output: str | None,
        git_ctx: GitContext | None,
    ) -> ReviewResult:
        raise NotImplementedError(
            "LLMReviewer is not implemented in Phase 0. Use RuleBasedReviewer."
        )
