#!/usr/bin/env python3
"""Collect git context and run Phase 0 review in one command."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib.paths import resolve_run_dir
from lib.pipeline import format_combined_terminal_summary, resolve_exit_code, run_full_review
from lib.run_metadata import RunInvocationMetadata
from lib.test_cli import add_test_target_arguments, build_test_collection_config, print_presets_and_exit
from lib.test_collector import has_test_commands
from lib.test_presets import UnknownModulePresetError, resolve_test_labels


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Collect git context and run a Dev Control Tower review (Phase 0)."
    )
    parser.add_argument(
        "--run",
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
    parser.add_argument(
        "--collect-tests",
        action="store_true",
        help="Collect Docker/Django verification output before review",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="With --collect-tests: run docker compose exec web python manage.py check",
    )
    parser.add_argument(
        "--makemigrations-check",
        action="store_true",
        help="With --collect-tests: run docker compose exec web python manage.py makemigrations --check",
    )
    parser.add_argument(
        "--tests",
        action="append",
        default=[],
        metavar="TEST_LABEL",
        help="With --collect-tests: run manage.py test TEST_LABEL (repeatable)",
    )
    add_test_target_arguments(parser)
    parser.add_argument(
        "--append-test-output",
        action="store_true",
        help="With --collect-tests: append to optional_test_output.md",
    )
    parser.add_argument(
        "--fail-fast",
        action="store_true",
        help="With --collect-tests: stop after the first non-zero test command",
    )
    parser.add_argument(
        "--dry-run-tests",
        action="store_true",
        help="With --collect-tests: print planned test commands without executing Docker",
    )
    parser.add_argument(
        "--llm",
        action="store_true",
        help="Enable optional LLM review enrichment (requires OPENAI_API_KEY)",
    )
    args = parser.parse_args(argv)

    if args.list_presets:
        return print_presets_and_exit()

    if not args.run:
        parser.error("--run is required unless --list-presets is used")

    test_collection = None
    if args.collect_tests:
        if not (args.check or args.makemigrations_check or args.tests or args.module):
            parser.print_help(file=sys.stderr)
            print(
                "\nerror: --collect-tests requires at least one of --check, "
                "--makemigrations-check, --tests, or --module",
                file=sys.stderr,
            )
            return 1
        try:
            test_collection = build_test_collection_config(
                args,
                generated_by="collect_test_output.py (via run_review.py)",
            )
        except UnknownModulePresetError as exc:
            print(exc, file=sys.stderr)
            return 1
        if not has_test_commands(test_collection):
            parser.print_help(file=sys.stderr)
            print(
                "\nerror: --collect-tests requires at least one of --check, "
                "--makemigrations-check, --tests, or --module",
                file=sys.stderr,
            )
            return 1

    try:
        run_dir = resolve_run_dir(args.run)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1

    if test_collection is not None:
        resolved_test_labels = test_collection.test_labels
    elif args.tests or args.module:
        resolved_test_labels = resolve_test_labels(explicit_tests=args.tests, modules=args.module)
    else:
        resolved_test_labels = ()

    invocation = RunInvocationMetadata(
        run_id=run_dir.name,
        collect_tests=args.collect_tests,
        modules=tuple(args.module),
        test_labels=tuple(resolved_test_labels),
        check=args.check,
        makemigrations_check=args.makemigrations_check,
        llm_requested=args.llm,
        no_git=args.no_git,
        dry_run_tests=args.dry_run_tests,
        append_test_output=args.append_test_output,
        fail_fast=args.fail_fast,
    )

    artifacts = run_full_review(
        run_dir,
        refresh_git=not args.no_git,
        max_diff_lines=args.max_diff_lines,
        test_collection=test_collection,
        use_llm=args.llm,
        invocation=invocation,
    )

    if artifacts.review.git_refreshed and artifacts.review.git_exit_code == 2:
        git_ctx_path = run_dir / "git_context.md"
        print(f"Warning: git context collection issue (see {git_ctx_path.name})", file=sys.stderr)

    print(format_combined_terminal_summary(artifacts))

    if args.print_summary:
        summary_path = run_dir / "compact_summary.md"
        if summary_path.is_file():
            summary_text = summary_path.read_text(encoding="utf-8")
            print()
            print(summary_text, end="" if summary_text.endswith("\n") else "\n")
        else:
            print(f"Warning: {summary_path} not found", file=sys.stderr)

    return resolve_exit_code(artifacts)


if __name__ == "__main__":
    raise SystemExit(main())
