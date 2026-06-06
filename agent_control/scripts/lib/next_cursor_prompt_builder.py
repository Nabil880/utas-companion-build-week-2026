"""Build structured next_cursor_prompt.md for FIX REQUIRED runs."""

from __future__ import annotations

import re
from pathlib import Path

from .paths import REPO_ROOT
from .reviewer_backend import CompositeReviewResult
from .rule_checks import Decision, Finding
from .run_metadata import load_run_metadata
from .test_presets import load_presets

DEFAULT_CONSTRAINTS = (
    "Do not touch unrelated modules.",
    "Do not change production behavior unless explicitly requested.",
    "Preserve existing UI patterns.",
    "Keep staff-facing wording operational.",
    "Keep central audit-log expectations in mind for workflow changes.",
)


def _run_folder_display(run_dir: Path) -> str:
    try:
        return run_dir.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return run_dir.as_posix()


def _original_request_summary(original_request: str) -> str:
    if not original_request.strip():
        return "(see original_request.md)"
    for line in original_request.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped[:300]
    return original_request.strip().splitlines()[0][:300]


def detect_known_module_presets(
    original_request: str,
    test_output: str | None,
) -> list[str]:
    """Detect module preset names from request and optional test output text."""
    presets = load_presets()
    found: list[str] = []
    seen: set[str] = set()
    combined = f"{original_request}\n{test_output or ''}"

    for match in re.finditer(r"--module\s+([a-zA-Z0-9_]+)", combined):
        name = match.group(1)
        if name in presets and name not in seen:
            seen.add(name)
            found.append(name)

    lowered = combined.lower()
    for name in presets:
        if name in seen:
            continue
        if (
            name.replace("_", " ") in lowered
            or f"apps/{name}" in lowered
            or f"apps.{name}" in lowered
            or f"**{name.replace('_', ' ')}" in lowered
        ):
            seen.add(name)
            found.append(name)

    for name, preset in presets.items():
        if name in seen:
            continue
        for label in preset.tests:
            if label in combined:
                seen.add(name)
                found.append(name)
                break

    return found


def resolve_module_names_for_verification(
    run_dir: Path,
    original_request: str,
    test_output: str | None,
) -> list[str]:
    metadata = load_run_metadata(run_dir)
    if metadata:
        modules = metadata.get("modules") or []
        if isinstance(modules, list) and modules:
            presets = load_presets()
            return [name for name in modules if isinstance(name, str) and name in presets]
    return detect_known_module_presets(original_request, test_output)


def resolve_explicit_test_labels(run_dir: Path) -> list[str]:
    metadata = load_run_metadata(run_dir)
    if not metadata:
        return []
    labels = metadata.get("test_labels") or []
    if not isinstance(labels, list):
        return []
    return [label for label in labels if isinstance(label, str) and label.strip()]


def build_verification_commands(
    module_names: list[str],
    *,
    explicit_test_labels: list[str] | None = None,
    check: bool = True,
    makemigrations_check: bool = True,
) -> list[str]:
    """Suggest Docker verification commands using known preset labels only."""
    commands: list[str] = []
    if check:
        commands.append("docker compose exec web python manage.py check")
    if makemigrations_check:
        commands.append("docker compose exec web python manage.py makemigrations --check")

    presets = load_presets()
    seen_labels: set[str] = set()

    for name in module_names:
        preset = presets.get(name)
        if preset is None:
            continue
        for label in preset.tests:
            if label in seen_labels:
                continue
            seen_labels.add(label)
            commands.append(f"docker compose exec web python manage.py test {label}")

    for label in explicit_test_labels or []:
        if label in seen_labels:
            continue
        seen_labels.add(label)
        commands.append(f"docker compose exec web python manage.py test {label}")

    if not commands:
        commands = [
            "docker compose exec web python manage.py check",
            "docker compose exec web python manage.py makemigrations --check",
        ]
    return commands


def _verification_flags_from_metadata(run_dir: Path) -> tuple[bool, bool, list[str]]:
    metadata = load_run_metadata(run_dir)
    if not metadata:
        return True, True, []
    check = bool(metadata.get("check", True))
    makemigrations_check = bool(metadata.get("makemigrations_check", True))
    explicit = resolve_explicit_test_labels(run_dir)
    return check, makemigrations_check, explicit


def _format_rule_finding_bullet(finding: Finding) -> str:
    text = f"**[{finding.code}]** ({finding.severity}) {finding.message}"
    if finding.evidence:
        text += f" — Evidence: {finding.evidence}"
    return f"- {text}"


def _build_required_fixes(composite: CompositeReviewResult) -> list[str]:
    items: list[str] = []
    for finding in composite.final_findings:
        if finding.severity == "error":
            line = f"**[{finding.code}]** {finding.message}"
            if finding.evidence:
                line += f" (Evidence: {finding.evidence})"
            items.append(line)

    if composite.llm_payload and composite.llm_payload.next_cursor_prompt_notes:
        for note in composite.llm_payload.next_cursor_prompt_notes:
            items.append(note)

    if not items:
        items.append("Address all findings listed in review_decision.md.")

    return [f"{index}. {item}" for index, item in enumerate(items, start=1)]


def _llm_output_available(composite: CompositeReviewResult) -> bool:
    return composite.llm_payload is not None and composite.reviewer_mode == "Rule-based + LLM"


def build_next_cursor_prompt_markdown(
    *,
    run_id: str,
    run_dir: Path,
    composite: CompositeReviewResult,
    original_request: str,
    test_output: str | None = None,
) -> str:
    if composite.final_decision != Decision.FIX_REQUIRED:
        raise ValueError("next_cursor_prompt is only generated for FIX REQUIRED decisions.")

    module_names = resolve_module_names_for_verification(run_dir, original_request, test_output)
    check, makemigrations_check, explicit_labels = _verification_flags_from_metadata(run_dir)
    verification_commands = build_verification_commands(
        module_names,
        explicit_test_labels=explicit_labels,
        check=check,
        makemigrations_check=makemigrations_check,
    )
    required_fixes = _build_required_fixes(composite)

    lines = [
        f"# Next Cursor prompt — {run_id}",
        "",
        "## Context",
        f"- Original request: {_original_request_summary(original_request)}",
        f"- Current review decision: {composite.final_decision.value}",
        f"- Reviewer mode: {composite.reviewer_mode}",
        f"- Run folder: `{_run_folder_display(run_dir)}`",
        "",
        "## Required fixes",
        *required_fixes,
        "",
        "## Important constraints",
    ]
    for constraint in DEFAULT_CONSTRAINTS:
        lines.append(f"- {constraint}")
    lines.extend(["", "## Evidence from review", "", "### Rule-based findings"])

    if composite.final_findings:
        for finding in composite.final_findings:
            lines.append(_format_rule_finding_bullet(finding))
    else:
        lines.append("- _No rule-based findings recorded._")

    if _llm_output_available(composite):
        lines.extend(["", "### LLM findings"])
        payload = composite.llm_payload
        assert payload is not None
        if payload.findings:
            for finding in payload.findings:
                text = f"**[{finding.code}]** ({finding.severity}) {finding.message}"
                if finding.evidence:
                    text += f" — Evidence: {finding.evidence}"
                lines.append(f"- {text}")
        else:
            lines.append("- _No structured LLM findings._")
        if payload.summary:
            lines.append(f"- Summary: {payload.summary}")

    lines.extend(["", "## Verification commands", "", "```bash"])
    lines.extend(verification_commands)
    lines.extend(
        [
            "```",
            "",
            "## Report back",
            "",
            "Use the standard compact final report:",
            "",
            "1. Files changed",
            "2. Migrations created",
            "3. Docker commands/tests run",
            "4. What was implemented/fixed/updated",
            "5. Open issues / next phase",
            "",
        ]
    )
    return "\n".join(lines)
