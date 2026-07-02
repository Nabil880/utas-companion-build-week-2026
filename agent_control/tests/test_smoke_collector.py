"""Tests for Playwright smoke collection (Phase 2B)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

TESTS_DIR = Path(__file__).resolve().parent
AGENT_CONTROL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = AGENT_CONTROL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import collect_smoke_output  # noqa: E402
import run_review  # noqa: E402

from lib.smoke_collector import (
    OUTPUT_FILENAME,
    SmokeCollectionConfig,
    SmokeCollectionResult,
    build_playwright_command,
    collect_smoke_for_run,
    validate_smoke_base_url,
)
from lib.smoke_presets import UnknownSmokeRoleError, load_smoke_presets


class SmokePresetTests(unittest.TestCase):
    def test_smoke_preset_loads(self) -> None:
        presets = load_smoke_presets()
        self.assertIn("dashboard", presets)
        self.assertIn("tests/00-login.spec.ts", presets["dashboard"].tests)

    def test_unknown_smoke_preset_fails_clearly(self) -> None:
        if not (AGENT_CONTROL_DIR / "runs" / "_example").is_dir():
            self.skipTest("Example run folder missing")
        exit_code = collect_smoke_output.main(
            ["--run", str(AGENT_CONTROL_DIR / "runs" / "_example"), "--smoke", "nope", "--role", "lecturer"]
        )
        self.assertEqual(exit_code, 1)


class SmokeCollectorTests(unittest.TestCase):
    def test_build_playwright_command_includes_preset_tests(self) -> None:
        preset = load_smoke_presets()["dashboard"]
        argv = build_playwright_command(preset)
        self.assertEqual(argv[0:3], ["npx", "playwright", "test"])
        self.assertIn("tests/00-login.spec.ts", argv)
        self.assertIn("tests/10-dashboard.spec.ts", argv)

    def test_dry_run_does_not_run_subprocess(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            config = SmokeCollectionConfig(
                preset_name="dashboard",
                role="lecturer",
                dry_run=True,
            )
            with patch("lib.smoke_collector.subprocess.run") as run:
                result = collect_smoke_for_run(run_dir, config)
                run.assert_not_called()

            self.assertTrue(result.dry_run)
            self.assertFalse(result.output_written)
            self.assertFalse((run_dir / OUTPUT_FILENAME).exists())
            self.assertTrue((run_dir / "smoke" / "manifest.json").is_file())

    def test_collect_writes_optional_smoke_output_and_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            config = SmokeCollectionConfig(preset_name="dashboard", role="lecturer")

            completed = MagicMock()
            completed.returncode = 0
            completed.stdout = "2 passed"
            completed.stderr = ""

            screenshots_dir = run_dir / "smoke" / "screenshots"
            screenshots_dir.mkdir(parents=True)
            (screenshots_dir / "001-login-page.png").write_bytes(b"png")

            def fake_runner(argv, **kwargs):
                return completed

            result = collect_smoke_for_run(run_dir, config, runner=fake_runner)

            self.assertTrue((run_dir / OUTPUT_FILENAME).is_file())
            manifest = json.loads((run_dir / "smoke" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["smoke_preset"], "dashboard")
            self.assertEqual(manifest["smoke_role"], "lecturer")
            self.assertEqual(result.exit_code, 0)
            self.assertIn("npx playwright test", result.command_display)

    def test_non_zero_playwright_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            config = SmokeCollectionConfig(preset_name="dashboard", role="lecturer")

            completed = MagicMock()
            completed.returncode = 1
            completed.stdout = "1 failed"
            completed.stderr = "error"

            result = collect_smoke_for_run(run_dir, config, runner=lambda *a, **k: completed)
            self.assertEqual(result.exit_code, 1)

    def test_unknown_role_fails_clearly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            config = SmokeCollectionConfig(preset_name="dashboard", role="invalid")
            with self.assertRaises(UnknownSmokeRoleError):
                collect_smoke_for_run(run_dir, config)

    def test_refuses_remote_base_url_by_default(self) -> None:
        from lib.smoke_collector import UnsafeSmokeBaseUrlError

        with self.assertRaises(UnsafeSmokeBaseUrlError):
            validate_smoke_base_url("https://example.com", allow_remote=False)


class RunReviewSmokeIntegrationTests(unittest.TestCase):
    def _minimal_run(self, run_dir: Path) -> None:
        from lib.git_context import GitContext

        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "original_request.md").write_text("# scope\n", encoding="utf-8")
        (run_dir / "cursor_implementation_report.md").write_text(
            "## 1. Files changed\n\nNone.\n\n## 2. Migrations (if any)\n\nNone.\n\n"
            "## 3. Commands/tests run\n\ncheck\n\n## 4. What was implemented\n\nx\n\n"
            "## 5. Open issues / next phase\n\nNone.\n",
            encoding="utf-8",
        )
        git_ctx = GitContext(repo_root="/repo", branch="main", head_sha="abc", is_dirty=False)
        (run_dir / "git_context.json").write_text(json.dumps(git_ctx.to_dict(), indent=2), encoding="utf-8")
        (run_dir / "git_context.md").write_text("# git\n", encoding="utf-8")

    def test_collect_smoke_updates_run_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            self._minimal_run(run_dir)
            smoke_result = SmokeCollectionResult(
                preset_name="dashboard",
                role="lecturer",
                base_url="http://localhost:8000",
                exit_code=0,
                dry_run=True,
                output_written=False,
                run_display_path="runs/test",
                command_display="npx playwright test ...",
                stdout="",
                stderr="",
                screenshot_paths=[],
            )
            with patch("lib.pipeline.refresh_git_context") as refresh, patch(
                "lib.pipeline.collect_smoke_for_run", return_value=smoke_result
            ):
                from lib.git_context import GitContext

                refresh.return_value = (
                    GitContext(repo_root="/r", branch="main", head_sha="a", is_dirty=False),
                    0,
                )
                run_review.main(
                    [
                        "--run",
                        str(run_dir),
                        "--no-git",
                        "--collect-smoke",
                        "--smoke",
                        "dashboard",
                        "--role",
                        "lecturer",
                        "--dry-run-smoke",
                    ]
                )

            metadata = json.loads((run_dir / "run_metadata.json").read_text(encoding="utf-8"))
            self.assertTrue(metadata["collect_smoke"])
            self.assertEqual(metadata["smoke_preset"], "dashboard")
            self.assertEqual(metadata["smoke_role"], "lecturer")
            self.assertEqual(metadata["smoke_exit_code"], 0)
            self.assertTrue(metadata["dry_run_smoke"])

    def test_run_review_without_collect_smoke_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            self._minimal_run(run_dir)
            with patch("lib.pipeline.refresh_git_context") as refresh, patch(
                "lib.pipeline.collect_smoke_for_run"
            ) as collect_smoke:
                from lib.git_context import GitContext

                refresh.return_value = (
                    GitContext(repo_root="/r", branch="main", head_sha="a", is_dirty=False),
                    0,
                )
                run_review.main(["--run", str(run_dir), "--no-git"])
                collect_smoke.assert_not_called()

            metadata = json.loads((run_dir / "run_metadata.json").read_text(encoding="utf-8"))
            self.assertFalse(metadata["collect_smoke"])


if __name__ == "__main__":
    unittest.main()
