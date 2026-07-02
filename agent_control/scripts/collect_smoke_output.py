#!/usr/bin/env python3
"""Run host-side Playwright smoke tests and capture output for a Control Tower run."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib.paths import resolve_run_dir
from lib.smoke_collector import (
    DEFAULT_BASE_URL,
    SmokeCollectionConfig,
    UnsafeSmokeBaseUrlError,
    collect_smoke_for_run,
)
from lib.smoke_presets import UnknownSmokePresetError, UnknownSmokeRoleError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Playwright smoke tests and write optional_smoke_output.md."
    )
    parser.add_argument(
        "--run",
        required=True,
        help="Path to run folder (e.g. agent_control/runs/my-run-id)",
    )
    parser.add_argument(
        "--smoke",
        required=True,
        metavar="PRESET",
        help="Smoke preset from agent_control/smoke_presets.json",
    )
    parser.add_argument(
        "--role",
        required=True,
        metavar="PERSONA",
        help="Role persona (lecturer, pc, registrar, hr, hou)",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"App base URL (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned Playwright command without executing",
    )
    parser.add_argument(
        "--fail-fast",
        action="store_true",
        help="Reserved for future multi-preset runs; passed through to config",
    )
    args = parser.parse_args(argv)

    allow_remote = os.getenv("SMOKE_ALLOW_REMOTE_BASE_URL", "").strip() == "1"

    try:
        run_dir = resolve_run_dir(args.run)
        config = SmokeCollectionConfig(
            preset_name=args.smoke,
            role=args.role,
            base_url=args.base_url,
            dry_run=args.dry_run,
            fail_fast=args.fail_fast,
            allow_remote_base_url=allow_remote,
            generated_by="collect_smoke_output.py",
        )
        result = collect_smoke_for_run(run_dir, config)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (UnknownSmokePresetError, UnknownSmokeRoleError, UnsafeSmokeBaseUrlError) as exc:
        print(exc, file=sys.stderr)
        return 1

    if args.dry_run:
        print("Dry-run smoke command:")
        print(f"  {result.command_display}")
        print(f"Preset: {result.preset_name}")
        print(f"Role: {result.role}")
        print(f"Base URL: {result.base_url}")
        return 0

    if result.output_written:
        print(f"Wrote {run_dir / 'optional_smoke_output.md'}")
    print(f"Smoke preset: {result.preset_name}")
    print(f"Role: {result.role}")
    print(f"Screenshots: {len(result.screenshot_paths)}")
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
