"""Link existing Committee rows to canonical CommitteeDefinition records (CR-1B)."""

from __future__ import annotations

from dataclasses import dataclass, field

from apps.accounts.committee_definitions import definition_lookup_by_name, scope_allows_definition_link
from apps.accounts.models import Committee, CommitteeDefinition


@dataclass
class CommitteeLinkRow:
    committee_id: int
    committee_name: str
    scope_level: str
    branch: str
    unit: str
    department: str
    definition_key: str = ""
    status: str = ""
    reason: str = ""


@dataclass
class CommitteeLinkReport:
    linked: list[CommitteeLinkRow] = field(default_factory=list)
    already_linked: list[CommitteeLinkRow] = field(default_factory=list)
    ambiguous: list[CommitteeLinkRow] = field(default_factory=list)
    unmatched: list[CommitteeLinkRow] = field(default_factory=list)
    scope_mismatch: list[CommitteeLinkRow] = field(default_factory=list)
    skipped_custom: list[CommitteeLinkRow] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {
            "linked": len(self.linked),
            "already_linked": len(self.already_linked),
            "ambiguous": len(self.ambiguous),
            "unmatched": len(self.unmatched),
            "scope_mismatch": len(self.scope_mismatch),
            "skipped_custom": len(self.skipped_custom),
        }


def _row_from_committee(committee: Committee, **kwargs) -> CommitteeLinkRow:
    return CommitteeLinkRow(
        committee_id=committee.pk,
        committee_name=committee.name,
        scope_level=committee.scope_level,
        branch=committee.branch or "",
        unit=committee.unit or "",
        department=committee.department or "",
        **kwargs,
    )


def build_committee_link_report(*, committees=None) -> CommitteeLinkReport:
    report = CommitteeLinkReport()
    qs = committees if committees is not None else Committee.objects.select_related("definition").order_by("id")
    for committee in qs:
        if committee.definition_id:
            report.already_linked.append(
                _row_from_committee(
                    committee,
                    definition_key=committee.definition.key,
                    status="already_linked",
                )
            )
            continue

        definitions = definition_lookup_by_name(committee.name)
        if not definitions:
            report.unmatched.append(
                _row_from_committee(
                    committee,
                    status="unmatched",
                    reason="No canonical definition matches this name",
                )
            )
            continue

        compatible = [
            definition
            for definition in definitions
            if scope_allows_definition_link(committee=committee, definition=definition)
        ]
        blocked = [
            definition
            for definition in definitions
            if not scope_allows_definition_link(committee=committee, definition=definition)
        ]

        if len(compatible) == 1:
            definition = compatible[0]
            report.linked.append(
                _row_from_committee(
                    committee,
                    definition_key=definition.key,
                    status="linked",
                    reason="Name/alias match with compatible scope",
                )
            )
        elif len(compatible) > 1:
            keys = ", ".join(item.key for item in compatible)
            report.ambiguous.append(
                _row_from_committee(
                    committee,
                    status="ambiguous",
                    reason=f"Multiple compatible definitions: {keys}",
                )
            )
        elif blocked:
            keys = ", ".join(item.key for item in blocked)
            report.scope_mismatch.append(
                _row_from_committee(
                    committee,
                    definition_key=blocked[0].key if len(blocked) == 1 else "",
                    status="scope_mismatch",
                    reason=f"Name matches but scope blocks link ({keys})",
                )
            )
        else:
            report.skipped_custom.append(
                _row_from_committee(
                    committee,
                    status="skipped_custom",
                    reason="Custom committee; no safe canonical link",
                )
            )
    return report


def apply_committee_link_report(report: CommitteeLinkReport) -> int:
    updated = 0
    for row in report.linked:
        committee = Committee.objects.filter(pk=row.committee_id, definition__isnull=True).first()
        if not committee:
            continue
        definition = CommitteeDefinition.objects.filter(key=row.definition_key, active=True).first()
        if not definition:
            continue
        committee.definition = definition
        committee.save(update_fields=["definition", "updated_at"])
        updated += 1
    return updated


def format_committee_link_report(report: CommitteeLinkReport, *, apply_mode: bool = False) -> str:
    mode = "apply" if apply_mode else "dry-run"
    lines = [
        f"Committee definition linker ({mode})",
        "Counts: " + ", ".join(f"{key}={value}" for key, value in report.counts().items()),
        "",
    ]
    sections = [
        ("LINKED", report.linked),
        ("ALREADY_LINKED", report.already_linked),
        ("AMBIGUOUS", report.ambiguous),
        ("UNMATCHED", report.unmatched),
        ("SCOPE_MISMATCH", report.scope_mismatch),
        ("SKIPPED_CUSTOM", report.skipped_custom),
    ]
    for title, rows in sections:
        lines.append(f"## {title} ({len(rows)})")
        if not rows:
            lines.append("(none)")
        for row in rows:
            detail = f"- committee #{row.committee_id} {row.committee_name} ({row.scope_level})"
            if row.definition_key:
                detail += f" → {row.definition_key}"
            if row.reason:
                detail += f" | {row.reason}"
            lines.append(detail)
        lines.append("")
    return "\n".join(lines)
