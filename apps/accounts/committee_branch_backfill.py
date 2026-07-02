"""Committee branch normalization backfill helpers (BS-1)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from apps.accounts.committee_branch_scope import normalize_branch_value
from apps.accounts.models import Committee
from apps.accounts.utas_branches import branch_from_config_value

REASON_ALREADY_CANONICAL = "already_canonical"
REASON_BLANK = "blank_branch"
REASON_CANDIDATE = "candidate"
REASON_UNRECOGNIZED = "unrecognized"
REASON_DUPLICATE_CONFLICT = "duplicate_conflict"


@dataclass
class CommitteeBranchBackfillReport:
    total: int = 0
    already_canonical: int = 0
    skipped_blank: int = 0
    candidates: list[tuple[int, str, str]] = field(default_factory=list)
    unresolved: list[tuple[int, str, str]] = field(default_factory=list)
    duplicate_groups: list[list[int]] = field(default_factory=list)


def _identity_tuple(
    committee: Committee,
    *,
    branch_value: str,
) -> tuple[str, str, str, str, str]:
    return (
        (committee.name or "").strip(),
        committee.scope_level,
        (committee.unit or "").strip(),
        (committee.department or "").strip(),
        branch_value.casefold() if branch_value else "",
    )


def classify_committee_branch(committee: Committee) -> tuple[str, str | None]:
    raw = (committee.branch or "").strip()
    if not raw:
        return REASON_BLANK, None
    normalized = normalize_branch_value(raw)
    if branch_from_config_value(raw) and raw == normalized:
        return REASON_ALREADY_CANONICAL, None
    if branch_from_config_value(normalized):
        return REASON_CANDIDATE, normalized
    return REASON_UNRECOGNIZED, None


def _has_duplicate_branch_conflict(committee: Committee, proposed: str) -> bool:
    return (
        Committee.objects.filter(
            name=committee.name,
            scope_level=committee.scope_level,
            branch=proposed,
            unit=committee.unit,
            department=committee.department,
        )
        .exclude(pk=committee.pk)
        .exists()
    )


def build_committee_branch_backfill_report(
    queryset=None,
) -> CommitteeBranchBackfillReport:
    qs = queryset if queryset is not None else Committee.objects.all()
    committees = list(qs.order_by("id"))
    report = CommitteeBranchBackfillReport(total=len(committees))

    duplicate_member_ids: set[int] = set()
    groups: dict[tuple, list[Committee]] = defaultdict(list)
    for committee in committees:
        raw = (committee.branch or "").strip()
        if not raw:
            continue
        normalized = normalize_branch_value(raw)
        if not branch_from_config_value(raw) and not branch_from_config_value(normalized):
            continue
        key = _identity_tuple(committee, branch_value=normalized)
        groups[key].append(committee)

    for members in groups.values():
        if len(members) < 2:
            continue
        raw_variants = {(m.branch or "").strip() for m in members}
        if len(raw_variants) > 1:
            ids = [m.pk for m in members]
            report.duplicate_groups.append(ids)
            duplicate_member_ids.update(ids)

    for committee in committees:
        reason, proposed = classify_committee_branch(committee)
        if reason == REASON_BLANK:
            report.skipped_blank += 1
        elif reason == REASON_ALREADY_CANONICAL:
            report.already_canonical += 1
        elif reason == REASON_CANDIDATE and proposed:
            if committee.pk in duplicate_member_ids or _has_duplicate_branch_conflict(
                committee, proposed
            ):
                report.unresolved.append((committee.pk, committee.branch, REASON_DUPLICATE_CONFLICT))
            else:
                report.candidates.append((committee.pk, committee.branch, proposed))
        else:
            report.unresolved.append(
                (committee.pk, committee.branch, REASON_UNRECOGNIZED if reason != REASON_CANDIDATE else reason)
            )

    return report


def apply_committee_branch_backfill(report: CommitteeBranchBackfillReport) -> int:
    updated = 0
    for committee_id, _raw, proposed in report.candidates:
        committee = Committee.objects.filter(pk=committee_id).first()
        if not committee:
            continue
        reason, normalized = classify_committee_branch(committee)
        if reason != REASON_CANDIDATE or not normalized or normalized != proposed:
            continue
        if _has_duplicate_branch_conflict(committee, normalized):
            continue
        committee.branch = normalized
        committee.save(update_fields=["branch", "updated_at"])
        updated += 1
    return updated
