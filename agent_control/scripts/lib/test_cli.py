"""Shared CLI helpers for test collection scripts."""

from __future__ import annotations

import argparse
import sys

from .test_collector import TestCollectionConfig
from .test_presets import format_presets_listing, resolve_test_labels


def add_test_target_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--module",
        action="append",
        default=[],
        metavar="PRESET",
        help="Expand configured module test preset (repeatable)",
    )
    parser.add_argument(
        "--list-presets",
        action="store_true",
        help="List available module test presets and exit",
    )


def has_test_collection_activity(args: argparse.Namespace) -> bool:
    return bool(
        args.check
        or args.makemigrations_check
        or args.tests
        or args.module
    )


def build_test_collection_config(
    args: argparse.Namespace,
    *,
    generated_by: str,
) -> TestCollectionConfig:
    test_labels = resolve_test_labels(explicit_tests=args.tests, modules=args.module)
    return TestCollectionConfig(
        check=args.check,
        makemigrations_check=args.makemigrations_check,
        test_labels=test_labels,
        append=getattr(args, "append_test_output", False) or getattr(args, "append", False),
        fail_fast=args.fail_fast,
        dry_run=getattr(args, "dry_run_tests", False) or getattr(args, "dry_run", False),
        generated_by=generated_by,
    )


def print_presets_and_exit() -> int:
    print(format_presets_listing())
    return 0


def require_test_collection_activity(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int | None:
    if not has_test_collection_activity(args):
        parser.print_help(file=sys.stderr)
        print(
            "\nerror: specify at least one of --check, --makemigrations-check, --tests, or --module",
            file=sys.stderr,
        )
        return 1
    return None
