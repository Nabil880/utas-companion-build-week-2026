"""Tests for optional LLMReviewer backend (Phase 1A)."""

from __future__ import annotations

import io
import json
import os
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

import run_review  # noqa: E402

from lib.git_context import GitContext
from lib.llm_review_schema import LLMReviewValidationError, parse_llm_review_payload
from lib.reviewer_backend import merge_decisions_conservatively
from lib.rule_checks import Decision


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


def _write_run(tmp: Path) -> None:
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "original_request.md").write_text("Scope: advising\n", encoding="utf-8")
    (tmp / "cursor_implementation_report.md").write_text(COMPLETE_REPORT, encoding="utf-8")
    (tmp / "optional_test_output.md").write_text("manage.py check\n", encoding="utf-8")
    git_ctx = GitContext(
        repo_root="/repo",
        branch="main",
        head_sha="abc",
        is_dirty=False,
        changed_files=[{"status": "M", "path": "apps/advising/views.py"}],
    )
    (tmp / "git_context.json").write_text(json.dumps(git_ctx.to_dict(), indent=2), encoding="utf-8")
    (tmp / "git_context.md").write_text("# git context\n", encoding="utf-8")


VALID_LLM_JSON = {
    "decision": "ACCEPTED",
    "confidence": "medium",
    "summary": "Looks good.",
    "findings": [
        {
            "severity": "info",
            "code": "UI_COPY_OK",
            "message": "No staff-facing strategic wording detected.",
            "evidence": "template diff",
        }
    ],
    "next_cursor_prompt_notes": [],
    "human_review_reason": "",
}


class MergeDecisionsTests(unittest.TestCase):
    def test_human_review_cannot_be_downgraded(self) -> None:
        self.assertEqual(
            merge_decisions_conservatively(Decision.HUMAN_REVIEW_REQUIRED, Decision.ACCEPTED),
            Decision.HUMAN_REVIEW_REQUIRED,
        )

    def test_fix_required_cannot_be_downgraded(self) -> None:
        self.assertEqual(
            merge_decisions_conservatively(Decision.FIX_REQUIRED, Decision.ACCEPTED),
            Decision.FIX_REQUIRED,
        )

    def test_accepted_can_escalate_to_fix_required(self) -> None:
        self.assertEqual(
            merge_decisions_conservatively(Decision.ACCEPTED, Decision.FIX_REQUIRED),
            Decision.FIX_REQUIRED,
        )


class LLMReviewerIntegrationTests(unittest.TestCase):
    def test_default_run_review_without_llm_is_rule_based(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            _write_run(run_dir)
            with patch("lib.pipeline.refresh_git_context") as refresh:
                refresh.return_value = (GitContext(repo_root="/repo", branch="main", head_sha="x", is_dirty=False), 0)
                exit_code = run_review.main(["--run", str(run_dir), "--no-git"])
            self.assertEqual(exit_code, 0)
            text = (run_dir / "review_decision.md").read_text(encoding="utf-8")
            self.assertIn("Rule-based only", text)
            self.assertFalse((run_dir / "llm_review.json").exists())

    def test_llm_missing_api_key_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            _write_run(run_dir)
            with patch.dict(os.environ, {}, clear=True), patch("lib.pipeline.refresh_git_context") as refresh:
                refresh.return_value = (GitContext(repo_root="/repo", branch="main", head_sha="x", is_dirty=False), 0)
                stderr = io.StringIO()
                with redirect_stderr(stderr):
                    exit_code = run_review.main(["--run", str(run_dir), "--llm", "--no-git"])
            self.assertEqual(exit_code, 0)
            decision = (run_dir / "review_decision.md").read_text(encoding="utf-8")
            self.assertIn("Rule-based only", decision)
            self.assertIn("OPENAI_API_KEY", (run_dir / "llm_review.md").read_text(encoding="utf-8"))

    def test_valid_llm_json_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            _write_run(run_dir)

            def fake_chat_json(messages, **kwargs):
                return VALID_LLM_JSON

            with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}, clear=False), patch(
                "lib.pipeline.refresh_git_context"
            ) as refresh, patch("lib.reviewer_backend.call_openai_chat_json", fake_chat_json):
                refresh.return_value = (GitContext(repo_root="/repo", branch="main", head_sha="x", is_dirty=False), 0)
                exit_code = run_review.main(["--run", str(run_dir), "--llm", "--no-git"])

            self.assertEqual(exit_code, 0)
            self.assertTrue((run_dir / "llm_review.json").is_file())
            self.assertTrue((run_dir / "llm_review.md").is_file())
            payload = json.loads((run_dir / "llm_review.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["llm_review"]["decision"], "ACCEPTED")
            self.assertIn("Rule-based + LLM", (run_dir / "review_decision.md").read_text(encoding="utf-8"))

    def test_invalid_llm_json_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            _write_run(run_dir)

            def bad_json(messages, **kwargs):
                return {"decision": "MAYBE", "confidence": "medium", "summary": "nope"}

            with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}, clear=False), patch(
                "lib.pipeline.refresh_git_context"
            ) as refresh, patch("lib.reviewer_backend.call_openai_chat_json", bad_json):
                refresh.return_value = (GitContext(repo_root="/repo", branch="main", head_sha="x", is_dirty=False), 0)
                run_review.main(["--run", str(run_dir), "--llm", "--no-git"])

            md = (run_dir / "llm_review.md").read_text(encoding="utf-8")
            self.assertIn("Fallback", md)
            self.assertIn("Rule-based only", (run_dir / "review_decision.md").read_text(encoding="utf-8"))

    def test_llm_escalates_accepted_to_fix_required_generates_next_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            _write_run(run_dir)

            def escalate(messages, **kwargs):
                return {
                    "decision": "FIX REQUIRED",
                    "confidence": "high",
                    "summary": "Missing regression note.",
                    "findings": [],
                    "next_cursor_prompt_notes": ["Add targeted regression test evidence."],
                    "human_review_reason": "",
                }

            with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}, clear=False), patch(
                "lib.pipeline.refresh_git_context"
            ) as refresh, patch("lib.reviewer_backend.call_openai_chat_json", escalate):
                refresh.return_value = (GitContext(repo_root="/repo", branch="main", head_sha="x", is_dirty=False), 0)
                run_review.main(["--run", str(run_dir), "--llm", "--no-git"])

            self.assertTrue((run_dir / "next_cursor_prompt.md").is_file())
            prompt = (run_dir / "next_cursor_prompt.md").read_text(encoding="utf-8")
            self.assertIn("## Required fixes", prompt)
            self.assertIn("Add targeted regression test evidence", prompt)
            self.assertIn("### LLM findings", prompt)
            self.assertIn("FIX REQUIRED", (run_dir / "review_decision.md").read_text(encoding="utf-8"))


class LLMSchemaTests(unittest.TestCase):
    def test_parse_valid_payload(self) -> None:
        payload = parse_llm_review_payload(VALID_LLM_JSON)
        self.assertEqual(payload.decision, Decision.ACCEPTED)
        self.assertEqual(payload.confidence, "medium")

    def test_invalid_payload_raises(self) -> None:
        with self.assertRaises(LLMReviewValidationError):
            parse_llm_review_payload({"decision": "MAYBE", "confidence": "low", "summary": "x"})


if __name__ == "__main__":
    unittest.main()
