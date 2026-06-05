#!/usr/bin/env python3
"""Run Docker/Django verification commands and capture output for a Control Tower run."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib.paths import resolve_run_dir
from lib.test_collector import (
    build_planned_commands,
    format_test_output_markdown,
    run_display_path,
    run_planned_commands,
    summarize_results,
    write_test_output,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Docker/Django verification commands and write optional_test_output.md."
    )
    parser.add_argument(
        "--run",
        required=True,
        help="Path to run folder (e.g. agent_control/runs/my-run-id)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run: docker compose exec web python manage.py check",
    )
    parser.add_argument(
        "--makemigrations-check",
        action="store_true",
        help="Run: docker compose exec web python manage.py makemigrations --check",
    )
    parser.add_argument(
        "--tests",
        action="append",
        default=[],
        metavar="TEST_LABEL",
        help="Run: docker compose exec web python manage.py test TEST_LABEL (repeatable)",
    )
    parser.add_argument(
        "--append",
        action="store_true",
        help="Append to existing optional_test_output.md instead of overwriting",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print commands that would run; do not execute Docker",
    )
    parser.add_argument(
        "--fail-fast",
        action="store_true",
        help="Stop after the first non-zero exit code",
    )
    args = parser.parse_args(argv)

    if not args.check and not args.makemigrations_check and not args.tests:
        parser.print_help(file=sys.stderr)
        print(
            "\nerror: specify at least one of --check, --makemigrations-check, or --tests",
            file=sys.stderr,
        )
        return 1

    try:
        run_dir = resolve_run_dir(args.run)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1

    planned = build_planned_commands(
        check=args.check,
        makemigrations_check=args.makemigrations_check,
        test_labels=args.tests,
    )

    if args.dry_run:
        print("Dry-run commands:")
        for item in planned:
            print(f"  {item.display}")
        results = run_planned_commands(planned, dry_run=True)
    else:
        results = run_planned_commands(planned, fail_fast=args.fail_fast)

    markdown = format_test_output_markdown(
        run_display_path=run_display_path(run_dir),
        results=results,
        dry_run=args.dry_run,
    )

    if not args.dry_run:
        write_test_output(run_dir, markdown, append=args.append)
        print(f"Wrote {run_dir / 'optional_test_output.md'}")

    total, passed, failed = summarize_results(results, dry_run=args.dry_run)
    if args.dry_run:
        print(f"Commands planned: {total}")
        return 0

    print(f"Commands run: {total}")
    print(f"Passed: {passed}")
    print(f"Failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
