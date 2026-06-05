"""Write review artifacts for a Dev Control Tower run."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .paths import GOVERNANCE_FILES, REPO_ROOT, template_file
from .rule_checks import Decision, Finding

PHASE0_DISCLAIMER = (
    "**Phase 0 rule-based review only.** This decision is advisory and is **not** an "
    "auto-merge authority. Human judgment remains required."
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
    decision: Decision,
    findings: list[Finding],
    reviewer: str,
) -> Path:
    lines = [
        "# Review decision",
        "",
        f"**Run:** `{run_id}`",
        f"**Decision:** `{decision.value}`",
        f"**Reviewer:** `{reviewer}`",
        f"**Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        PHASE0_DISCLAIMER,
        "",
        "## Findings",
        "",
    ]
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
        lines.append("_No findings. Rule checks passed._")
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
    decision: Decision,
    findings: list[Finding],
) -> Path:
    error_count = sum(1 for f in findings if f.severity == "error")
    human_count = sum(1 for f in findings if f.severity == "human_review")
    top_codes = ", ".join(f.code for f in findings[:5]) if findings else "none"
    lines = [
        "# Compact summary",
        "",
        f"- **Run:** `{run_id}`",
        f"- **Decision:** `{decision.value}`",
        f"- **Findings:** {len(findings)} total ({error_count} fix, {human_count} human review)",
        f"- **Top codes:** {top_codes}",
        "",
        PHASE0_DISCLAIMER,
        "",
    ]
    if decision == Decision.FIX_REQUIRED:
        lines.append("See `next_cursor_prompt.md` for the suggested follow-up prompt.")
    elif decision == Decision.HUMAN_REVIEW_REQUIRED:
        lines.append("Review `review_decision.md` and decide manually before the next Cursor pass.")
    else:
        lines.append("Rule checks passed. Proceed with optional smoke testing per `docs/ai/SMOKE_TEST_PROTOCOL.md`.")
    lines.append("")
    out = run_dir / "compact_summary.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def write_next_cursor_prompt(
    run_dir: Path,
    *,
    run_id: str,
    decision: Decision,
    findings: list[Finding],
    original_request: str,
) -> Path | None:
    out = run_dir / "next_cursor_prompt.md"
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
