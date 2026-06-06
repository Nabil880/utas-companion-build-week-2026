"""Tests for next_cursor_prompt.md generation (Phase 1B)."""

from __future__ import annotations

import json
import os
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
    detect_known_module_presets,
)
from lib.reviewer_backend import CompositeReviewResult
from lib.rule_checks import Decision, Finding


def _composite_fix_required(
    *,
    findings: list[Finding] | None = None,
    llm_payload=None,
    reviewer_mode: str = "Rule-based only",
) -> CompositeReviewResult:
    findings = findings or [
        Finding(
            code="CHECK_NOT_RUN",
            severity="error",
            message="Missing manage.py check evidence.",
            evidence="apps/advising/views.py",
        )
    ]
    return CompositeReviewResult(
        final_decision=Decision.FIX_REQUIRED,
        final_findings=findings,
        reviewer_name="RuleBasedReviewer",
        reviewer_mode=reviewer_mode,
        rule_based_decision=Decision.FIX_REQUIRED,
        rule_based_findings=findings,
        llm_payload=llm_payload,
        llm_suggested_decision=llm_payload.decision if llm_payload else None,
    )


class NextCursorPromptBuilderTests(unittest.TestCase):
    def test_rule_based_fix_required_produces_structured_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            composite = _composite_fix_required()
            write_next_cursor_prompt(
                run_dir,
                run_id="task-001",
                composite=composite,
                original_request="Update Advising label in apps/advising/",
            )
            text = (run_dir / "next_cursor_prompt.md").read_text(encoding="utf-8")
            self.assertIn("# Next Cursor prompt — task-001", text)
            self.assertIn("## Required fixes", text)
            self.assertIn("## Important constraints", text)
            self.assertIn("## Evidence from review", text)
            self.assertIn("### Rule-based findings", text)
            self.assertIn("[CHECK_NOT_RUN]", text)
            self.assertIn("## Verification commands", text)
            self.assertIn("## Report back", text)
            self.assertNotIn("### LLM findings", text)

    def test_accepted_does_not_generate_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            composite = CompositeReviewResult(
                final_decision=Decision.ACCEPTED,
                final_findings=[],
                reviewer_name="RuleBasedReviewer",
                reviewer_mode="Rule-based only",
                rule_based_decision=Decision.ACCEPTED,
                rule_based_findings=[],
            )
            result = write_next_cursor_prompt(
                run_dir,
                run_id="task-002",
                composite=composite,
                original_request="scope",
            )
            self.assertIsNone(result)
            self.assertFalse((run_dir / "next_cursor_prompt.md").exists())

    def test_llm_notes_and_findings_included_when_available(self) -> None:
        from lib.llm_review_schema import LLMFinding, LLMReviewPayload

        llm_payload = LLMReviewPayload(
            decision=Decision.FIX_REQUIRED,
            confidence="high",
            summary="Add regression coverage.",
            findings=[
                LLMFinding(
                    severity="warning",
                    code="REGRESSION_GAP",
                    message="No adjacent regression check mentioned.",
                    evidence="report section 3",
                )
            ],
            next_cursor_prompt_notes=["Add targeted regression test evidence."],
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            composite = _composite_fix_required(llm_payload=llm_payload, reviewer_mode="Rule-based + LLM")
            write_next_cursor_prompt(
                run_dir,
                run_id="task-003",
                composite=composite,
                original_request="Advising copy change",
            )
            text = (run_dir / "next_cursor_prompt.md").read_text(encoding="utf-8")
            self.assertIn("### LLM findings", text)
            self.assertIn("[REGRESSION_GAP]", text)
            self.assertIn("Add targeted regression test evidence.", text)

    def test_no_llm_section_when_llm_not_used(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            composite = _composite_fix_required(reviewer_mode="Rule-based only")
            write_next_cursor_prompt(
                run_dir,
                run_id="task-004",
                composite=composite,
                original_request="scope",
            )
            text = (run_dir / "next_cursor_prompt.md").read_text(encoding="utf-8")
            self.assertNotIn("### LLM findings", text)

    def test_verification_commands_include_advising_preset_labels(self) -> None:
        modules = detect_known_module_presets(
            "Update Advising in apps/advising/",
            "docker compose exec web python manage.py test tests.test_advisory_audit",
        )
        self.assertIn("advising", modules)
        commands = build_verification_commands(modules)
        self.assertIn("docker compose exec web python manage.py check", commands)
        self.assertIn("docker compose exec web python manage.py makemigrations --check", commands)
        self.assertIn("docker compose exec web python manage.py test tests.test_advisory_audit", commands)
        self.assertIn("docker compose exec web python manage.py test tests.test_advising_dashboard", commands)

    def test_verification_commands_without_module_do_not_invent_labels(self) -> None:
        commands = build_verification_commands([])
        self.assertEqual(
            commands,
            [
                "docker compose exec web python manage.py check",
                "docker compose exec web python manage.py makemigrations --check",
            ],
        )
        self.assertFalse(any("manage.py test" in cmd for cmd in commands))

    def test_module_detected_from_test_output_flag(self) -> None:
        modules = detect_known_module_presets("", "collect_test_output.py --module dashboard --check")
        self.assertEqual(modules, ["dashboard"])


class NextCursorPromptIntegrationTests(unittest.TestCase):
    def test_run_review_fix_required_generates_structured_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            (run_dir / "original_request.md").write_text("Scope: advising\n", encoding="utf-8")
            (run_dir / "cursor_implementation_report.md").write_text(
                "## 1. Files changed\n\n- apps/advising/views.py\n",
                encoding="utf-8",
            )
            git_ctx = GitContext(
                repo_root="/repo",
                branch="main",
                head_sha="abc",
                is_dirty=False,
                changed_files=[{"status": "M", "path": "apps/advising/views.py"}],
            )
            (run_dir / "git_context.json").write_text(json.dumps(git_ctx.to_dict(), indent=2), encoding="utf-8")
            (run_dir / "git_context.md").write_text("# git\n", encoding="utf-8")

            with patch("lib.pipeline.refresh_git_context") as refresh:
                refresh.return_value = (git_ctx, 0)
                run_review.main(["--run", str(run_dir), "--no-git"])

            text = (run_dir / "next_cursor_prompt.md").read_text(encoding="utf-8")
            self.assertIn("## Required fixes", text)
            self.assertIn("[REPORT_FORMAT]", text)


if __name__ == "__main__":
    unittest.main()
