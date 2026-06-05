"""Path helpers for Dev Control Tower runs."""

from __future__ import annotations

from pathlib import Path

AGENT_CONTROL_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = AGENT_CONTROL_DIR.parent
RUNS_DIR = AGENT_CONTROL_DIR / "runs"
TEMPLATES_DIR = AGENT_CONTROL_DIR / "templates"

RUN_INPUT_FILES = (
    "original_request.md",
    "cursor_implementation_report.md",
    "optional_test_output.md",
)

RUN_OUTPUT_FILES = (
    "git_context.md",
    "git_context.json",
    "review_decision.md",
    "compact_summary.md",
    "next_cursor_prompt.md",
)

GOVERNANCE_FILES = (
    "AGENTS.md",
    "docs/ai/NABIL_PRODUCT_DNA.md",
    "docs/ai/UI_CONTRACT.md",
    "docs/ai/DEVELOPMENT_PROTOCOL.md",
    "docs/ai/MODULE_REGISTRY.md",
    "docs/ai/DELIVERY_LEDGER.md",
    "docs/ai/OPEN_BACKLOG.md",
    "docs/ai/SMOKE_TEST_PROTOCOL.md",
)


def resolve_run_dir(run_arg: str | Path) -> Path:
    path = Path(run_arg)
    if not path.is_absolute():
        path = (REPO_ROOT / path).resolve()
    if not path.is_dir():
        raise FileNotFoundError(f"Run folder not found: {path}")
    return path


def run_file(run_dir: Path, name: str) -> Path:
    return run_dir / name


def template_file(name: str) -> Path:
    return TEMPLATES_DIR / name
