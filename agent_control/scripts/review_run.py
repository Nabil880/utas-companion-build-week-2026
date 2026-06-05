#!/usr/bin/env python3
"""Run Phase 0 rule-based review for a Dev Control Tower run."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib.decision_writer import write_compact_summary, write_next_cursor_prompt, write_review_decision
from lib.git_context import load_git_context
from lib.paths import resolve_run_dir, run_file
from lib.report_parser import parse_implementation_report
from lib.reviewer_backend import RuleBasedReviewer


def _read_optional(path: Path) -> str | None:
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Review a Dev Control Tower run (Phase 0 rules).")
    parser.add_argument(
        "--run",
        required=True,
        help="Path to run folder (e.g. agent_control/runs/my-run-id)",
    )
    args = parser.parse_args(argv)

    try:
        run_dir = resolve_run_dir(args.run)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1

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

    print(f"Decision: {result.decision.value}")
    print(f"Wrote review_decision.md and compact_summary.md to {run_dir}")
    if result.decision.value == "FIX REQUIRED":
        print(f"Wrote next_cursor_prompt.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
