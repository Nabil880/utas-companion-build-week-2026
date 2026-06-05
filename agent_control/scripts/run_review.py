#!/usr/bin/env python3
"""Collect git context and run Phase 0 review in one command."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib.paths import resolve_run_dir
from lib.pipeline import format_terminal_summary, run_full_review


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Collect git context and run a Dev Control Tower review (Phase 0)."
    )
    parser.add_argument(
        "--run",
        required=True,
        help="Path to run folder (e.g. agent_control/runs/my-run-id)",
    )
    parser.add_argument(
        "--no-git",
        action="store_true",
        help="Skip git context refresh; review using existing git_context files",
    )
    parser.add_argument(
        "--print-summary",
        action="store_true",
        help="Print compact_summary.md after the review",
    )
    parser.add_argument(
        "--max-diff-lines",
        type=int,
        default=500,
        help="Maximum diff lines when refreshing git context (default: 500)",
    )
    args = parser.parse_args(argv)

    try:
        run_dir = resolve_run_dir(args.run)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1

    artifacts = run_full_review(
        run_dir,
        refresh_git=not args.no_git,
        max_diff_lines=args.max_diff_lines,
    )

    if artifacts.git_refreshed and artifacts.git_exit_code == 2:
        git_ctx_path = run_dir / "git_context.md"
        print(f"Warning: git context collection issue (see {git_ctx_path.name})", file=sys.stderr)

    print(format_terminal_summary(artifacts))

    if args.print_summary:
        summary_path = run_dir / "compact_summary.md"
        if summary_path.is_file():
            summary_text = summary_path.read_text(encoding="utf-8")
            print()
            print(summary_text, end="" if summary_text.endswith("\n") else "\n")
        else:
            print(f"Warning: {summary_path} not found", file=sys.stderr)

    return artifacts.git_exit_code if artifacts.git_refreshed else 0


if __name__ == "__main__":
    raise SystemExit(main())
