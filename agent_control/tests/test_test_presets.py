"""Tests for module test presets (Phase 0D)."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
AGENT_CONTROL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = AGENT_CONTROL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import collect_test_output  # noqa: E402
import run_review  # noqa: E402

from lib.test_presets import (  # noqa: E402
    PRESETS_PATH,
    UnknownModulePresetError,
    load_presets,
    resolve_test_labels,
)


class TestPresetsFileTests(unittest.TestCase):
    def test_preset_file_loads_successfully(self) -> None:
        presets = load_presets()
        self.assertTrue(PRESETS_PATH.is_file())
        self.assertIn("advising", presets)
        self.assertIn("tests.test_advisory_audit", presets["advising"].tests)

    def test_list_presets_prints_available_presets(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            exit_code = collect_test_output.main(["--list-presets"])
        self.assertEqual(exit_code, 0)
        output = buffer.getvalue()
        self.assertIn("Available module test presets", output)
        self.assertIn("advising:", output)
        self.assertIn("dashboard:", output)


class ResolveTestLabelsTests(unittest.TestCase):
    def test_module_advising_expands_configured_tests(self) -> None:
        labels = resolve_test_labels(modules=["advising"])
        self.assertEqual(
            labels,
            ("tests.test_advisory_audit", "tests.test_advising_dashboard"),
        )

    def test_multiple_modules_deduplicate_labels(self) -> None:
        presets = load_presets()
        labels = resolve_test_labels(modules=["dashboard", "dashboard"], presets=presets)
        self.assertEqual(labels, presets["dashboard"].tests)

    def test_unknown_module_raises_clear_error(self) -> None:
        with self.assertRaises(UnknownModulePresetError) as ctx:
            resolve_test_labels(modules=["not-a-real-module"])
        self.assertIn("not-a-real-module", str(ctx.exception))
        self.assertIn("advising", str(ctx.exception))

    def test_module_and_explicit_tests_combine(self) -> None:
        labels = resolve_test_labels(
            modules=["dashboard"],
            explicit_tests=["tests.test_advisory_audit"],
        )
        self.assertEqual(
            labels,
            (
                "tests.test_dashboard_home",
                "tests.test_audit_display",
                "tests.test_advisory_audit",
            ),
        )


class CollectTestOutputPresetCliTests(unittest.TestCase):
    def test_explicit_tests_still_work_without_presets(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("collect_test_output.collect_tests_for_run") as collect:
                from lib.test_collector import TestCollectionResult

                collect.return_value = TestCollectionResult(
                    results=[],
                    total=1,
                    passed=1,
                    failed=0,
                    exit_code=0,
                    dry_run=False,
                    output_written=True,
                    run_display_path="runs/test",
                )
                exit_code = collect_test_output.main(
                    ["--run", tmpdir, "--check", "--tests", "tests.test_dashboard_home"]
                )
            self.assertEqual(exit_code, 0)
            config = collect.call_args[0][1]
            self.assertIn("tests.test_dashboard_home", config.test_labels)

    def test_unknown_module_exits_with_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                exit_code = collect_test_output.main(
                    ["--run", tmpdir, "--module", "missing-module"]
                )
            self.assertEqual(exit_code, 1)
            self.assertIn("Unknown module preset", stderr.getvalue())
            self.assertIn("Available presets", stderr.getvalue())


class RunReviewPresetCliTests(unittest.TestCase):
    def test_collect_tests_module_passes_expanded_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "original_request.md").write_text("advising", encoding="utf-8")
            (Path(tmpdir) / "cursor_implementation_report.md").write_text(
                "## 1. Files changed\n\n- apps/advising/views.py\n",
                encoding="utf-8",
            )

            with patch("lib.pipeline.refresh_git_context") as refresh, patch(
                "lib.pipeline.collect_tests_for_run"
            ) as collect:
                from lib.git_context import GitContext
                from lib.test_collector import TestCollectionResult

                refresh.return_value = (
                    GitContext(
                        repo_root="/repo",
                        branch="main",
                        head_sha="abc",
                        is_dirty=False,
                    ),
                    0,
                )
                collect.return_value = TestCollectionResult(
                    results=[],
                    total=3,
                    passed=3,
                    failed=0,
                    exit_code=0,
                    dry_run=False,
                    output_written=True,
                    run_display_path="runs/test",
                )
                run_review.main(
                    [
                        "--run",
                        tmpdir,
                        "--collect-tests",
                        "--module",
                        "advising",
                        "--no-git",
                    ]
                )

            config = collect.call_args[0][1]
            self.assertIn("tests.test_advisory_audit", config.test_labels)
            self.assertIn("tests.test_advising_dashboard", config.test_labels)


if __name__ == "__main__":
    unittest.main()
