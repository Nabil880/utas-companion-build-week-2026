"""Tests for Dev Control Tower Phase 0 review pipeline."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
AGENT_CONTROL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = AGENT_CONTROL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import review_run  # noqa: E402

from lib.git_context import GitContext
from lib.report_parser import parse_implementation_report
from lib.reviewer_backend import RuleBasedReviewer
from lib.rule_checks import Decision, aggregate_decision, run_rule_checks


EXAMPLE_DIR = AGENT_CONTROL_DIR / "runs" / "_example"


def _write_run(
    tmp: Path,
    *,
    original: str | None = "# Request\n\nScope: advising\n",
    report: str | None = None,
    test_output: str | None = None,
    git_ctx: GitContext | None = None,
) -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    if original is not None:
        (tmp / "original_request.md").write_text(original, encoding="utf-8")
    if report is not None:
        (tmp / "cursor_implementation_report.md").write_text(report, encoding="utf-8")
    if test_output is not None:
        (tmp / "optional_test_output.md").write_text(test_output, encoding="utf-8")
    if git_ctx is not None:
        (tmp / "git_context.json").write_text(json.dumps(git_ctx.to_dict(), indent=2), encoding="utf-8")
        (tmp / "git_context.md").write_text("# git context\n", encoding="utf-8")
    return tmp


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


class ReportParserTests(unittest.TestCase):
    def test_complete_report_has_all_sections(self) -> None:
        parsed = parse_implementation_report(COMPLETE_REPORT)
        self.assertTrue(parsed.is_complete)
        self.assertTrue(parsed.has_check_command)


class RuleChecksTests(unittest.TestCase):
    def test_missing_inputs_human_review(self) -> None:
        findings = run_rule_checks(
            original_request=None,
            report=None,
            test_output=None,
            git_ctx=None,
        )
        self.assertEqual(aggregate_decision(findings), Decision.HUMAN_REVIEW_REQUIRED)

    def test_missing_sections_fix_required(self) -> None:
        parsed = parse_implementation_report("## 1. Files changed\n\n- foo.py\n")
        findings = run_rule_checks(
            original_request="Scope: advising",
            report=parsed,
            test_output=None,
            git_ctx=GitContext(
                repo_root="/repo",
                branch="main",
                head_sha="abc",
                is_dirty=False,
            ),
        )
        self.assertEqual(aggregate_decision(findings), Decision.FIX_REQUIRED)
        self.assertTrue(any(f.code == "REPORT_FORMAT" for f in findings))

    def test_migration_mismatch_fix_required(self) -> None:
        parsed = parse_implementation_report(COMPLETE_REPORT)
        git_ctx = GitContext(
            repo_root="/repo",
            branch="main",
            head_sha="abc",
            is_dirty=False,
            changed_files=[{"status": "A", "path": "apps/advising/migrations/0099_example.py"}],
        )
        findings = run_rule_checks(
            original_request="Scope: advising",
            report=parsed,
            test_output="manage.py check ok",
            git_ctx=git_ctx,
        )
        self.assertEqual(aggregate_decision(findings), Decision.FIX_REQUIRED)
        self.assertTrue(any(f.code == "MIGRATION_MISMATCH" for f in findings))

    def test_clean_example_accepted(self) -> None:
        git_ctx = GitContext(
            repo_root="/repo",
            branch="main",
            head_sha="abc",
            is_dirty=False,
            changed_files=[{"status": "M", "path": "apps/advising/views.py"}],
        )
        parsed = parse_implementation_report(COMPLETE_REPORT)
        findings = run_rule_checks(
            original_request="Scope: advising module label fix",
            report=parsed,
            test_output="docker compose exec web python manage.py check\nOK",
            git_ctx=git_ctx,
        )
        self.assertEqual(aggregate_decision(findings), Decision.ACCEPTED)


class ReviewRunIntegrationTests(unittest.TestCase):
    def test_example_run_produces_valid_decision(self) -> None:
        if not EXAMPLE_DIR.is_dir():
            self.skipTest("Example run folder missing")
        exit_code = review_run.main(["--run", str(EXAMPLE_DIR)])
        self.assertEqual(exit_code, 0)
        decision_text = (EXAMPLE_DIR / "review_decision.md").read_text(encoding="utf-8")
        self.assertIn("ACCEPTED", decision_text)
        self.assertIn("Phase 0 rule-based review only", decision_text)
        self.assertTrue((EXAMPLE_DIR / "compact_summary.md").is_file())

    def test_fix_required_writes_next_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = GitContext(
                repo_root="/repo",
                branch="main",
                head_sha="abc",
                is_dirty=False,
                changed_files=[{"status": "M", "path": "apps/advising/views.py"}],
            )
            _write_run(
                run_dir,
                report="## 1. Files changed\n\n- apps/advising/views.py\n",
                git_ctx=git_ctx,
            )
            review_run.main(["--run", str(run_dir)])
            decision = (run_dir / "review_decision.md").read_text(encoding="utf-8")
            self.assertIn("FIX REQUIRED", decision)
            self.assertTrue((run_dir / "next_cursor_prompt.md").is_file())

    def test_accepted_removes_next_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            git_ctx = GitContext(
                repo_root="/repo",
                branch="main",
                head_sha="abc",
                is_dirty=False,
                changed_files=[{"status": "M", "path": "apps/advising/views.py"}],
            )
            _write_run(
                run_dir,
                report=COMPLETE_REPORT,
                test_output="manage.py check",
                git_ctx=git_ctx,
            )
            (run_dir / "next_cursor_prompt.md").write_text("stale", encoding="utf-8")
            review_run.main(["--run", str(run_dir)])
            self.assertFalse((run_dir / "next_cursor_prompt.md").exists())

    def test_missing_inputs_human_review_via_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            review_run.main(["--run", str(run_dir)])
            decision = (run_dir / "review_decision.md").read_text(encoding="utf-8")
            self.assertIn("HUMAN REVIEW REQUIRED", decision)


class ReviewerBackendTests(unittest.TestCase):
    def test_rule_based_reviewer_name(self) -> None:
        reviewer = RuleBasedReviewer()
        result = reviewer.review(
            original_request="advising",
            report=parse_implementation_report(COMPLETE_REPORT),
            test_output="check",
            git_ctx=GitContext(
                repo_root="/repo",
                branch="main",
                head_sha="x",
                is_dirty=False,
                changed_files=[{"status": "M", "path": "apps/advising/views.py"}],
            ),
        )
        self.assertEqual(result.reviewer_name, "RuleBasedReviewer")
        self.assertEqual(result.decision, Decision.ACCEPTED)


if __name__ == "__main__":
    unittest.main()
