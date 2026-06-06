"""Shared collect + review pipeline for Dev Control Tower scripts."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .decision_writer import write_compact_summary, write_next_cursor_prompt, write_review_decision
from .git_context import GitContext, collect_git_context, load_git_context, write_git_context
from .paths import REPO_ROOT, run_file
from .report_parser import parse_implementation_report
from .reviewer_backend import ReviewResult, RuleBasedReviewer
from .rule_checks import Decision
from .test_collector import TestCollectionConfig, TestCollectionResult, collect_tests_for_run


@dataclass
class ReviewArtifacts:
    run_dir: Path
    run_id: str
    result: ReviewResult
    git_exit_code: int
    git_refreshed: bool

    @property
    def decision(self) -> Decision:
        return self.result.decision

    @property
    def run_display_path(self) -> str:
        try:
            return self.run_dir.relative_to(REPO_ROOT).as_posix()
        except ValueError:
            return self.run_dir.as_posix()

    def output_path(self, filename: str) -> str:
        return f"{self.run_display_path}/{filename}"


@dataclass
class FullRunArtifacts:
    review: ReviewArtifacts
    test_collection: TestCollectionResult | None = None


def _read_optional(path: Path) -> str | None:
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return None


def refresh_git_context(run_dir: Path, *, max_diff_lines: int = 500) -> tuple[GitContext, int]:
    """Collect git state and write git_context.* into the run folder."""
    ctx = collect_git_context(max_diff_lines=max_diff_lines)
    write_git_context(run_dir, ctx)
    git_exit_code = 2 if ctx.collection_error else 0
    return ctx, git_exit_code


def execute_review(run_dir: Path) -> ReviewResult:
    """Run Phase 0 rule checks and write review artifacts into the run folder."""
    run_id = run_dir.name
    original_request = _read_optional(run_file(run_dir, "original_request.md"))
    report_text = _read_optional(run_file(run_dir, "cursor_implementation_report.md"))
    test_output = _read_optional(run_file(run_dir, "optional_test_output.md"))
    git_ctx = load_git_context(run_dir)

    report = parse_implementation_report(report_text) if report_text else None
    reviewer = RuleBasedReviewer()
    result = reviewer.review(
        original_request=original_request,
        report=report,
        test_output=test_output,
        git_ctx=git_ctx,
    )

    write_review_decision(
        run_dir,
        run_id=run_id,
        decision=result.decision,
        findings=result.findings,
        reviewer=result.reviewer_name,
    )
    write_compact_summary(
        run_dir,
        run_id=run_id,
        decision=result.decision,
        findings=result.findings,
    )
    write_next_cursor_prompt(
        run_dir,
        run_id=run_id,
        decision=result.decision,
        findings=result.findings,
        original_request=original_request or "",
    )
    return result


def run_full_review(
    run_dir: Path,
    *,
    refresh_git: bool = True,
    max_diff_lines: int = 500,
    test_collection: TestCollectionConfig | None = None,
) -> FullRunArtifacts:
    """Optionally collect tests, refresh git context, and execute the review pipeline."""
    test_result: TestCollectionResult | None = None
    if test_collection is not None:
        test_result = collect_tests_for_run(run_dir, test_collection)
        if test_collection.dry_run:
            print("Dry-run commands:")
            for result in test_result.results:
                print(f"  {result.display}")

    git_exit_code = 0
    git_refreshed = False
    if refresh_git:
        _, git_exit_code = refresh_git_context(run_dir, max_diff_lines=max_diff_lines)
        git_refreshed = True

    result = execute_review(run_dir)
    review_artifacts = ReviewArtifacts(
        run_dir=run_dir,
        run_id=run_dir.name,
        result=result,
        git_exit_code=git_exit_code,
        git_refreshed=git_refreshed,
    )
    return FullRunArtifacts(review=review_artifacts, test_collection=test_result)


def resolve_exit_code(artifacts: FullRunArtifacts) -> int:
    if artifacts.test_collection is not None and artifacts.test_collection.exit_code != 0:
        return artifacts.test_collection.exit_code
    if artifacts.review.git_refreshed and artifacts.review.git_exit_code == 2:
        return 2
    return 0


def format_terminal_summary(artifacts: ReviewArtifacts) -> str:
    """Compact multi-line terminal summary after a review run."""
    lines = [
        f"Decision: {artifacts.decision.value}",
        f"Run: {artifacts.run_display_path}",
        f"Summary: {artifacts.output_path('compact_summary.md')}",
        f"Decision file: {artifacts.output_path('review_decision.md')}",
    ]
    if artifacts.decision == Decision.FIX_REQUIRED:
        lines.append(f"Next prompt: {artifacts.output_path('next_cursor_prompt.md')}")
    else:
        lines.append("Next prompt: not generated")
    return "\n".join(lines)


def format_test_collection_terminal_summary(test_collection: TestCollectionResult) -> list[str]:
    if test_collection.dry_run:
        return [
            "Test output: (dry-run; optional_test_output.md not updated)",
            f"Commands planned: {test_collection.total}",
            f"Passed: {test_collection.passed}",
            f"Failed: {test_collection.failed}",
        ]
    return [
        f"Test output: {test_collection.run_display_path}/optional_test_output.md",
        f"Commands run: {test_collection.total}",
        f"Passed: {test_collection.passed}",
        f"Failed: {test_collection.failed}",
    ]


def format_combined_terminal_summary(artifacts: FullRunArtifacts) -> str:
    lines: list[str] = []
    if artifacts.test_collection is not None:
        lines.extend(format_test_collection_terminal_summary(artifacts.test_collection))
        lines.append("")
    lines.append(format_terminal_summary(artifacts.review))
    return "\n".join(lines)
