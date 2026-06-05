"""Parse Cursor implementation reports against AGENTS.md final-report structure."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

REQUIRED_SECTIONS = (
    ("files_changed", ("files changed",)),
    ("migrations", ("migrations", "migration")),
    ("commands_tests", ("commands/tests run", "commands run", "tests run", "docker commands")),
    (
        "implemented",
        (
            "what was implemented",
            "what was fixed",
            "what was updated",
            "implemented / fixed",
            "implemented/fixed",
        ),
    ),
    ("open_issues", ("open issues", "next phase", "follow-up", "follow up")),
)

MIGRATION_NONE_PATTERNS = (
    r"\bnone\b",
    r"\bn/?a\b",
    r"no migrations?",
    r"not applicable",
    r"—",
    r"-+\s*$",
)

MIGRATION_CREATED_PATTERNS = (
    r"migration(s)?\s+(created|added|generated)",
    r"new migration",
    r"makemigrations",
    r"`[^`]*migrations/[^`]+`",
    r"apps/[^\s]+/migrations/\d+",
)

AUDIT_NOTE_PATTERNS = (
    r"\baudit\b",
    r"auditlog",
    r"audit log",
    r"central audit",
    r"scoped audit",
    r"audit logging",
    r"audit entries?",
)

CHECK_COMMAND_PATTERN = re.compile(
    r"docker\s+compose\s+exec\s+web\s+python\s+manage\.py\s+check",
    re.IGNORECASE,
)


@dataclass
class ParsedReport:
    raw_text: str
    sections: dict[str, str] = field(default_factory=dict)
    missing_sections: list[str] = field(default_factory=list)
    has_check_command: bool = False
    claims_migrations: bool = False
    claims_no_migrations: bool = False
    mentions_audit: bool = False

    @property
    def is_complete(self) -> bool:
        return not self.missing_sections


def _normalize_heading(text: str) -> str:
    return re.sub(r"[^a-z0-9 /]+", " ", text.lower()).strip()


def _extract_numbered_sections(text: str) -> dict[str, str]:
    """Best-effort extraction of numbered final-report sections."""
    sections: dict[str, str] = {}
    pattern = re.compile(
        r"(?m)^\s*(?:#{1,4}\s*)?(?:\*\*)?\s*(\d+)\.\s*([^\n*]+?)(?:\*\*)?\s*$"
    )
    matches = list(pattern.finditer(text))
    for idx, match in enumerate(matches):
        number = match.group(1)
        title = _normalize_heading(match.group(2))
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        sections[number] = f"{title}\n{body}".strip()
    return sections


def _section_body_for_key(numbered: dict[str, str], aliases: tuple[str, ...]) -> str:
    for body in numbered.values():
        first_line = body.split("\n", 1)[0].lower()
        if any(alias in first_line for alias in aliases):
            return body.split("\n", 1)[1].strip() if "\n" in body else ""
    joined = "\n".join(numbered.values())
    for alias in aliases:
        if alias in joined.lower():
            return joined
    return ""


def parse_implementation_report(text: str) -> ParsedReport:
    numbered = _extract_numbered_sections(text)
    parsed = ParsedReport(raw_text=text)

    for key, aliases in REQUIRED_SECTIONS:
        body = _section_body_for_key(numbered, aliases)
        parsed.sections[key] = body
        if not body.strip():
            parsed.missing_sections.append(key)

    combined = text.lower()
    parsed.has_check_command = bool(CHECK_COMMAND_PATTERN.search(text))

    migrations_text = parsed.sections.get("migrations", "").lower()
    parsed.claims_no_migrations = any(re.search(p, migrations_text, re.I) for p in MIGRATION_NONE_PATTERNS)
    parsed.claims_migrations = any(re.search(p, migrations_text, re.I) for p in MIGRATION_CREATED_PATTERNS)

    parsed.mentions_audit = any(re.search(p, combined, re.I) for p in AUDIT_NOTE_PATTERNS)
    return parsed


def extract_scope_tokens(text: str) -> set[str]:
    """Heuristic module/scope tokens from request or report text."""
    tokens: set[str] = set()
    normalized = text.lower()
    for match in re.finditer(r"apps\.([a-z_]+)|apps/([a-z_]+)/", normalized):
        token = match.group(1) or match.group(2)
        if token:
            tokens.add(token)
    for match in re.finditer(r"`([a-z_]+)`", normalized):
        token = match.group(1)
        if len(token) > 2:
            tokens.add(token)
    known_modules = (
        "advising",
        "cdp_builder",
        "exam_moderation",
        "course_audit",
        "dashboard",
        "workflows",
        "accounts",
        "certificates",
        "final_year_projects",
        "department_resources",
        "academic_operations",
        "observatory",
        "final_results",
        "catalog",
        "artifacts",
        "auth_security",
        "platform_ai",
        "agent_control",
    )
    for module in known_modules:
        if module.replace("_", " ") in normalized or module in normalized:
            tokens.add(module)
    return tokens


def authorizes_cross_module(text: str) -> bool:
    lowered = text.lower()
    phrases = (
        "cross-module",
        "cross module",
        "multiple modules",
        "multiple apps",
        "spans modules",
        "authorized",
        "explicitly approved",
        "out of scope for this run",
    )
    return any(phrase in lowered for phrase in phrases)
