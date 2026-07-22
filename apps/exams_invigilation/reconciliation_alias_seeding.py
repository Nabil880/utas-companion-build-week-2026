"""Reconciliation-assisted alias seeding for invigilation staff matching."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
)
from apps.accounts.staff_org import CANONICAL_ENGINEERING_DEPT, UNITS_BY_DEPARTMENT
from apps.exams_invigilation.scope import profile_matches_cycle_scope
from apps.exams_invigilation.services.staff_matching import (
    _expanded_name_tokens,
    _token_spelling_variants,
    normalize_invigilator_name,
)
from apps.exams_invigilation.services.staff_matching_review_services import (
    _apply_profile_to_cycle_names,
)
from apps.exams_invigilation.services.staff_name_safety import (
    WEAK_NAME_TOKENS,
    is_unsafe_token_only_match,
    surname_anchor_ok,
)
from apps.exams_invigilation.staff_profile_reconciliation import (
    build_reconciliation_report,
    default_input_path,
    parse_teams_staff_export,
)

User = get_user_model()

ACTION_SEED = "SEED_ALIAS_AND_CONFIRM"
ACTION_MANUAL = "MANUAL_REVIEW"
ACTION_SKIP_CONFIRMED = "SKIP_ALREADY_CONFIRMED"
ACTION_SKIP_CONFLICT = "SKIP_CONFLICT"
ACTION_SKIP_NOT_APPROVED = "SKIP_NOT_APPROVED"

CONFIDENCE_HIGH = "HIGH"
CONFIDENCE_MEDIUM = "MEDIUM"
CONFIDENCE_LOW = "LOW"

HIGH_SCORE_THRESHOLD = 0.85
MEDIUM_SCORE_THRESHOLD = 0.65
COMPETITOR_GAP = 0.08

ALIAS_SEED_NOTES = "Reconciliation-assisted alias seed"
ALIAS_SOURCE = InvigilationStaffNameAlias.SOURCE_IMPORTED

CANONICAL_UNIT_BY_EMAIL = {
    "demo.eece@example.com": "Electrical, Electronics & Computer Engineering",
    "demo.mce@example.com": "Mechanical & Chemical Engineering",
}

MANUAL_REVIEW_NAME_MARKERS = ("demo_gamma", "staff gamma")


@dataclass
class ReconciliationProfileRef:
    profile_id: int
    profile: StaffProfile
    teams_name: str
    email: str
    reconciliation_status: str


@dataclass
class ProposedAliasSeedRow:
    raw_name: str
    normalized_name: str
    source: str
    assignment_count: int
    profile_id: int | None = None
    profile_name: str = ""
    user_email: str = ""
    unit: str = ""
    branch: str = ""
    match_reason: str = ""
    confidence: str = ""
    proposed_action: str = ""
    skip_detail: str = ""
    score: float = 0.0


@dataclass
class AliasSeedReport:
    cycle_id: int
    cycle_title: str = ""
    reconciliation_pool_size: int = 0
    unresolved_count: int = 0
    proposals: list[ProposedAliasSeedRow] = field(default_factory=list)
    unit_scope_issues: list[str] = field(default_factory=list)
    applied_count: int = 0
    skipped_apply_count: int = 0
    approved_apply_count: int = 0


def load_approved_raw_names(path: Path) -> set[str]:
    """Load exact raw PDF names approved for batch alias seed apply."""
    names: set[str] = set()
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        names.add(stripped)
    return names


def apply_approved_raw_name_filter(
    proposals: list[ProposedAliasSeedRow],
    approved_raw_names: set[str],
) -> int:
    """Mark high-confidence seed rows outside the approval manifest as skipped."""
    blocked = 0
    for row in proposals:
        if row.proposed_action != ACTION_SEED:
            continue
        if row.raw_name in approved_raw_names:
            continue
        row.proposed_action = ACTION_SKIP_NOT_APPROVED
        row.skip_detail = "Not in approved raw-names file"
        blocked += 1
    return blocked


def build_reconciliation_profile_pool(
    input_path: Path,
) -> tuple[dict[int, ReconciliationProfileRef], set[str]]:
    """Return email-matched reconciliation profiles and manual-review emails."""
    text = input_path.read_text(encoding="utf-8", errors="replace")
    entries = parse_teams_staff_export(text)
    report = build_reconciliation_report(entries)
    pool: dict[int, ReconciliationProfileRef] = {}
    manual_review_emails: set[str] = set()

    for outcome in report.outcomes:
        if outcome.status == "NEEDS_MANUAL_REVIEW":
            if outcome.email:
                manual_review_emails.add(outcome.email.casefold())
            continue
        if outcome.status != "MATCHED_BY_EMAIL" or not outcome.profile_id:
            continue
        if outcome.profile_id in pool:
            continue
        profile = StaffProfile.objects.select_related("user", "role").filter(pk=outcome.profile_id).first()
        if not profile:
            continue
        pool[outcome.profile_id] = ReconciliationProfileRef(
            profile_id=profile.pk,
            profile=profile,
            teams_name=outcome.full_name,
            email=outcome.email,
            reconciliation_status=outcome.status,
        )

    return pool, manual_review_emails


def check_unit_scope_issues(pool: dict[int, ReconciliationProfileRef]) -> list[str]:
    issues: list[str] = []
    email_to_ref = {ref.email.casefold(): ref for ref in pool.values() if ref.email}
    for email, expected_unit in CANONICAL_UNIT_BY_EMAIL.items():
        ref = email_to_ref.get(email.casefold())
        if not ref:
            continue
        actual = (ref.profile.unit or "").strip()
        if actual != expected_unit:
            issues.append(
                f"{ref.profile.name} <{email}>: unit is {actual!r}, expected {expected_unit!r}"
            )
    return issues


_RECONCILIATION_TOKEN_PAIRS = (
    ("sidari", "sidairi"),
    ("omairi", "umairi"),
    ("anita", "anitha"),
    ("nassir", "nasser"),
    ("nasib", "naseeb"),
    ("sivaraja", "siva"),
)


_COMPOUND_NAME_SPLITS = (
    ("paulraj", ("paul", "raj")),
    ("abdulrahim", ("abdul", "rahim")),
    ("abdulrahman", ("abdul", "rahman")),
)


def _known_pair_overlap(left: set[str], right: set[str]) -> set[str]:
    hits: set[str] = set()
    for left_token, right_token in _RECONCILIATION_TOKEN_PAIRS:
        if left_token in left and right_token in right:
            hits.update({left_token, right_token})
        if right_token in left and left_token in right:
            hits.update({left_token, right_token})
    return hits


_GLUED_TITLE_RE = re.compile(r"^(dr|mr|ms|mrs|prof)\.?", re.IGNORECASE)


def _engineering_units() -> set[str]:
    return set(UNITS_BY_DEPARTMENT.get(CANONICAL_ENGINEERING_DEPT, []))


def _invigilation_reconciliation_scope_ok(cycle: InvigilationCycle, profile: StaffProfile) -> bool:
    """Reconciliation seeding allows same-branch Engineering staff across units."""
    if profile_matches_cycle_scope(profile, cycle):
        return True
    cycle_branch = (cycle.branch or "").strip()
    profile_branch = (profile.branch or "").strip()
    if not cycle_branch or cycle_branch != profile_branch:
        return False
    profile_unit = (profile.unit or "").strip()
    if profile_unit in _engineering_units():
        return True
    return (profile.department or "").strip() == CANONICAL_ENGINEERING_DEPT


def _name_tokens(name: str) -> set[str]:
    tokens = _expanded_name_tokens(name)
    expanded = set(tokens)
    for token in list(tokens):
        expanded |= _token_spelling_variants(token)
        lowered = token.casefold()
        for compound, parts in _COMPOUND_NAME_SPLITS:
            if lowered == compound:
                expanded.update(parts)
            elif lowered.startswith(compound) and len(lowered) > len(compound):
                expanded.add(lowered[len(compound) :])
    fused = "".join(sorted(tokens))
    if len(fused) >= 6:
        expanded.add(fused)
    return expanded


def _partial_token_overlap(left: set[str], right: set[str]) -> set[str]:
    hits: set[str] = set()
    for a in left:
        for b in right:
            if a == b:
                continue
            shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
            if len(shorter) < 5:
                continue
            prefix_match = longer.startswith(shorter)
            suffix_match = longer.endswith(shorter)
            if not (prefix_match or suffix_match):
                continue
            ratio = len(shorter) / len(longer)
            if suffix_match and ratio < 0.6:
                continue
            if suffix_match:
                prefix = longer[: -len(shorter)]
                if len(prefix) < 3:
                    continue
            if prefix_match and ratio < 0.52:
                continue
            hits.add(a)
            hits.add(b)
    return hits


def _distinctive_overlap(raw_name: str, target_name: str) -> tuple[set[str], set[str]]:
    raw_tokens = _name_tokens(raw_name)
    target_tokens = _name_tokens(target_name)
    overlap = raw_tokens & target_tokens
    partial = _partial_token_overlap(raw_tokens, target_tokens)
    paired = _known_pair_overlap(raw_tokens, target_tokens)
    combined = overlap | partial | paired
    distinctive = {token for token in combined if token not in WEAK_NAME_TOKENS and len(token) > 2}
    return combined, distinctive


from apps.exams_invigilation.parser.staff_name_fragment_guard import (
    assess_invigilator_raw_name,
    is_single_token_raw_name,
)


def _normalize_match_key(name: str) -> str:
    norm = normalize_invigilator_name(name)
    parts: list[str] = []
    for token in norm.split():
        remainder = token
        match = _GLUED_TITLE_RE.match(token)
        if match and len(token) > match.end():
            remainder = token[match.end() :]
        if remainder:
            parts.append(remainder)
    return " ".join(parts)


def _score_raw_to_target(raw_name: str, target_name: str) -> tuple[float, str]:
    if not (raw_name or "").strip() or not (target_name or "").strip():
        return 0.0, ""

    raw_norm = _normalize_match_key(raw_name)
    target_norm = _normalize_match_key(target_name)
    if raw_norm and target_norm and raw_norm == target_norm:
        return 1.0, "exact normalized match"

    if raw_norm and target_norm and (raw_norm in target_norm or target_norm in raw_norm):
        return 0.94, "shortened-name match"

    combined, distinctive = _distinctive_overlap(raw_name, target_name)
    if distinctive:
        if len(distinctive) >= 2:
            return min(0.95, 0.78 + 0.08 * len(distinctive)), "known spelling variant"
        return 0.87, "known spelling variant"

    if combined and len(combined) >= 2:
        return 0.74, "title-stripped match"

    if _initials_match(raw_name, target_name):
        return 0.86, "initials match"

    return 0.0, ""


def _initials_match(raw_name: str, target_name: str) -> bool:
    raw_tokens = normalize_invigilator_name(raw_name).split()
    target_tokens = normalize_invigilator_name(target_name).split()
    raw_initials = {t.rstrip(".") for t in raw_tokens if len(t.rstrip(".")) == 1}
    if not raw_initials:
        return False
    target_initials = {t[0] for t in target_tokens if t}
    if not raw_initials <= target_initials:
        return False
    _, distinctive = _distinctive_overlap(raw_name, target_name)
    return bool(distinctive)


def _best_reconciliation_match(
    raw_name: str,
    pool: dict[int, ReconciliationProfileRef],
) -> tuple[ReconciliationProfileRef | None, float, str, list[tuple[int, float, str]]]:
    scored: list[tuple[ReconciliationProfileRef, float, str]] = []
    for ref in pool.values():
        profile_score, profile_reason = _score_raw_to_target(raw_name, ref.profile.name)
        teams_score, teams_reason = _score_raw_to_target(raw_name, ref.teams_name)
        score = profile_score
        reason = profile_reason
        if teams_score > score:
            score = teams_score
            reason = teams_reason
        if ref.email:
            teams_distinctive = _distinctive_overlap(raw_name, ref.teams_name)[1]
            profile_distinctive = _distinctive_overlap(raw_name, ref.profile.name)[1]
            strong_profile_match = profile_score >= HIGH_SCORE_THRESHOLD and (
                len(profile_distinctive) >= 2
                or profile_reason in {"exact normalized match", "shortened-name match", "initials match"}
            )
            if teams_distinctive and strong_profile_match and teams_score >= MEDIUM_SCORE_THRESHOLD:
                score = max(score, min(profile_score, teams_score, 0.95))
                reason = "email-backed reconciliation match"
        if score > 0:
            scored.append((ref, score, reason))

    scored.sort(
        key=lambda item: (
            -item[1],
            -len(_distinctive_overlap(raw_name, item[0].profile.name)[1]),
            -max(
                (len(token) for token in _distinctive_overlap(raw_name, item[0].profile.name)[1]),
                default=0,
            ),
            item[0].profile.name.casefold(),
        )
    )
    competitors = [(ref.profile_id, s, r) for ref, s, r in scored[:5]]
    if not scored:
        return None, 0.0, "", competitors
    best_ref, best_score, best_reason = scored[0]
    return best_ref, best_score, best_reason, competitors


def _confidence_label(score: float) -> str:
    if score >= HIGH_SCORE_THRESHOLD:
        return CONFIDENCE_HIGH
    if score >= MEDIUM_SCORE_THRESHOLD:
        return CONFIDENCE_MEDIUM
    return CONFIDENCE_LOW


def _assignment_counts(cycle: InvigilationCycle) -> dict[str, int]:
    counts: dict[str, int] = {}
    for raw, count in (
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .values("staff_name_raw")
        .annotate(count=Count("id"))
        .values_list("staff_name_raw", "count")
    ):
        key = normalize_invigilator_name(raw) or raw.casefold()
        counts[key] = counts.get(key, 0) + count
    return counts


def _source_label(record: InvigilationStaffNameMatch) -> str:
    if record.source == InvigilationStaffNameMatch.SOURCE_BOTH:
        return "BOTH"
    return record.source


def _is_forced_manual_review(raw_name: str, email: str, manual_review_emails: set[str]) -> bool:
    normalized = normalize_invigilator_name(raw_name)
    if any(marker in normalized for marker in MANUAL_REVIEW_NAME_MARKERS):
        return True
    if email and email.casefold() in manual_review_emails:
        return True
    return False


def _active_alias_for_record(
    cycle: InvigilationCycle,
    record: InvigilationStaffNameMatch,
) -> InvigilationStaffNameAlias | None:
    return InvigilationStaffNameAlias.objects.filter(
        normalized_name=record.normalized_name,
        unit=cycle.unit,
        branch=cycle.branch,
        status=InvigilationStaffNameAlias.STATUS_ACTIVE,
    ).select_related("staff_profile").first()


def propose_alias_seed_rows(
    *,
    cycle: InvigilationCycle,
    pool: dict[int, ReconciliationProfileRef],
    manual_review_emails: set[str],
) -> list[ProposedAliasSeedRow]:
    assignment_counts = _assignment_counts(cycle)
    proposals: list[ProposedAliasSeedRow] = []

    records = InvigilationStaffNameMatch.objects.filter(cycle=cycle).order_by("raw_name")
    for record in records:
        row = ProposedAliasSeedRow(
            raw_name=record.raw_name,
            normalized_name=record.normalized_name,
            source=_source_label(record),
            assignment_count=assignment_counts.get(record.normalized_name, 0),
        )

        if record.status == InvigilationStaffNameMatch.STATUS_CONFIRMED:
            row.proposed_action = ACTION_SKIP_CONFIRMED
            row.skip_detail = "Cycle match already confirmed"
            if record.staff_profile_id:
                row.profile_id = record.staff_profile_id
                row.profile_name = record.staff_profile.name if record.staff_profile else ""
            proposals.append(row)
            continue

        if record.status == InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED:
            row.proposed_action = ACTION_SKIP_CONFIRMED
            row.skip_detail = "Left unresolved by Head — not changed"
            proposals.append(row)
            continue

        if _is_forced_manual_review(record.raw_name, "", manual_review_emails):
            row.proposed_action = ACTION_MANUAL
            row.skip_detail = "Reconciliation manual-review name/email conflict"
            row.confidence = CONFIDENCE_LOW
            proposals.append(row)
            continue

        existing_alias = _active_alias_for_record(cycle, record)
        if existing_alias and record.staff_profile_id and existing_alias.staff_profile_id != record.staff_profile_id:
            row.proposed_action = ACTION_SKIP_CONFLICT
            row.skip_detail = "Active alias conflicts with cycle assignment state"
            proposals.append(row)
            continue

        if is_single_token_raw_name(record.raw_name):
            row.proposed_action = ACTION_MANUAL
            row.skip_detail = "Single-token or very short name — manual review required"
            proposals.append(row)
            continue

        best_ref, score, reason, competitors = _best_reconciliation_match(record.raw_name, pool)
        row.score = score
        row.match_reason = reason
        row.confidence = _confidence_label(score)

        if best_ref:
            row.profile_id = best_ref.profile_id
            row.profile_name = best_ref.profile.name
            row.user_email = best_ref.profile.email or (best_ref.profile.user.email if best_ref.profile.user_id else "")
            row.unit = best_ref.profile.unit or ""
            row.branch = best_ref.profile.branch or ""

        if not best_ref or score < MEDIUM_SCORE_THRESHOLD:
            row.proposed_action = ACTION_MANUAL
            row.skip_detail = "No reconciliation-backed match above threshold"
            proposals.append(row)
            continue

        if len(competitors) > 1 and score < 0.99 and reason != "exact normalized match":
            second_id, second_score, _ = competitors[1]
            second_ref = pool.get(second_id)
            _, best_distinctive = _distinctive_overlap(record.raw_name, best_ref.profile.name)
            second_distinctive = (
                _distinctive_overlap(record.raw_name, second_ref.profile.name)[1] if second_ref else set()
            )
            shared_distinctive = best_distinctive & second_distinctive
            best_anchor = max((len(token) for token in best_distinctive), default=0)
            second_anchor = max((len(token) for token in second_distinctive), default=0)
            if (
                second_ref
                and second_distinctive
                and second_score >= HIGH_SCORE_THRESHOLD - 0.05
                and (score - second_score) < COMPETITOR_GAP
                and len(second_distinctive) >= 2
                and shared_distinctive
                and second_anchor >= best_anchor
            ):
                row.proposed_action = ACTION_MANUAL
                row.skip_detail = "Multiple competing reconciliation profiles"
                row.confidence = CONFIDENCE_MEDIUM
                proposals.append(row)
                continue

        if not surname_anchor_ok(record.raw_name, best_ref.profile.name):
            row.proposed_action = ACTION_MANUAL
            row.skip_detail = "Surname anchor does not match profile"
            proposals.append(row)
            continue

        if is_unsafe_token_only_match(record.raw_name, best_ref.profile.name):
            row.proposed_action = ACTION_MANUAL
            row.skip_detail = "Token-only overlap on common Arabic name parts"
            proposals.append(row)
            continue

        if not profile_matches_cycle_scope(best_ref.profile, cycle) and not _invigilation_reconciliation_scope_ok(
            cycle, best_ref.profile
        ):
            row.proposed_action = ACTION_MANUAL
            row.skip_detail = "Profile outside cycle unit/branch scope"
            proposals.append(row)
            continue

        if existing_alias and existing_alias.staff_profile_id == best_ref.profile_id:
            row.proposed_action = ACTION_SKIP_CONFIRMED
            row.skip_detail = "Reusable alias already active for this profile"
            proposals.append(row)
            continue

        if existing_alias and existing_alias.staff_profile_id != best_ref.profile_id:
            row.proposed_action = ACTION_SKIP_CONFLICT
            row.skip_detail = f"Active alias points to profile {existing_alias.staff_profile_id}"
            proposals.append(row)
            continue

        if score >= HIGH_SCORE_THRESHOLD:
            _, distinctive = _distinctive_overlap(record.raw_name, best_ref.profile.name)
            strong_match = reason in {
                "exact normalized match",
                "shortened-name match",
                "initials match",
                "email-backed reconciliation match",
            } or len(distinctive) >= 2 or any(len(token) >= 7 for token in distinctive)
            if strong_match:
                row.proposed_action = ACTION_SEED
            else:
                row.proposed_action = ACTION_MANUAL
                row.skip_detail = "Insufficient distinctive token overlap"
        else:
            row.proposed_action = ACTION_MANUAL
            row.skip_detail = "Medium confidence — review before seeding"

        proposals.append(row)

    return proposals


def build_alias_seed_report(
    *,
    cycle: InvigilationCycle,
    input_path: Path,
) -> AliasSeedReport:
    pool, manual_review_emails = build_reconciliation_profile_pool(input_path)
    proposals = propose_alias_seed_rows(
        cycle=cycle,
        pool=pool,
        manual_review_emails=manual_review_emails,
    )
    return AliasSeedReport(
        cycle_id=cycle.pk,
        cycle_title=cycle.display_title if hasattr(cycle, "display_title") else cycle.title,
        reconciliation_pool_size=len(pool),
        unresolved_count=sum(
            1
            for row in proposals
            if row.proposed_action not in {ACTION_SKIP_CONFIRMED, ACTION_SKIP_CONFLICT}
        ),
        proposals=proposals,
        unit_scope_issues=check_unit_scope_issues(pool),
    )


def _table_row(cells: list[str], widths: list[int]) -> str:
    return " | ".join((cell or "")[: width - 1].ljust(width) for cell, width in zip(cells, widths, strict=False))


def format_alias_seed_table(report: AliasSeedReport) -> str:
    headers = [
        "Raw PDF name",
        "Source",
        "Assignments",
        "Profile id",
        "Profile name",
        "User email",
        "Unit",
        "Branch",
        "Reason",
        "Confidence",
        "Proposed action",
        "Notes",
    ]
    widths = [30, 10, 11, 10, 28, 30, 22, 8, 28, 10, 22, 24]
    lines = [
        f"Alias seed dry-run — {report.cycle_title} (cycle {report.cycle_id})",
        f"Reconciliation pool: {report.reconciliation_pool_size} email-matched profiles",
        "=" * (sum(widths) + 3 * (len(widths) - 1)),
        _table_row(headers, widths),
        _table_row(["-" * (w - 1) for w in widths], widths),
    ]
    for row in report.proposals:
        lines.append(
            _table_row(
                [
                    row.raw_name,
                    row.source,
                    str(row.assignment_count),
                    str(row.profile_id or ""),
                    row.profile_name,
                    row.user_email,
                    row.unit,
                    row.branch,
                    row.match_reason,
                    row.confidence,
                    row.proposed_action,
                    row.skip_detail,
                ],
                widths,
            )
        )

    high = sum(1 for r in report.proposals if r.proposed_action == ACTION_SEED and r.confidence == CONFIDENCE_HIGH)
    manual = sum(1 for r in report.proposals if r.proposed_action == ACTION_MANUAL)
    skipped = sum(1 for r in report.proposals if r.proposed_action == ACTION_SKIP_CONFIRMED)
    conflict = sum(1 for r in report.proposals if r.proposed_action == ACTION_SKIP_CONFLICT)
    not_approved = sum(1 for r in report.proposals if r.proposed_action == ACTION_SKIP_NOT_APPROVED)
    lines.extend(
        [
            "",
            f"SEED_ALIAS_AND_CONFIRM (high): {high}",
            f"MANUAL_REVIEW: {manual}",
            f"SKIP_ALREADY_CONFIRMED: {skipped}",
            f"SKIP_CONFLICT: {conflict}",
        ]
    )
    if report.approved_apply_count:
        lines.append(f"APPROVED_TO_APPLY: {report.approved_apply_count}")
    if not_approved:
        lines.append(f"SKIP_NOT_APPROVED: {not_approved}")
    if report.unit_scope_issues:
        lines.append("")
        lines.append("Unit-scope issues:")
        lines.extend(f"- {issue}" for issue in report.unit_scope_issues)
    return "\n".join(lines)


def _upsert_alias_without_audit(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    raw_name: str,
    staff_profile: StaffProfile,
    confidence: float,
) -> InvigilationStaffNameAlias:
    normalized = normalize_invigilator_name(raw_name) or raw_name.strip().casefold()
    alias = InvigilationStaffNameAlias.objects.filter(
        normalized_name=normalized,
        unit=cycle.unit,
        branch=cycle.branch,
        status=InvigilationStaffNameAlias.STATUS_ACTIVE,
    ).first()
    defaults = {
        "raw_name": raw_name.strip(),
        "staff_profile": staff_profile,
        "department": (staff_profile.department or "").strip(),
        "source": ALIAS_SOURCE,
        "confidence": confidence,
        "source_cycle": cycle,
        "created_by": user,
        "notes": ALIAS_SEED_NOTES,
    }
    if alias:
        for key, value in defaults.items():
            setattr(alias, key, value)
        alias.save()
        return alias
    return InvigilationStaffNameAlias.objects.create(
        normalized_name=normalized,
        unit=cycle.unit,
        branch=cycle.branch,
        status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        **defaults,
    )


def _blocked_emails_from_unit_issues(issues: list[str]) -> set[str]:
    blocked: set[str] = set()
    for issue in issues:
        if "<" in issue and ">" in issue:
            blocked.add(issue.split("<", 1)[1].split(">", 1)[0].casefold())
    return blocked


@transaction.atomic
def apply_alias_seed_rows(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    proposals: list[ProposedAliasSeedRow],
    only_high_confidence: bool = True,
    approved_raw_names: set[str] | None = None,
    unit_scope_issues: list[str] | None = None,
) -> AliasSeedReport:
    if unit_scope_issues:
        blocked_emails = _blocked_emails_from_unit_issues(unit_scope_issues)
    else:
        blocked_emails = set()

    applied: list[dict] = []
    skipped = 0

    for row in proposals:
        if row.proposed_action != ACTION_SEED:
            continue
        if approved_raw_names is not None and row.raw_name not in approved_raw_names:
            skipped += 1
            continue
        if only_high_confidence and row.confidence != CONFIDENCE_HIGH:
            skipped += 1
            continue
        if not row.profile_id:
            skipped += 1
            continue
        if row.user_email.casefold() in blocked_emails:
            skipped += 1
            continue

        profile = StaffProfile.objects.filter(pk=row.profile_id).first()
        if not profile:
            skipped += 1
            continue

        record = InvigilationStaffNameMatch.objects.filter(
            cycle=cycle,
            normalized_name=row.normalized_name,
        ).first()
        if not record:
            skipped += 1
            continue
        if record.status in {
            InvigilationStaffNameMatch.STATUS_CONFIRMED,
            InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
        }:
            skipped += 1
            continue

        record.staff_profile = profile
        record.status = InvigilationStaffNameMatch.STATUS_CONFIRMED
        record.confirmed_by = user
        record.confirmed_at = timezone.now()
        record.remarks = ALIAS_SEED_NOTES
        record.save()

        _apply_profile_to_cycle_names(
            cycle,
            normalized_name=row.normalized_name,
            profile=profile,
            match_status=InvigilationAssignment.MATCH_CONFIRMED,
        )
        _upsert_alias_without_audit(
            user=user,
            cycle=cycle,
            raw_name=row.raw_name,
            staff_profile=profile,
            confidence=row.score,
        )
        applied.append(
            {
                "raw_name": row.raw_name,
                "profile_id": profile.pk,
                "profile_name": profile.name,
            }
        )

    if applied:
        log_invigilation(
            user,
            "INVIGILATION_STAFF_ALIAS_RECONCILIATION_SEEDED",
            "InvigilationCycle",
            cycle.pk,
            after={
                "applied_count": len(applied),
                "skipped_count": skipped,
                "only_high_confidence": only_high_confidence,
                "approved_raw_names_count": len(approved_raw_names or []),
                "raw_names": [item["raw_name"] for item in applied[:50]],
                "raw_names_truncated": len(applied) > 50,
            },
        )

    return AliasSeedReport(
        cycle_id=cycle.pk,
        cycle_title=cycle.title,
        proposals=proposals,
        applied_count=len(applied),
        skipped_apply_count=skipped,
        approved_apply_count=len(applied),
        unit_scope_issues=unit_scope_issues or [],
    )


def run_alias_seed_command(
    *,
    cycle: InvigilationCycle,
    input_path: Path,
    apply: bool = False,
    only_high_confidence: bool = False,
    approved_raw_names_path: Path | None = None,
    actor: AbstractBaseUser | None = None,
) -> AliasSeedReport:
    report = build_alias_seed_report(cycle=cycle, input_path=input_path)
    approved_names: set[str] | None = None
    if approved_raw_names_path:
        approved_names = load_approved_raw_names(approved_raw_names_path)
        apply_approved_raw_name_filter(report.proposals, approved_names)
        report.approved_apply_count = sum(
            1 for row in report.proposals if row.proposed_action == ACTION_SEED
        )
    if not apply:
        return report

    if not approved_names:
        raise ValueError("Apply mode requires an approved raw-names file.")

    audit_actor = actor or User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
    if not audit_actor:
        raise ValueError("No superuser available for reconciliation alias seed apply.")

    if report.unit_scope_issues:
        blocked_emails = _blocked_emails_from_unit_issues(report.unit_scope_issues)
        for row in report.proposals:
            if (
                row.proposed_action == ACTION_SEED
                and row.user_email.casefold() in blocked_emails
            ):
                row.proposed_action = ACTION_MANUAL
                row.skip_detail = "Blocked until unit label is canonical"
                report.approved_apply_count = sum(
                    1 for proposal in report.proposals if proposal.proposed_action == ACTION_SEED
                )

    return apply_alias_seed_rows(
        user=audit_actor,
        cycle=cycle,
        proposals=report.proposals,
        only_high_confidence=only_high_confidence,
        approved_raw_names=approved_names,
        unit_scope_issues=report.unit_scope_issues,
    )
