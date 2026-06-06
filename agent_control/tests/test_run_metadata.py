"""Tests for run_metadata.json persistence (Phase 1C)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
AGENT_CONTROL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = AGENT_CONTROL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import run_review  # noqa: E402

from lib.decision_writer import write_next_cursor_prompt
from lib.git_context import GitContext
from lib.next_cursor_prompt_builder import (
    build_verification_commands,
    resolve_module_names_for_verification,
)
from lib.reviewer_backend import CompositeReviewResult
from lib.rule_checks import Decision, Finding
from lib.run_metadata import RUN_METADATA_FILENAME

EXAMPLE_DIR = AGENT_CONTROL_DIR / "runs" / "_example"
FIX_REQUIRED_DIR = AGENT_CONTROL_DIR / "runs" / "_fix_required_example"

COMPLETE_REPORT = """\
## 1. Files changed

- apps/advising/views.py

## 2. Migrations (if any)

None.

## 3. Commands/tests run

docker compose exec web python manage.py check

## 4. What was implemented

Label copy update in advising.

## 5. Open issues / next phase

None.
"""


def _sample_git_ctx() -> GitContext:
    return GitContext(
        repo_root="/repo",
        branch="main",
        head_sha="abc",
        is_dirty=False,
        changed_files=[{"status": "M", "path": "apps/advising/views.py"}],
    )


def _write_minimal_run(run_dir: Path, *, report: str = COMPLETE_REPORT) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    git_ctx = _sample_git_ctx()
    (run_dir / "original_request.md").write_text("Scope: advising\n", encoding="utf-8")
    (run_dir / "cursor_implementation_report.md").write_text(report, encoding="utf-8")
    (run_dir / "git_context.json").write_text(json.dumps(git_ctx.to_dict(), indent=2), encoding="utf-8")
    (run_dir / "git_context.md").write_text("# git\n", encoding="utf-8")


class RunMetadataWriteTests(unittest.TestCase):
    def test_run_review_writes_run_metadata_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            _write_minimal_run(run_dir)

            with patch("lib.pipeline.refresh_git_context") as refresh:
                refresh.return_value = (_sample_git_ctx(), 0)
                run_review.main(["--run", str(run_dir), "--no-git"])

            path = run_dir / RUN_METADATA_FILENAME
            self.assertTrue(path.is_file())
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["run_id"], run_dir.name)
            self.assertIn("reviewer_mode", data)
            self.assertIn("final_decision", data)

    def test_metadata_captures_module_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            _write_minimal_run(run_dir)

            with patch("lib.pipeline.refresh_git_context") as refresh, patch(
                "lib.pipeline.collect_tests_for_run"
            ) as collect:
                from lib.test_collector import TestCollectionResult

                refresh.return_value = (_sample_git_ctx(), 0)
                collect.return_value = TestCollectionResult(
                    results=[],
                    total=1,
                    passed=1,
                    failed=0,
                    exit_code=0,
                    dry_run=True,
                    output_written=False,
                    run_display_path="runs/test",
                )
                run_review.main(
                    [
                        "--run",
                        str(run_dir),
                        "--no-git",
                        "--collect-tests",
                        "--dry-run-tests",
                        "--check",
                        "--module",
                        "advising",
                    ]
                )

            data = json.loads((run_dir / RUN_METADATA_FILENAME).read_text(encoding="utf-8"))
            self.assertEqual(data["modules"], ["advising"])
            self.assertTrue(data["collect_tests"])
            self.assertTrue(data["check"])
            self.assertTrue(data["dry_run_tests"])

    def test_metadata_captures_explicit_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            _write_minimal_run(run_dir)

            with patch("lib.pipeline.refresh_git_context") as refresh, patch(
                "lib.pipeline.collect_tests_for_run"
            ) as collect:
                from lib.test_collector import TestCollectionResult

                refresh.return_value = (_sample_git_ctx(), 0)
                collect.return_value = TestCollectionResult(
                    results=[],
                    total=1,
                    passed=1,
                    failed=0,
                    exit_code=0,
                    dry_run=True,
                    output_written=False,
                    run_display_path="runs/test",
                )
                run_review.main(
                    [
                        "--run",
                        str(run_dir),
                        "--no-git",
                        "--collect-tests",
                        "--dry-run-tests",
                        "--tests",
                        "tests.test_advisory_audit",
                    ]
                )

            data = json.loads((run_dir / RUN_METADATA_FILENAME).read_text(encoding="utf-8"))
            self.assertEqual(data["test_labels"], ["tests.test_advisory_audit"])


class PromptBuilderMetadataTests(unittest.TestCase):
    def test_prompt_builder_uses_metadata_modules_for_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            metadata = {
                "run_id": "demo",
                "modules": ["advising"],
                "test_labels": [],
                "check": True,
                "makemigrations_check": True,
            }
            (run_dir / RUN_METADATA_FILENAME).write_text(json.dumps(metadata), encoding="utf-8")

            modules = resolve_module_names_for_verification(run_dir, "", None)
            self.assertEqual(modules, ["advising"])
            commands = build_verification_commands(modules)
            self.assertIn("docker compose exec web python manage.py test tests.test_advisory_audit", commands)
            self.assertIn("docker compose exec web python manage.py test tests.test_advising_dashboard", commands)

    def test_prompt_builder_falls_back_without_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            modules = resolve_module_names_for_verification(
                run_dir,
                "Update Advising in apps/advising/",
                "docker compose exec web python manage.py test tests.test_advisory_audit",
            )
            self.assertIn("advising", modules)

    def test_fix_required_prompt_includes_metadata_module_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            metadata = {
                "run_id": "demo",
                "modules": ["advising"],
                "test_labels": [],
                "check": True,
                "makemigrations_check": False,
            }
            (run_dir / RUN_METADATA_FILENAME).write_text(json.dumps(metadata), encoding="utf-8")
            composite = CompositeReviewResult(
                final_decision=Decision.FIX_REQUIRED,
                final_findings=[
                    Finding(
                        code="CHECK_NOT_RUN",
                        severity="error",
                        message="Missing manage.py check evidence.",
                        evidence="apps/advising/views.py",
                    )
                ],
                reviewer_name="RuleBasedReviewer",
                reviewer_mode="Rule-based only",
                rule_based_decision=Decision.FIX_REQUIRED,
                rule_based_findings=[],
            )
            write_next_cursor_prompt(
                run_dir,
                run_id="demo",
                composite=composite,
                original_request="Advising scope",
            )
            text = (run_dir / "next_cursor_prompt.md").read_text(encoding="utf-8")
            self.assertIn("tests.test_advisory_audit", text)
            self.assertNotIn("makemigrations --check", text)


class FixtureRunTests(unittest.TestCase):
    def test_fix_required_example_produces_fix_required(self) -> None:
        if not FIX_REQUIRED_DIR.is_dir():
            self.skipTest("FIX REQUIRED example run folder missing")

        with patch("lib.pipeline.refresh_git_context") as refresh:
            refresh.return_value = (_sample_git_ctx(), 0)
            exit_code = run_review.main(["--run", str(FIX_REQUIRED_DIR), "--no-git"])

        self.assertEqual(exit_code, 0)
        decision_text = (FIX_REQUIRED_DIR / "review_decision.md").read_text(encoding="utf-8")
        self.assertIn("FIX REQUIRED", decision_text)

    def test_fix_required_example_generates_next_cursor_prompt(self) -> None:
        if not FIX_REQUIRED_DIR.is_dir():
            self.skipTest("FIX REQUIRED example run folder missing")

        with patch("lib.pipeline.refresh_git_context") as refresh:
            refresh.return_value = (_sample_git_ctx(), 0)
            run_review.main(["--run", str(FIX_REQUIRED_DIR), "--no-git"])

        prompt_path = FIX_REQUIRED_DIR / "next_cursor_prompt.md"
        self.assertTrue(prompt_path.is_file())
        text = prompt_path.read_text(encoding="utf-8")
        self.assertIn("## Required fixes", text)
        self.assertIn("## Verification commands", text)

    def test_example_run_remains_accepted(self) -> None:
        if not EXAMPLE_DIR.is_dir():
            self.skipTest("Example run folder missing")

        with patch("lib.pipeline.refresh_git_context") as refresh:
            refresh.return_value = (_sample_git_ctx(), 0)
            exit_code = run_review.main(["--run", str(EXAMPLE_DIR), "--no-git"])

        self.assertEqual(exit_code, 0)
        self.assertIn("ACCEPTED", (EXAMPLE_DIR / "review_decision.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
