#!/usr/bin/env python3
"""Scaffold a new Dev Control Tower run folder from templates."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib.paths import RUNS_DIR, TEMPLATES_DIR, template_file


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "run"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a new Dev Control Tower run folder.")
    parser.add_argument("--id", required=True, help="Run identifier (folder name under agent_control/runs/)")
    parser.add_argument("--title", required=True, help="Short human title for the run")
    args = parser.parse_args(argv)

    run_id = _slugify(args.id) if args.id != _slugify(args.id) else args.id.strip()
    if not re.fullmatch(r"[a-zA-Z0-9._-]+", run_id):
        print("Run id must contain only letters, numbers, dots, underscores, and hyphens.", file=sys.stderr)
        return 1

    run_dir = RUNS_DIR / run_id
    if run_dir.exists():
        print(f"Run folder already exists: {run_dir}", file=sys.stderr)
        return 1

    run_dir.mkdir(parents=True)

    mappings = {
        "original_request_template.md": "original_request.md",
        "cursor_implementation_report_template.md": "cursor_implementation_report.md",
        "optional_test_output_template.md": "optional_test_output.md",
    }
    for template_name, output_name in mappings.items():
        src = template_file(template_name)
        dst = run_dir / output_name
        if src.is_file():
            content = src.read_text(encoding="utf-8")
            content = content.replace("{{RUN_ID}}", run_id).replace("{{TITLE}}", args.title)
            dst.write_text(content, encoding="utf-8")
        else:
            dst.write_text(f"# {output_name}\n\n", encoding="utf-8")

    readme = run_dir / "README.txt"
    readme.write_text(
        f"Run: {run_id}\nTitle: {args.title}\n\n"
        "Next steps:\n"
        "1. Edit original_request.md\n"
        "2. Paste Cursor report into cursor_implementation_report.md\n"
        "3. Paste test output into optional_test_output.md\n"
        "4. python agent_control/scripts/collect_git_context.py --run agent_control/runs/"
        f"{run_id}\n"
        "5. python agent_control/scripts/review_run.py --run agent_control/runs/"
        f"{run_id}\n",
        encoding="utf-8",
    )

    print(f"Created run folder: {run_dir.relative_to(RUNS_DIR.parent.parent)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
