"""Docker/Django test output collection for Dev Control Tower runs."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .paths import REPO_ROOT

CommandRunner = Callable[[list[str], Path], "CommandResult"]

OUTPUT_FILENAME = "optional_test_output.md"


@dataclass(frozen=True)
class PlannedCommand:
    label: str
    argv: list[str]

    @property
    def display(self) -> str:
        return " ".join(self.argv)


@dataclass
class CommandResult:
    label: str
    display: str
    exit_code: int
    output: str
    skipped: bool = False


def build_planned_commands(
    *,
    check: bool = False,
    makemigrations_check: bool = False,
    test_labels: list[str] | None = None,
) -> list[PlannedCommand]:
    commands: list[PlannedCommand] = []
    if check:
        commands.append(
            PlannedCommand(
                label="manage.py check",
                argv=["docker", "compose", "exec", "web", "python", "manage.py", "check"],
            )
        )
    if makemigrations_check:
        commands.append(
            PlannedCommand(
                label="manage.py makemigrations --check",
                argv=[
                    "docker",
                    "compose",
                    "exec",
                    "web",
                    "python",
                    "manage.py",
                    "makemigrations",
                    "--check",
                ],
            )
        )
    for test_label in test_labels or []:
        commands.append(
            PlannedCommand(
                label=f"manage.py test {test_label}",
                argv=[
                    "docker",
                    "compose",
                    "exec",
                    "web",
                    "python",
                    "manage.py",
                    "test",
                    test_label,
                ],
            )
        )
    return commands


def default_command_runner(argv: list[str], cwd: Path) -> CommandResult:
    display = " ".join(argv)
    try:
        completed = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
        output = _combine_streams(completed.stdout, completed.stderr)
        return CommandResult(
            label=display,
            display=display,
            exit_code=completed.returncode,
            output=output,
        )
    except FileNotFoundError as exc:
        return CommandResult(
            label=display,
            display=display,
            exit_code=127,
            output=f"{exc}",
        )


def _combine_streams(stdout: str, stderr: str) -> str:
    parts: list[str] = []
    if stdout:
        parts.append(stdout.rstrip("\n"))
    if stderr:
        if parts:
            parts.append("")
        parts.append(stderr.rstrip("\n"))
    return "\n".join(parts) if parts else "(no output)"


def run_planned_commands(
    planned: list[PlannedCommand],
    *,
    dry_run: bool = False,
    fail_fast: bool = False,
    runner: CommandRunner | None = None,
    cwd: Path | None = None,
) -> list[CommandResult]:
    execute = runner or default_command_runner
    workdir = cwd or REPO_ROOT
    results: list[CommandResult] = []

    for item in planned:
        if dry_run:
            results.append(
                CommandResult(
                    label=item.label,
                    display=item.display,
                    exit_code=0,
                    output="(dry-run; command not executed)",
                    skipped=True,
                )
            )
            continue

        result = execute(item.argv, workdir)
        result.label = item.label
        results.append(result)
        if fail_fast and result.exit_code != 0:
            break

    return results


@dataclass(frozen=True)
class TestCollectionConfig:
    check: bool = False
    makemigrations_check: bool = False
    test_labels: tuple[str, ...] = ()
    append: bool = False
    fail_fast: bool = False
    dry_run: bool = False
    generated_by: str = "collect_test_output.py"


@dataclass
class TestCollectionResult:
    results: list[CommandResult]
    total: int
    passed: int
    failed: int
    exit_code: int
    dry_run: bool
    output_written: bool
    run_display_path: str


def has_test_commands(config: TestCollectionConfig) -> bool:
    return config.check or config.makemigrations_check or bool(config.test_labels)


def collect_tests_for_run(
    run_dir: Path,
    config: TestCollectionConfig,
    *,
    runner: CommandRunner | None = None,
) -> TestCollectionResult:
    """Run planned Docker/Django commands and optionally write optional_test_output.md."""
    display_path = run_display_path(run_dir)
    planned = build_planned_commands(
        check=config.check,
        makemigrations_check=config.makemigrations_check,
        test_labels=list(config.test_labels),
    )

    if config.dry_run:
        results = run_planned_commands(planned, dry_run=True)
        total, passed, failed = summarize_results(results, dry_run=True)
        return TestCollectionResult(
            results=results,
            total=total,
            passed=passed,
            failed=failed,
            exit_code=0,
            dry_run=True,
            output_written=False,
            run_display_path=display_path,
        )

    results = run_planned_commands(planned, fail_fast=config.fail_fast, runner=runner)
    markdown = format_test_output_markdown(
        run_display_path=display_path,
        results=results,
        generated_by=config.generated_by,
    )
    write_test_output(run_dir, markdown, append=config.append)
    total, passed, failed = summarize_results(results)
    return TestCollectionResult(
        results=results,
        total=total,
        passed=passed,
        failed=failed,
        exit_code=1 if failed else 0,
        dry_run=False,
        output_written=True,
        run_display_path=display_path,
    )


def format_test_output_markdown(
    *,
    run_display_path: str,
    results: list[CommandResult],
    dry_run: bool = False,
    generated_by: str = "collect_test_output.py",
) -> str:
    lines = [
        "# Optional test output",
        "",
        f"Generated by: {generated_by}",
        f"Run folder: {run_display_path}",
    ]
    if dry_run:
        lines.append("")
        lines.append("_Dry-run: commands listed below were not executed._")
    lines.append("")

    for index, result in enumerate(results, start=1):
        lines.extend(
            [
                f"## Command {index}",
                "",
                "```bash",
                result.display,
                "```",
                "",
                f"Exit code: {result.exit_code}",
                "",
                "```text",
                result.output,
                "```",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def write_test_output(
    run_dir: Path,
    content: str,
    *,
    append: bool = False,
) -> Path:
    output_path = run_dir / OUTPUT_FILENAME
    if append and output_path.is_file():
        existing = output_path.read_text(encoding="utf-8").rstrip()
        separator = "\n\n---\n\n"
        output_path.write_text(existing + separator + content.lstrip(), encoding="utf-8")
    else:
        output_path.write_text(content, encoding="utf-8")
    return output_path


def summarize_results(results: list[CommandResult], *, dry_run: bool = False) -> tuple[int, int, int]:
    if dry_run:
        return len(results), len(results), 0
    passed = sum(1 for r in results if r.exit_code == 0)
    failed = sum(1 for r in results if r.exit_code != 0)
    return len(results), passed, failed


def run_display_path(run_dir: Path) -> str:
    try:
        return run_dir.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return run_dir.as_posix()
