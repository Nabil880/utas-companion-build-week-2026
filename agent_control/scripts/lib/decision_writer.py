"""Write review artifacts for a Dev Control Tower run."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .llm_review_schema import LLMReviewPayload
from .paths import GOVERNANCE_FILES, REPO_ROOT, template_file
from .reviewer_backend import CompositeReviewResult
from .rule_checks import Decision, Finding

ADVISORY_DISCLAIMER = (
    "**Advisory review only.** This decision is **not** an auto-merge authority. "
    "Human judgment remains required."
)


def _governance_index() -> list[str]:
    lines: list[str] = []
    for rel in GOVERNANCE_FILES:
        path = REPO_ROOT / rel
        if path.is_file():
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            lines.append(f"- `{rel}` (mtime {mtime})")
        else:
            lines.append(f"- `{rel}` _(missing)_")
    cursor_rules = sorted((REPO_ROOT / ".cursor" / "rules").glob("*.mdc"))
    for rule in cursor_rules:
        mtime = datetime.fromtimestamp(rule.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        rel = rule.relative_to(REPO_ROOT).as_posix()
        lines.append(f"- `{rel}` (mtime {mtime})")
    return lines


def write_review_decision(
    run_dir: Path,
    *,
    run_id: str,
    composite: CompositeReviewResult,
) -> Path:
    decision = composite.final_decision
    findings = composite.final_findings
    lines = [
        "# Review decision",
        "",
        f"**Run:** `{run_id}`",
        f"**Decision:** `{decision.value}`",
        f"**Reviewer mode:** {composite.reviewer_mode}",
        f"**Reviewer:** `{composite.reviewer_name}`",
        f"**Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        ADVISORY_DISCLAIMER,
        "",
    ]

    if composite.reviewer_mode == "Rule-based + LLM":
        lines.extend(
            [
                "## Decision trace",
                "",
                f"- **Rule-based decision:** `{composite.rule_based_decision.value}`",
                f"- **LLM suggested decision:** `{composite.llm_suggested_decision.value if composite.llm_suggested_decision else 'n/a'}`",
                f"- **Final conservative decision:** `{decision.value}`",
                "",
            ]
        )
        if composite.llm_payload and composite.llm_payload.summary:
            lines.extend(["## LLM summary", "", composite.llm_payload.summary, ""])

    if composite.llm_fallback_reason:
        lines.extend(["## LLM fallback", "", composite.llm_fallback_reason, ""])

    lines.extend(["## Findings", ""])
    if findings:
        for finding in findings:
            lines.append(f"### `{finding.code}` ({finding.severity})")
            lines.append("")
            lines.append(finding.message)
            if finding.evidence:
                lines.append("")
                lines.append(f"**Evidence:** {finding.evidence}")
            lines.append("")
    else:
        lines.append("_No rule-based findings._")
        lines.append("")

    if composite.llm_payload and composite.llm_payload.findings:
        lines.extend(["## LLM findings", ""])
        for finding in composite.llm_payload.findings:
            lines.append(f"### `{finding.code}` ({finding.severity})")
            lines.append("")
            lines.append(finding.message)
            if finding.evidence:
                lines.append("")
                lines.append(f"**Evidence:** {finding.evidence}")
            lines.append("")

    lines.extend(["## Governance index", ""])
    lines.extend(_governance_index())
    lines.append("")
    out = run_dir / "review_decision.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def write_compact_summary(
    run_dir: Path,
    *,
    run_id: str,
    composite: CompositeReviewResult,
) -> Path:
    decision = composite.final_decision
    findings = composite.final_findings
    error_count = sum(1 for f in findings if f.severity == "error")
    human_count = sum(1 for f in findings if f.severity == "human_review")
    top_codes = ", ".join(f.code for f in findings[:5]) if findings else "none"
    lines = [
        "# Compact summary",
        "",
        f"- **Run:** `{run_id}`",
        f"- **Decision:** `{decision.value}`",
        f"- **Reviewer mode:** {composite.reviewer_mode}",
        f"- **Findings:** {len(findings)} rule-based ({error_count} fix, {human_count} human review)",
        f"- **Top codes:** {top_codes}",
        "",
        ADVISORY_DISCLAIMER,
        "",
    ]
    if composite.reviewer_mode == "Rule-based + LLM" and composite.llm_suggested_decision:
        lines.append(
            f"- **LLM suggested:** `{composite.llm_suggested_decision.value}` "
            f"(final conservative: `{decision.value}`)"
        )
        lines.append("")
    if decision == Decision.FIX_REQUIRED:
        lines.append("See `next_cursor_prompt.md` for the suggested follow-up prompt.")
    elif decision == Decision.HUMAN_REVIEW_REQUIRED:
        lines.append("Review `review_decision.md` and decide manually before the next Cursor pass.")
    else:
        lines.append("Rule checks passed. Proceed with optional smoke testing per `docs/ai/SMOKE_TEST_PROTOCOL.md`.")
    if composite.llm_fallback_reason:
        lines.append("")
        lines.append(f"LLM fallback: {composite.llm_fallback_reason}")
    lines.append("")
    out = run_dir / "compact_summary.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def write_next_cursor_prompt(
    run_dir: Path,
    *,
    run_id: str,
    composite: CompositeReviewResult,
    original_request: str,
) -> Path | None:
    out = run_dir / "next_cursor_prompt.md"
    decision = composite.final_decision
    findings = composite.final_findings
    if decision != Decision.FIX_REQUIRED:
        if out.is_file():
            out.unlink()
        return None

    template = template_file("next_cursor_prompt_template.md")
    body = template.read_text(encoding="utf-8") if template.is_file() else "# Next Cursor prompt\n"

    fix_lines = []
    for idx, finding in enumerate(findings, start=1):
        if finding.severity != "error":
            continue
        fix_lines.append(f"{idx}. **[{finding.code}]** {finding.message}")
        if finding.evidence:
            fix_lines.append(f"   - Evidence: {finding.evidence}")

    if composite.llm_payload and composite.llm_payload.next_cursor_prompt_notes:
        start = len(fix_lines) + 1
        for offset, note in enumerate(composite.llm_payload.next_cursor_prompt_notes, start=start):
            fix_lines.append(f"{offset}. {note}")

    try:
        run_folder = run_dir.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        run_folder = run_dir.as_posix()

    replacements = {
        "{{RUN_ID}}": run_id,
        "{{DECISION}}": decision.value,
        "{{ORIGINAL_REQUEST_SUMMARY}}": original_request.strip().splitlines()[0][:200] if original_request.strip() else "(see original_request.md)",
        "{{REQUIRED_FIXES}}": "\n".join(fix_lines) if fix_lines else "1. Address findings listed in review_decision.md.",
        "{{RUN_FOLDER}}": run_folder,
    }
    for key, value in replacements.items():
        body = body.replace(key, value)

    out.write_text(body, encoding="utf-8")
    return out


def write_llm_review_json(run_dir: Path, *, composite: CompositeReviewResult) -> Path | None:
    if composite.llm_payload is None and not composite.llm_fallback_reason:
        return None
    payload: dict[str, Any] = {
        "reviewer_mode": composite.reviewer_mode,
        "rule_based_decision": composite.rule_based_decision.value,
        "llm_suggested_decision": (
            composite.llm_suggested_decision.value if composite.llm_suggested_decision else None
        ),
        "final_decision": composite.final_decision.value,
        "fallback_reason": composite.llm_fallback_reason,
    }
    if composite.llm_payload is not None:
        payload["llm_review"] = composite.llm_payload.raw
    out = run_dir / "llm_review.json"
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out


def write_llm_review_md(run_dir: Path, *, composite: CompositeReviewResult) -> Path | None:
    if composite.llm_payload is None and not composite.llm_fallback_reason:
        return None

    lines = [
        "# LLM review",
        "",
        f"**Reviewer mode:** {composite.reviewer_mode}",
        "",
        ADVISORY_DISCLAIMER,
        "",
    ]
    if composite.llm_fallback_reason:
        lines.extend(["## Fallback", "", composite.llm_fallback_reason, ""])
    if composite.llm_payload:
        payload = composite.llm_payload
        lines.extend(
            [
                f"**Suggested decision:** `{payload.decision.value}`",
                f"**Confidence:** `{payload.confidence}`",
                "",
                "## Summary",
                "",
                payload.summary,
                "",
            ]
        )
        if payload.human_review_reason:
            lines.extend(["## Human review reason", "", payload.human_review_reason, ""])
        if payload.findings:
            lines.extend(["## Findings", ""])
            for finding in payload.findings:
                lines.append(f"- **[{finding.code}]** ({finding.severity}) {finding.message}")
                if finding.evidence:
                    lines.append(f"  - Evidence: {finding.evidence}")
            lines.append("")
        if payload.next_cursor_prompt_notes:
            lines.extend(["## Next Cursor prompt notes", ""])
            for note in payload.next_cursor_prompt_notes:
                lines.append(f"- {note}")
            lines.append("")
    out = run_dir / "llm_review.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out
