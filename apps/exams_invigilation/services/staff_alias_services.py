"""Reusable staff name aliases for invigilation duty matching."""

from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
    StaffDutyChartRow,
)
from apps.exams_invigilation.parser.staff_name_fragment_guard import (
    ACTION_QUARANTINE,
    assess_invigilator_raw_name,
)
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key, normalize_invigilator_name
from apps.exams_invigilation.scope import profile_matches_cycle_scope

SAVED_CORRECTION_RESOLVED_REMARK = "Resolved by saved staff-name correction."
SAVED_CORRECTION_RESOLVED_LABEL = "Resolved by saved staff-name correction"
from apps.final_year_projects.org import units_equivalent


@dataclass
class AliasLookupResult:
    profile_id: int | None = None
    alias_id: int | None = None
    status: str = "NONE"  # MATCHED, AMBIGUOUS, CONFLICTED, DISABLED, NONE
    reason: str = ""


@dataclass
class ApplyAliasesResult:
    names_scanned: int = 0
    aliases_applied: int = 0
    assignment_updates: int = 0
    chart_updates: int = 0
    match_updates: int = 0
    names_updated: list[str] = field(default_factory=list)
    ambiguous_names: list[str] = field(default_factory=list)
    skipped_names: list[str] = field(default_factory=list)
    conflicted_skipped: int = 0
    unresolved_remaining: int = 0
    auto_applied: bool = False


def _scope_from_cycle(cycle: InvigilationCycle) -> tuple[str, str, str]:
    return (cycle.unit or "", "", cycle.branch or "")


def _active_aliases_for_normalized_name(
    *,
    normalized_name: str,
    unit: str,
    branch: str,
) -> list[InvigilationStaffNameAlias]:
    return list(
        InvigilationStaffNameAlias.objects.filter(
            normalized_name=normalized_name,
            unit=unit,
            branch=branch,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        ).select_related("staff_profile")
    )


def lookup_alias_for_name(
    *,
    cycle: InvigilationCycle,
    raw_name: str,
) -> AliasLookupResult:
    normalized = normalize_invigilator_name(raw_name) or (raw_name or "").strip().casefold()
    if not normalized:
        return AliasLookupResult(status="NONE", reason="empty name")

    unit, _, branch = _scope_from_cycle(cycle)
    aliases = _active_aliases_for_normalized_name(normalized_name=normalized, unit=unit, branch=branch)
    if not aliases:
        return AliasLookupResult(status="NONE", reason="no active alias")

    profile_ids = {alias.staff_profile_id for alias in aliases}
    if len(profile_ids) > 1:
        return AliasLookupResult(status="CONFLICTED", reason="multiple active aliases disagree on profile")

    alias = aliases[0]
    return AliasLookupResult(
        profile_id=alias.staff_profile_id,
        alias_id=alias.pk,
        status="MATCHED",
        reason="active alias",
    )


def _cycle_decision_blocks_alias(record: InvigilationStaffNameMatch | None) -> bool:
    if not record:
        return False
    return record.status in {
        InvigilationStaffNameMatch.STATUS_CONFIRMED,
        InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
    }


def is_fragment_quarantined_name(
    raw_name: str,
    *,
    record: InvigilationStaffNameMatch | None = None,
) -> bool:
    if record and record.status == InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED:
        if "FRAGMENT_QUARANTINED" in (record.remarks or ""):
            return True
    return assess_invigilator_raw_name(raw_name).action == ACTION_QUARANTINE


def is_saved_correction_resolved(record: InvigilationStaffNameMatch | None) -> bool:
    if not record or not record.staff_profile_id:
        return False
    return record.auto_match_status in {
        InvigilationAssignment.MATCH_ALIAS_MATCHED,
        InvigilationAssignment.MATCH_MATCHED,
        InvigilationAssignment.MATCH_CONFIRMED,
    } or record.status == InvigilationStaffNameMatch.STATUS_CONFIRMED


def _apply_saved_mapping_to_match_record(
    *,
    record: InvigilationStaffNameMatch | None,
    profile_id: int,
) -> bool:
    if not record:
        return False
    if record.status in {
        InvigilationStaffNameMatch.STATUS_CONFIRMED,
        InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
    }:
        return False
    if is_fragment_quarantined_name(record.raw_name, record=record):
        return False
    record.staff_profile_id = profile_id
    record.auto_match_status = InvigilationAssignment.MATCH_ALIAS_MATCHED
    if record.status == InvigilationStaffNameMatch.STATUS_AMBIGUOUS:
        record.status = InvigilationStaffNameMatch.STATUS_PENDING
    if not record.remarks or record.remarks.strip() == "":
        record.remarks = SAVED_CORRECTION_RESOLVED_REMARK
    record.save(update_fields=["staff_profile", "auto_match_status", "status", "remarks"])
    return True


def _apply_saved_mapping_to_identity(
    *,
    cycle: InvigilationCycle,
    identity_key: str,
    profile_id: int,
    match_records: list[InvigilationStaffNameMatch],
) -> int:
    from apps.exams_invigilation.services.staff_name_variants import collect_raw_variants_for_identity

    updated = 0
    seen_ids: set[int] = set()
    for record in match_records:
        if record.pk in seen_ids:
            continue
        seen_ids.add(record.pk)
        if _apply_saved_mapping_to_match_record(record=record, profile_id=profile_id):
            updated += 1
    for raw_variant in collect_raw_variants_for_identity(cycle, identity_key):
        variant_key = invigilator_identity_key(raw_variant)
        if variant_key == identity_key:
            continue
        for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle, raw_name=raw_variant):
            if record.pk in seen_ids:
                continue
            seen_ids.add(record.pk)
            if _apply_saved_mapping_to_match_record(record=record, profile_id=profile_id):
                updated += 1
    return updated


def _match_records_for_identity(
    cycle: InvigilationCycle,
    identity_key: str,
    *,
    cache: dict[str, list[InvigilationStaffNameMatch]] | None = None,
) -> list[InvigilationStaffNameMatch]:
    if cache is None:
        cache = {}
        for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle):
            key = invigilator_identity_key(record.raw_name)
            cache.setdefault(key, []).append(record)
    return list(cache.get(identity_key, []))


@transaction.atomic
def create_or_update_alias(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    raw_name: str,
    staff_profile: StaffProfile,
    source: str,
    confidence: float | None = None,
    mobile_number: str = "",
    notes: str = "",
) -> InvigilationStaffNameAlias:
    normalized = normalize_invigilator_name(raw_name) or raw_name.strip().casefold()
    unit, _, branch = _scope_from_cycle(cycle)
    department = (staff_profile.department or "").strip()

    existing = InvigilationStaffNameAlias.objects.filter(
        normalized_name=normalized,
        unit=unit,
        branch=branch,
        status=InvigilationStaffNameAlias.STATUS_ACTIVE,
    ).first()

    defaults = {
        "raw_name": raw_name.strip(),
        "normalized_name": normalized,
        "staff_profile": staff_profile,
        "unit": unit,
        "branch": branch,
        "department": department,
        "mobile_number": mobile_number or "",
        "source": source,
        "confidence": confidence,
        "status": InvigilationStaffNameAlias.STATUS_ACTIVE,
        "source_cycle": cycle,
        "created_by": user,
        "notes": notes.strip(),
    }

    if existing and existing.staff_profile_id != staff_profile.pk:
        existing.status = InvigilationStaffNameAlias.STATUS_CONFLICTED
        existing.notes = (existing.notes + "\nSuperseded by new confirmation.").strip()
        existing.save(update_fields=["status", "notes", "updated_at"])
        alias = InvigilationStaffNameAlias.objects.create(**defaults)
        log_invigilation(
            user,
            "INVIGILATION_STAFF_ALIAS_CREATED",
            "InvigilationStaffNameAlias",
            alias.pk,
            after={
                "raw_name": alias.raw_name,
                "normalized_name": normalized,
                "staff_profile_id": staff_profile.pk,
                "source": source,
                "replaced_conflicted_alias_id": existing.pk,
            },
        )
        return alias

    if existing:
        before = {"staff_profile_id": existing.staff_profile_id, "source": existing.source}
        for key, value in defaults.items():
            if key != "created_by":
                setattr(existing, key, value)
        existing.save()
        log_invigilation(
            user,
            "INVIGILATION_STAFF_ALIAS_UPDATED",
            "InvigilationStaffNameAlias",
            existing.pk,
            before=before,
            after={
                "staff_profile_id": staff_profile.pk,
                "source": source,
                "normalized_name": normalized,
            },
        )
        return existing

    alias = InvigilationStaffNameAlias.objects.create(**defaults)
    log_invigilation(
        user,
        "INVIGILATION_STAFF_ALIAS_CREATED",
        "InvigilationStaffNameAlias",
        alias.pk,
        after={
            "raw_name": alias.raw_name,
            "normalized_name": normalized,
            "staff_profile_id": staff_profile.pk,
            "source": source,
        },
    )
    return alias


def alias_matches_profile_scope(profile: StaffProfile, alias: InvigilationStaffNameAlias) -> bool:
    if not units_equivalent(profile.unit, alias.unit):
        return False
    profile_branch = (profile.branch or "").strip()
    alias_branch = (alias.branch or "").strip()
    if not profile_branch or not alias_branch:
        return False
    return profile_branch == alias_branch


def visible_aliases_for_user(user: AbstractBaseUser, *, limit: int = 500):
    qs = InvigilationStaffNameAlias.objects.select_related(
        "staff_profile",
        "created_by",
        "source_cycle",
    ).order_by("-updated_at", "normalized_name")
    if user.is_superuser:
        return qs[:limit]
    profile = getattr(user, "staff_profile", None)
    if not profile:
        return InvigilationStaffNameAlias.objects.none()
    branch = (profile.branch or "").strip()
    if not branch:
        return InvigilationStaffNameAlias.objects.none()
    candidates = qs.filter(branch=branch)[: limit * 2]
    return [alias for alias in candidates if alias_matches_profile_scope(profile, alias)][:limit]


def user_may_manage_alias(user: AbstractBaseUser, alias: InvigilationStaffNameAlias) -> bool:
    from apps.exams_invigilation import permissions as perm

    if not perm.user_may_manage_invigilation_cycles(user):
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, "staff_profile", None)
    return bool(profile and alias_matches_profile_scope(profile, alias))


def can_enable_alias(alias: InvigilationStaffNameAlias) -> tuple[bool, str]:
    if alias.status == InvigilationStaffNameAlias.STATUS_ACTIVE:
        return False, "This alias is already active."
    if alias.status not in {
        InvigilationStaffNameAlias.STATUS_DISABLED,
        InvigilationStaffNameAlias.STATUS_CONFLICTED,
    }:
        return False, "Only disabled or conflicted aliases can be re-enabled."
    conflict = InvigilationStaffNameAlias.objects.filter(
        normalized_name=alias.normalized_name,
        unit=alias.unit,
        branch=alias.branch,
        status=InvigilationStaffNameAlias.STATUS_ACTIVE,
    ).exists()
    if conflict:
        return False, "Another active alias already exists for this name in the same unit and branch."
    return True, ""


@transaction.atomic
def enable_alias(*, user: AbstractBaseUser, alias: InvigilationStaffNameAlias) -> tuple[bool, str]:
    ok, message = can_enable_alias(alias)
    if not ok:
        return False, message
    before_status = alias.status
    alias.status = InvigilationStaffNameAlias.STATUS_ACTIVE
    alias.save(update_fields=["status", "updated_at"])
    log_invigilation(
        user,
        "INVIGILATION_STAFF_ALIAS_REENABLED",
        "InvigilationStaffNameAlias",
        alias.pk,
        before={"status": before_status},
        after={"normalized_name": alias.normalized_name, "status": alias.status},
    )
    return True, ""


@transaction.atomic
def update_alias_notes(*, user: AbstractBaseUser, alias: InvigilationStaffNameAlias, notes: str) -> None:
    before_notes = alias.notes
    alias.notes = notes.strip()
    alias.save(update_fields=["notes", "updated_at"])
    log_invigilation(
        user,
        "INVIGILATION_STAFF_ALIAS_NOTES_UPDATED",
        "InvigilationStaffNameAlias",
        alias.pk,
        before={"notes": before_notes[:200]},
        after={"notes": alias.notes[:200]},
    )


@transaction.atomic
def resolve_conflicted_alias(
    *,
    user: AbstractBaseUser,
    alias: InvigilationStaffNameAlias,
    notes: str = "",
) -> None:
    """Mark a conflicted alias as reviewed by disabling it."""
    review_note = (notes or "Marked reviewed.").strip()
    combined = review_note
    if alias.notes:
        combined = f"{alias.notes}\n{review_note}".strip()
    disable_alias(user=user, alias=alias, notes=combined)


def disable_alias(*, user: AbstractBaseUser, alias: InvigilationStaffNameAlias, notes: str = "") -> None:
    alias.status = InvigilationStaffNameAlias.STATUS_DISABLED
    if notes:
        alias.notes = notes.strip()
    alias.save(update_fields=["status", "notes", "updated_at"])
    log_invigilation(
        user,
        "INVIGILATION_STAFF_ALIAS_DISABLED",
        "InvigilationStaffNameAlias",
        alias.pk,
        after={"normalized_name": alias.normalized_name, "status": alias.status},
    )


def serialize_apply_aliases_result(result: ApplyAliasesResult) -> dict:
    return {
        "names_scanned": result.names_scanned,
        "aliases_applied": result.aliases_applied,
        "assignment_updates": result.assignment_updates,
        "chart_updates": result.chart_updates,
        "match_updates": result.match_updates,
        "conflicted_skipped": result.conflicted_skipped,
        "skipped_decision_count": len(result.skipped_names),
        "unresolved_remaining": result.unresolved_remaining,
        "names_updated": result.names_updated[:20],
        "names_updated_truncated": len(result.names_updated) > 20,
        "auto_applied": result.auto_applied,
    }


def _touch_alias_used(alias_ids: set[int]) -> None:
    if not alias_ids:
        return
    InvigilationStaffNameAlias.objects.filter(pk__in=alias_ids).update(last_used_at=timezone.now())


@transaction.atomic
def apply_saved_aliases_to_cycle(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    auto_apply: bool = False,
) -> ApplyAliasesResult:
    """Apply active saved staff-name mappings to unmatched names in an extracted cycle."""
    from apps.exams_invigilation.services.staff_matching_review_services import _latest_run

    result = ApplyAliasesResult(auto_applied=auto_apply)
    match_by_identity: dict[str, list[InvigilationStaffNameMatch]] = {}
    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle):
        key = invigilator_identity_key(record.raw_name)
        match_by_identity.setdefault(key, []).append(record)
    used_alias_ids: set[int] = set()
    scanned_normalized: set[str] = set()
    applied_identities: set[str] = set()

    assignment_qs = InvigilationAssignment.objects.filter(cycle=cycle).exclude(staff_name_raw="")
    for assignment in assignment_qs.select_related("staff_profile"):
        raw = assignment.staff_name_raw.strip()
        identity_key = invigilator_identity_key(raw)
        scanned_normalized.add(identity_key)

        if assignment.staff_profile_id and assignment.match_status in {
            InvigilationAssignment.MATCH_CONFIRMED,
            InvigilationAssignment.MATCH_ALIAS_MATCHED,
            InvigilationAssignment.MATCH_MATCHED,
        }:
            continue
        if assignment.match_status == InvigilationAssignment.MATCH_CONFIRMED:
            continue

        records = _match_records_for_identity(cycle, identity_key, cache=match_by_identity)
        record = records[0] if records else None
        if is_fragment_quarantined_name(raw, record=record):
            if raw not in result.skipped_names:
                result.skipped_names.append(raw)
            continue
        if _cycle_decision_blocks_alias(record):
            if raw not in result.skipped_names:
                result.skipped_names.append(raw)
            continue

        lookup = lookup_alias_for_name(cycle=cycle, raw_name=raw)
        if lookup.status in {"AMBIGUOUS", "CONFLICTED"}:
            if raw not in result.ambiguous_names:
                result.ambiguous_names.append(raw)
            for pending_record in records:
                if pending_record.status == InvigilationStaffNameMatch.STATUS_PENDING:
                    pending_record.status = InvigilationStaffNameMatch.STATUS_AMBIGUOUS
                    pending_record.auto_match_status = InvigilationAssignment.MATCH_AMBIGUOUS
                    pending_record.save(update_fields=["status", "auto_match_status"])
            assignment.staff_profile_id = None
            assignment.match_status = InvigilationAssignment.MATCH_AMBIGUOUS
            assignment.save(update_fields=["staff_profile", "match_status"])
            continue
        if lookup.status != "MATCHED" or not lookup.profile_id:
            continue

        assignment.staff_profile_id = lookup.profile_id
        assignment.match_status = InvigilationAssignment.MATCH_ALIAS_MATCHED
        assignment.save(update_fields=["staff_profile", "match_status"])
        result.assignment_updates += 1
        from apps.exams_invigilation.services.ledger_persistence_services import (
            update_ledger_staff_profiles_for_identity,
        )

        update_ledger_staff_profiles_for_identity(
            cycle,
            identity_key=identity_key,
            profile_id=lookup.profile_id,
        )
        if identity_key not in applied_identities:
            result.match_updates += _apply_saved_mapping_to_identity(
                cycle=cycle,
                identity_key=identity_key,
                profile_id=lookup.profile_id,
                match_records=records,
            )
            applied_identities.add(identity_key)
        if raw not in result.names_updated:
            result.names_updated.append(raw)
        if lookup.alias_id:
            used_alias_ids.add(lookup.alias_id)

    latest_run = _latest_run(cycle)
    if latest_run:
        for chart_row in StaffDutyChartRow.objects.filter(extraction_run=latest_run).exclude(staff_name_raw=""):
            raw = chart_row.staff_name_raw.strip()
            identity_key = invigilator_identity_key(raw)
            scanned_normalized.add(identity_key)
            records = _match_records_for_identity(cycle, identity_key, cache=match_by_identity)
            record = records[0] if records else None
            if is_fragment_quarantined_name(raw, record=record):
                continue
            if _cycle_decision_blocks_alias(record):
                continue
            if chart_row.staff_profile_id and chart_row.match_status in {
                InvigilationAssignment.MATCH_CONFIRMED,
                InvigilationAssignment.MATCH_ALIAS_MATCHED,
                InvigilationAssignment.MATCH_MATCHED,
            }:
                continue
            lookup = lookup_alias_for_name(cycle=cycle, raw_name=raw)
            if lookup.status != "MATCHED" or not lookup.profile_id:
                continue
            chart_row.staff_profile_id = lookup.profile_id
            chart_row.match_status = InvigilationAssignment.MATCH_ALIAS_MATCHED
            chart_row.save(update_fields=["staff_profile", "match_status"])
            result.chart_updates += 1
            from apps.exams_invigilation.services.ledger_persistence_services import (
                update_ledger_staff_profiles_for_identity,
            )

            update_ledger_staff_profiles_for_identity(
                cycle,
                identity_key=identity_key,
                profile_id=lookup.profile_id,
            )
            if identity_key not in applied_identities:
                result.match_updates += _apply_saved_mapping_to_identity(
                    cycle=cycle,
                    identity_key=identity_key,
                    profile_id=lookup.profile_id,
                    match_records=records,
                )
                applied_identities.add(identity_key)
            if lookup.alias_id:
                used_alias_ids.add(lookup.alias_id)

    result.names_scanned = len(scanned_normalized)
    result.aliases_applied = len(result.names_updated)
    result.conflicted_skipped = len(result.ambiguous_names)
    result.unresolved_remaining = (
        InvigilationAssignment.objects.filter(cycle=cycle, staff_profile__isnull=True)
        .exclude(staff_name_raw="")
        .exclude(status=InvigilationAssignment.STATUS_CANCELLED)
        .count()
    )

    _touch_alias_used(used_alias_ids)

    from apps.exams_invigilation.services.ledger_profile_backfill_services import (
        backfill_ledger_staff_profiles_for_cycle,
    )

    backfill_ledger_staff_profiles_for_cycle(cycle)

    audit_action = (
        "INVIGILATION_SAVED_STAFF_MAPPINGS_AUTO_APPLIED"
        if auto_apply
        else "INVIGILATION_STAFF_ALIAS_APPLIED_TO_CYCLE"
    )
    log_invigilation(
        user,
        audit_action,
        "InvigilationCycle",
        cycle.pk,
        after={
            "auto_apply": auto_apply,
            "names_scanned": result.names_scanned,
            "aliases_applied": result.aliases_applied,
            "assignment_updates": result.assignment_updates,
            "chart_updates": result.chart_updates,
            "match_updates": result.match_updates,
            "conflicted_skipped": result.conflicted_skipped,
            "unresolved_remaining": result.unresolved_remaining,
            "raw_names": result.names_updated[:50],
            "raw_names_truncated": len(result.names_updated) > 50,
        },
    )
    return result
