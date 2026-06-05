"""Deterministic Phase 0 rule checks for Dev Control Tower."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Literal

from .git_context import GitContext, app_packages, changed_paths, migration_paths
from .report_parser import (
    ParsedReport,
    authorizes_cross_module,
    extract_scope_tokens,
)

Severity = Literal["error", "human_review", "info"]

UI_CONTRACT_TERMS = (
    "pillar",
    "kpi",
    "measurement dashboard",
    "strategic mapping",
    "internal evidence",
)

WORKFLOW_PATH_HINTS = (
    "/views.py",
    "/services.py",
    "/workflows/",
    "apps/workflows/",
)


class Decision(str, Enum):
    ACCEPTED = "ACCEPTED"
    FIX_REQUIRED = "FIX REQUIRED"
    HUMAN_REVIEW_REQUIRED = "HUMAN REVIEW REQUIRED"


@dataclass(frozen=True)
class Finding:
    code: str
    severity: Severity
    message: str
    evidence: str = ""


def _substantive_app_paths(paths: list[str]) -> list[str]:
    substantive: list[str] = []
    for path in paths:
        normalized = path.replace("\\", "/")
        if not normalized.startswith("apps/"):
            continue
        if "/migrations/" in normalized:
            continue
        if normalized.endswith(".py"):
            substantive.append(normalized)
    return substantive


def _workflow_related_paths(paths: list[str]) -> list[str]:
    related: list[str] = []
    for path in paths:
        normalized = path.replace("\\", "/")
        if any(hint in normalized for hint in WORKFLOW_PATH_HINTS):
            related.append(normalized)
    return related


def _template_paths(paths: list[str]) -> list[str]:
    return [p for p in paths if p.replace("\\", "/").startswith("templates/") and p.endswith((".html", ".txt"))]


def _scan_ui_contract_violations(diff_text: str, template_paths: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    haystack = diff_text.lower()
    for term in UI_CONTRACT_TERMS:
        if term in haystack:
            findings.append(
                Finding(
                    code="UI_CONTRACT_KEYWORDS",
                    severity="error",
                    message=(
                        f"Changed template diff appears to introduce staff-facing internal "
                        f"strategy term: '{term}'."
                    ),
                    evidence=f"Matched in diff for: {', '.join(template_paths) or 'templates/'}",
                )
            )
            break
    return findings


def _scope_authorized(scope_tokens: set[str], app_name: str, combined_text: str) -> bool:
    if not scope_tokens:
        return True
    if app_name in scope_tokens:
        return True
    if authorizes_cross_module(combined_text):
        return True
    return False


def run_rule_checks(
    *,
    original_request: str | None,
    report: ParsedReport | None,
    test_output: str | None,
    git_ctx: GitContext | None,
) -> list[Finding]:
    findings: list[Finding] = []
    paths = changed_paths(git_ctx)
    diff_text = (git_ctx.truncated_diff if git_ctx else "") or ""

    if original_request is None:
        findings.append(
            Finding(
                code="INPUT_MISSING",
                severity="human_review",
                message="Missing required input: original_request.md",
            )
        )
    if report is None:
        findings.append(
            Finding(
                code="INPUT_MISSING",
                severity="human_review",
                message="Missing required input: cursor_implementation_report.md",
            )
        )
        return findings

    if report.missing_sections:
        missing = ", ".join(report.missing_sections)
        findings.append(
            Finding(
                code="REPORT_FORMAT",
                severity="error",
                message=(
                    "Cursor implementation report is missing standard AGENTS.md final "
                    f"report sections: {missing}."
                ),
                evidence="Expected sections: files changed, migrations, commands/tests, implemented, open issues.",
            )
        )

    migrations_in_git = migration_paths(paths)
    if migrations_in_git and report.claims_no_migrations:
        findings.append(
            Finding(
                code="MIGRATION_MISMATCH",
                severity="error",
                message="Migration files changed in git context but report claims no migrations.",
                evidence=", ".join(migrations_in_git),
            )
        )
    if report.claims_migrations and not migrations_in_git:
        findings.append(
            Finding(
                code="MIGRATION_MISMATCH",
                severity="error",
                message="Report claims migrations were created but no migration files appear in git context.",
                evidence=report.sections.get("migrations", "")[:300],
            )
        )

    substantive = _substantive_app_paths(paths)
    if substantive:
        check_evidence = report.has_check_command or (
            test_output and "manage.py check" in test_output.lower()
        )
        if not check_evidence:
            findings.append(
                Finding(
                    code="CHECK_NOT_RUN",
                    severity="error",
                    message=(
                        "Substantive apps/ changes detected without evidence of "
                        "`docker compose exec web python manage.py check`."
                    ),
                    evidence=", ".join(substantive[:8]),
                )
            )

    workflow_paths = _workflow_related_paths(paths)
    if workflow_paths and not report.mentions_audit:
        findings.append(
            Finding(
                code="WORKFLOW_NO_AUDIT_NOTE",
                severity="error",
                message=(
                    "Workflow/view/service files changed but implementation report does not "
                    "mention audit logging."
                ),
                evidence=", ".join(workflow_paths[:8]),
            )
        )

    template_paths = _template_paths(paths)
    if template_paths and diff_text:
        findings.extend(_scan_ui_contract_violations(diff_text, template_paths))

    apps = app_packages(paths)
    combined_text = (original_request or "") + "\n" + report.raw_text
    if len(apps) >= 2 and not authorizes_cross_module(combined_text):
        findings.append(
            Finding(
                code="CROSS_MODULE",
                severity="human_review",
                message=(
                    "Diff spans multiple app packages without clear cross-module authorization "
                    "in the original request or implementation report."
                ),
                evidence=", ".join(sorted(apps)),
            )
        )

    scope_tokens = extract_scope_tokens((original_request or "") + "\n" + report.raw_text)
    if scope_tokens:
        out_of_scope_apps = sorted(app for app in apps if not _scope_authorized(scope_tokens, app, combined_text))
        if out_of_scope_apps:
            findings.append(
                Finding(
                    code="OUT_OF_SCOPE",
                    severity="human_review",
                    message="Files changed outside the module scope described in the request/report.",
                    evidence=f"Out-of-scope apps: {', '.join(out_of_scope_apps)}; scope tokens: {', '.join(sorted(scope_tokens))}",
                )
            )

    if git_ctx and git_ctx.collection_error:
        findings.append(
            Finding(
                code="GIT_CONTEXT_ERROR",
                severity="human_review",
                message="Git context could not be collected reliably.",
                evidence=git_ctx.collection_error,
            )
        )

    return findings


def aggregate_decision(findings: list[Finding]) -> Decision:
    if any(f.severity == "error" for f in findings):
        return Decision.FIX_REQUIRED
    if any(f.severity == "human_review" for f in findings):
        return Decision.HUMAN_REVIEW_REQUIRED
    return Decision.ACCEPTED
