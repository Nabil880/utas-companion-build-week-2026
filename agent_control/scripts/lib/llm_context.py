"""Build compact context bundles for LLM review."""

from __future__ import annotations

import json
from pathlib import Path

from .git_context import GitContext, changed_paths
from .paths import AGENT_CONTROL_DIR, GOVERNANCE_FILES, REPO_ROOT
from .report_parser import ParsedReport
from .rule_checks import Decision, Finding

MAX_SECTION_CHARS = 12_000
MAX_GOVERNANCE_EXCERPT = 2_500
MAX_GIT_DIFF_CHARS = 8_000
MAX_AGENT_EXCERPT = 1_500


def _truncate(text: str | None, limit: int, *, label: str) -> str:
    if not text:
        return f"({label} not provided)"
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n... [{label} truncated at {limit} characters] ..."


def _git_summary(git_ctx: GitContext | None, git_context_md: str | None) -> str:
    if git_context_md:
        return _truncate(git_context_md, MAX_GIT_DIFF_CHARS, label="git_context.md")
    if git_ctx is None:
        return "(git context not available)"
    paths = changed_paths(git_ctx)
    parts = [
        f"branch={git_ctx.branch}",
        f"head={git_ctx.head_sha}",
        f"dirty={git_ctx.is_dirty}",
        f"changed_files={len(paths)}",
    ]
    if paths:
        parts.append("paths: " + ", ".join(paths[:40]))
    if git_ctx.truncated_diff:
        parts.append("diff_excerpt:\n" + _truncate(git_ctx.truncated_diff, MAX_GIT_DIFF_CHARS, label="git diff"))
    if git_ctx.collection_error:
        parts.append(f"collection_error: {git_ctx.collection_error}")
    return "\n".join(parts)


def _governance_excerpts() -> str:
    blocks: list[str] = []
    for rel in GOVERNANCE_FILES:
        path = REPO_ROOT / rel
        if path.is_file():
            blocks.append(f"## {rel}\n{_truncate(path.read_text(encoding='utf-8'), MAX_GOVERNANCE_EXCERPT, label=rel)}")
    rules_dir = REPO_ROOT / ".cursor" / "rules"
    for rule in sorted(rules_dir.glob("*.mdc")):
        rel = rule.relative_to(REPO_ROOT).as_posix()
        blocks.append(f"## {rel}\n{_truncate(rule.read_text(encoding='utf-8'), MAX_GOVERNANCE_EXCERPT, label=rel)}")
    agents_dir = AGENT_CONTROL_DIR / "agents"
    for agent in sorted(agents_dir.glob("*.md")):
        rel = agent.relative_to(REPO_ROOT).as_posix()
        blocks.append(f"## {rel}\n{_truncate(agent.read_text(encoding='utf-8'), MAX_AGENT_EXCERPT, label=rel)}")
    return "\n\n".join(blocks)


def _rule_findings_text(findings: list[Finding]) -> str:
    if not findings:
        return "(no rule-based findings)"
    lines: list[str] = []
    for finding in findings:
        lines.append(f"- [{finding.severity}] {finding.code}: {finding.message}")
        if finding.evidence:
            lines.append(f"  evidence: {finding.evidence}")
    return "\n".join(lines)


def build_llm_context_bundle(
    *,
    original_request: str | None,
    report: ParsedReport | None,
    test_output: str | None,
    git_ctx: GitContext | None,
    git_context_md: str | None,
    rule_decision: Decision,
    rule_findings: list[Finding],
) -> dict[str, str]:
    return {
        "original_request": _truncate(original_request, MAX_SECTION_CHARS, label="original_request"),
        "implementation_report": _truncate(
            report.raw_text if report else None,
            MAX_SECTION_CHARS,
            label="implementation_report",
        ),
        "optional_test_output": _truncate(test_output, MAX_SECTION_CHARS, label="optional_test_output"),
        "git_context": _git_summary(git_ctx, git_context_md),
        "rule_based_decision": rule_decision.value,
        "rule_based_findings": _rule_findings_text(rule_findings),
        "governance_excerpts": _governance_excerpts(),
    }


def context_bundle_to_json(bundle: dict[str, str]) -> str:
    return json.dumps(bundle, indent=2)
