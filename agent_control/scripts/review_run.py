#!/usr/bin/env python3
"""Run Phase 0 rule-based review for a Dev Control Tower run."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib.paths import resolve_run_dir
from lib.pipeline import execute_review
from lib.rule_checks import Decision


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

    composite = execute_review(run_dir)

    print(f"Decision: {composite.final_decision.value}")
    print(f"Wrote review_decision.md and compact_summary.md to {run_dir}")
    if composite.final_decision == Decision.FIX_REQUIRED:
        print("Wrote next_cursor_prompt.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
