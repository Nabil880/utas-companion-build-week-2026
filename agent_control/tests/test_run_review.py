"""Tests for Dev Control Tower run_review wrapper (Phase 0A)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
AGENT_CONTROL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = AGENT_CONTROL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import run_review  # noqa: E402

from lib.git_context import GitContext


from lib.test_collector import CommandResult, TestCollectionConfig, TestCollectionResult


EXAMPLE_DIR = AGENT_CONTROL_DIR / "runs" / "_example"

COMPLETE_REPORT = """\
## 1. Files changed

- apps/advising/views.py

## 2. Migrations (if any)

None.

## 3. Commands/tests run

docker compose exec web python manage.py check

## 4. What was implemented

Label copy update in advising. Audit logging unchanged (N/A).

## 5. Open issues / next phase

None.
"""


def _write_run(
    tmp: Path,
    *,
    original: str = "# Request\n\nScope: advising\n",
    report: str | None = None,
    test_output: str | None = None,
    git_ctx: GitContext | None = None,
) -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "original_request.md").write_text(original, encoding="utf-8")
    if report is not None:
        (tmp / "cursor_implementation_report.md").write_text(report, encoding="utf-8")
    if test_output is not None:
        (tmp / "optional_test_output.md").write_text(test_output, encoding="utf-8")
    if git_ctx is not None:
        (tmp / "git_context.json").write_text(json.dumps(git_ctx.to_dict(), indent=2), encoding="utf-8")
        (tmp / "git_context.md").write_text("# git context\n", encoding="utf-8")
    return tmp


def _sample_git_ctx() -> GitContext:
    return GitContext(
        repo_root="/repo",
        branch="main",
        head_sha="abc",
        is_dirty=False,
        changed_files=[{"status": "M", "path": "apps/advising/views.py"}],
    )


class RunReviewTests(unittest.TestCase):
    def test_produces_same_artifacts_as_separate_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = _sample_git_ctx()
            _write_run(run_dir, report=COMPLETE_REPORT, test_output="manage.py check", git_ctx=git_ctx)

            with patch("lib.pipeline.refresh_git_context") as refresh:
                refresh.return_value = (git_ctx, 0)
                exit_code = run_review.main(["--run", str(run_dir)])

            self.assertEqual(exit_code, 0)
            self.assertTrue((run_dir / "review_decision.md").is_file())
            self.assertTrue((run_dir / "compact_summary.md").is_file())
            decision_text = (run_dir / "review_decision.md").read_text(encoding="utf-8")
            self.assertIn("ACCEPTED", decision_text)
            refresh.assert_called_once()

    def test_print_summary_does_not_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = _sample_git_ctx()
            _write_run(run_dir, report=COMPLETE_REPORT, test_output="manage.py check", git_ctx=git_ctx)

            with patch("lib.pipeline.refresh_git_context") as refresh:
                refresh.return_value = (git_ctx, 0)
                buffer = io.StringIO()
                with redirect_stdout(buffer):
                    exit_code = run_review.main(["--run", str(run_dir), "--print-summary"])

            self.assertEqual(exit_code, 0)
            output = buffer.getvalue()
            self.assertIn("Decision: ACCEPTED", output)
            self.assertIn("# Compact summary", output)

    def test_no_git_uses_existing_git_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = _sample_git_ctx()
            _write_run(run_dir, report=COMPLETE_REPORT, test_output="manage.py check", git_ctx=git_ctx)

            with patch("lib.pipeline.refresh_git_context") as refresh:
                exit_code = run_review.main(["--run", str(run_dir), "--no-git"])

            self.assertEqual(exit_code, 0)
            refresh.assert_not_called()
            self.assertTrue((run_dir / "review_decision.md").is_file())

    def test_next_prompt_reported_only_for_fix_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = _sample_git_ctx()
            _write_run(
                run_dir,
                report="## 1. Files changed\n\n- apps/advising/views.py\n",
                git_ctx=git_ctx,
            )

            with patch("lib.pipeline.refresh_git_context") as refresh:
                refresh.return_value = (git_ctx, 0)
                buffer = io.StringIO()
                with redirect_stdout(buffer):
                    run_review.main(["--run", str(run_dir)])

            output = buffer.getvalue()
            self.assertIn("Decision: FIX REQUIRED", output)
            self.assertIn("Next prompt:", output)
            self.assertNotIn("Next prompt: not generated", output)

    def test_accepted_reports_next_prompt_not_generated(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = _sample_git_ctx()
            _write_run(run_dir, report=COMPLETE_REPORT, test_output="manage.py check", git_ctx=git_ctx)

            with patch("lib.pipeline.refresh_git_context") as refresh:
                refresh.return_value = (git_ctx, 0)
                buffer = io.StringIO()
                with redirect_stdout(buffer):
                    run_review.main(["--run", str(run_dir), "--no-git"])

            output = buffer.getvalue()
            self.assertIn("Decision: ACCEPTED", output)
            self.assertIn("Next prompt: not generated", output)

    def test_git_collection_error_returns_exit_code_2_but_still_reviews(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = GitContext(
                repo_root="/repo",
                branch="",
                head_sha="",
                is_dirty=False,
                collection_error="git executable not found",
            )
            _write_run(run_dir, report=COMPLETE_REPORT, test_output="manage.py check", git_ctx=git_ctx)

            with patch("lib.pipeline.refresh_git_context") as refresh:
                refresh.return_value = (git_ctx, 2)
                exit_code = run_review.main(["--run", str(run_dir)])

            self.assertEqual(exit_code, 2)
            self.assertTrue((run_dir / "review_decision.md").is_file())

    def test_example_run_via_wrapper(self) -> None:
        if not EXAMPLE_DIR.is_dir():
            self.skipTest("Example run folder missing")

        with patch("lib.pipeline.refresh_git_context") as refresh:
            refresh.return_value = (_sample_git_ctx(), 0)
            exit_code = run_review.main(["--run", str(EXAMPLE_DIR), "--no-git"])

        self.assertEqual(exit_code, 0)
        self.assertIn("ACCEPTED", (EXAMPLE_DIR / "review_decision.md").read_text(encoding="utf-8"))


class RunReviewCollectTestsTests(unittest.TestCase):
    def test_collect_tests_check_calls_collector_before_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = _sample_git_ctx()
            _write_run(run_dir, report=COMPLETE_REPORT, git_ctx=git_ctx)

            test_result = TestCollectionResult(
                results=[],
                total=1,
                passed=1,
                failed=0,
                exit_code=0,
                dry_run=False,
                output_written=True,
                run_display_path="agent_control/runs/test",
            )

            with patch("lib.pipeline.refresh_git_context") as refresh, patch(
                "lib.pipeline.collect_tests_for_run"
            ) as collect:
                refresh.return_value = (git_ctx, 0)
                collect.return_value = test_result
                exit_code = run_review.main(
                    ["--run", str(run_dir), "--collect-tests", "--check", "--no-git"]
                )

            collect.assert_called_once()
            config = collect.call_args[0][1]
            self.assertTrue(config.check)
            self.assertEqual(exit_code, 0)
            self.assertTrue((run_dir / "review_decision.md").is_file())

    def test_collect_tests_passes_multiple_test_labels(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = _sample_git_ctx()
            _write_run(run_dir, report=COMPLETE_REPORT, git_ctx=git_ctx)

            with patch("lib.pipeline.refresh_git_context") as refresh, patch(
                "lib.pipeline.collect_tests_for_run"
            ) as collect:
                refresh.return_value = (git_ctx, 0)
                collect.return_value = TestCollectionResult(
                    results=[],
                    total=2,
                    passed=2,
                    failed=0,
                    exit_code=0,
                    dry_run=False,
                    output_written=True,
                    run_display_path="runs/test",
                )
                run_review.main(
                    [
                        "--run",
                        str(run_dir),
                        "--collect-tests",
                        "--no-git",
                        "--tests",
                        "tests.test_advisory_audit",
                        "--tests",
                        "tests.test_dashboard_home",
                    ]
                )

            config = collect.call_args[0][1]
            self.assertEqual(
                config.test_labels,
                ("tests.test_advisory_audit", "tests.test_dashboard_home"),
            )

    def test_dry_run_tests_does_not_run_docker(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = _sample_git_ctx()
            _write_run(run_dir, report=COMPLETE_REPORT, git_ctx=git_ctx)

            with patch("lib.pipeline.refresh_git_context") as refresh, patch(
                "lib.pipeline.collect_tests_for_run"
            ) as collect, patch("lib.test_collector.default_command_runner") as runner:
                refresh.return_value = (git_ctx, 0)
                collect.side_effect = lambda run_dir_arg, config: TestCollectionResult(
                    results=[
                        CommandResult(
                            label="manage.py check",
                            display="docker compose exec web python manage.py check",
                            exit_code=0,
                            output="(dry-run; command not executed)",
                            skipped=True,
                        )
                    ],
                    total=1,
                    passed=1,
                    failed=0,
                    exit_code=0,
                    dry_run=True,
                    output_written=False,
                    run_display_path="runs/test",
                )
                buffer = io.StringIO()
                with redirect_stdout(buffer):
                    run_review.main(
                        [
                            "--run",
                            str(run_dir),
                            "--collect-tests",
                            "--dry-run-tests",
                            "--check",
                            "--no-git",
                        ]
                    )
                runner.assert_not_called()

            self.assertFalse((run_dir / "optional_test_output.md").exists())
            self.assertTrue((run_dir / "review_decision.md").is_file())
            self.assertIn("Dry-run commands:", buffer.getvalue())

    def test_test_collection_failure_still_writes_review_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = _sample_git_ctx()
            _write_run(run_dir, report=COMPLETE_REPORT, git_ctx=git_ctx)

            with patch("lib.pipeline.refresh_git_context") as refresh, patch(
                "lib.pipeline.collect_tests_for_run"
            ) as collect:
                refresh.return_value = (git_ctx, 0)
                collect.return_value = TestCollectionResult(
                    results=[],
                    total=1,
                    passed=0,
                    failed=1,
                    exit_code=1,
                    dry_run=False,
                    output_written=True,
                    run_display_path="runs/test",
                )
                exit_code = run_review.main(
                    ["--run", str(run_dir), "--collect-tests", "--check", "--no-git"]
                )

            self.assertEqual(exit_code, 1)
            self.assertTrue((run_dir / "review_decision.md").is_file())
            self.assertTrue((run_dir / "compact_summary.md").is_file())

    def test_append_test_output_maps_to_collector_append(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = _sample_git_ctx()
            _write_run(run_dir, report=COMPLETE_REPORT, git_ctx=git_ctx)

            with patch("lib.pipeline.refresh_git_context") as refresh, patch(
                "lib.pipeline.collect_tests_for_run"
            ) as collect:
                refresh.return_value = (git_ctx, 0)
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
                run_review.main(
                    [
                        "--run",
                        str(run_dir),
                        "--collect-tests",
                        "--check",
                        "--append-test-output",
                        "--no-git",
                    ]
                )

            config = collect.call_args[0][1]
            self.assertTrue(config.append)


if __name__ == "__main__":
    unittest.main()
