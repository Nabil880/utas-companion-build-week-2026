#!/usr/bin/env python3
"""Collect read-only git context for a Dev Control Tower run."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib.git_context import collect_git_context, write_git_context
from lib.paths import resolve_run_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect git context for a Dev Control Tower run.")
    parser.add_argument(
        "--run",
        required=True,
        help="Path to run folder (e.g. agent_control/runs/my-run-id)",
    )
    parser.add_argument(
        "--max-diff-lines",
        type=int,
        default=500,
        help="Maximum diff lines to include in git_context.md (default: 500)",
    )
    args = parser.parse_args(argv)

    try:
        run_dir = resolve_run_dir(args.run)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1

    ctx = collect_git_context(max_diff_lines=args.max_diff_lines)
    write_git_context(run_dir, ctx)
    print(f"Wrote git context to {run_dir / 'git_context.md'}")
    if ctx.collection_error:
        print(f"Warning: {ctx.collection_error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
