"""Resolve staff_profile on InvigilationDutyLedgerEntry rows from known cycle identities."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from django.db import transaction

from apps.accounts.models import StaffProfile
from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationDutyLedgerEntry,
    InvigilationStaffNameMatch,
    PdfExtractionRun,
    StaffDutyChartRow,
)
from apps.exams_invigilation.parser.staff_name_fragment_guard import (
    ACTION_QUARANTINE,
    assess_invigilator_raw_name,
)
from apps.exams_invigilation.services import staff_alias_services
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from apps.exams_invigilation.services.staff_name_variants import collect_raw_variants_for_identity


REASON_IDENTITY_MISMATCH = "identity_key_mismatch"
REASON_VARIANT_NOT_CORRECTED = "raw_name_variant_not_covered_by_saved_correction"
REASON_SUPPLEMENTAL_POLLUTION = "supplemental_parser_extracted_non_staff_text"
REASON_PROFILE_MISSING_DB = "staff_profile_missing_from_db"
REASON_FRAGMENT_POLLUTED = "duplicate_fragment_polluted_raw_name"
REASON_EXTERNAL_NON_PROFILE = "external_non_profile_duty_holder"
REASON_CYCLE_PROFILE_AVAILABLE = "cycle_identity_profile_available"
REASON_NO_CYCLE_PROFILE = "no_recognized_cycle_profile"

REASON_NO_SAVED_CORRECTION = "no_saved_staff_name_correction_exists"
REASON_VARIANT_DIFFERS = "raw_name_variant_differs_from_saved_correction"
REASON_UNSAFE_FUZZY = "possible_staff_profile_unsafe_to_auto_link"
REASON_PARSER_NON_STAFF = "likely_parser_non_staff_text"
REASON_MISSING_PROFILE_USER = "missing_staff_profile_or_user"


@dataclass
class LedgerProfileBackfillResult:
    scanned: int = 0
    updated: int = 0
    by_source: dict[str, int] = field(default_factory=dict)
    skipped_allowed_unresolved: int = 0


@dataclass
class UnresolvedLedgerEntryInspection:
    entry_id: int
    duty_code: str
    duty_type: str
    source_section: str
    source_page: int
    raw_staff_name: str
    normalized_identity_key: str
    counts_toward_official_total: bool
    in_staff_name_match: bool
    in_assignment: bool
    in_chart_row: bool
    has_active_saved_correction: bool
    suggested_profile_id: int | None = None
    suggested_profile_name: str = ""
    reason: str = ""
    blocks_confirm: bool = True
    resolvable_profile_id: int | None = None
    resolve_source: str = ""


def _latest_completed_run(cycle: InvigilationCycle) -> PdfExtractionRun | None:
    return (
        cycle.extraction_runs.filter(status=PdfExtractionRun.STATUS_COMPLETED)
        .order_by("-run_number")
        .first()
    )


def _profile_from_staff_name_match(cycle: InvigilationCycle, identity_key: str) -> int | None:
    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle).only(
        "raw_name",
        "staff_profile_id",
        "status",
    ):
        if invigilator_identity_key(record.raw_name) == identity_key and record.staff_profile_id:
            return record.staff_profile_id
    return None


def _profile_from_assignment(cycle: InvigilationCycle, identity_key: str) -> int | None:
    for assignment in (
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .exclude(status=InvigilationAssignment.STATUS_CANCELLED)
        .only("staff_name_raw", "staff_profile_id")
    ):
        if invigilator_identity_key(assignment.staff_name_raw) == identity_key and assignment.staff_profile_id:
            return assignment.staff_profile_id
    return None


def _profile_from_chart_row(cycle: InvigilationCycle, identity_key: str) -> int | None:
    run = _latest_completed_run(cycle)
    if not run:
        return None
    for chart_row in (
        StaffDutyChartRow.objects.filter(extraction_run=run)
        .exclude(staff_name_raw="")
        .only("staff_name_raw", "staff_profile_id")
    ):
        if invigilator_identity_key(chart_row.staff_name_raw) == identity_key and chart_row.staff_profile_id:
            return chart_row.staff_profile_id
    return None


def _profile_from_saved_correction(cycle: InvigilationCycle, *, raw_names: list[str]) -> int | None:
    seen: set[str] = set()
    for raw in raw_names:
        cleaned = (raw or "").strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        lookup = staff_alias_services.lookup_alias_for_name(cycle=cycle, raw_name=cleaned)
        if lookup.status == "MATCHED" and lookup.profile_id:
            if StaffProfile.objects.filter(pk=lookup.profile_id).exists():
                return lookup.profile_id
    return None


def _profile_from_equivalent_variants(cycle: InvigilationCycle, identity_key: str) -> int | None:
    for raw_variant in collect_raw_variants_for_identity(cycle, identity_key):
        profile_id = _profile_from_saved_correction(cycle, raw_names=[raw_variant])
        if profile_id:
            return profile_id
    return None


def _profile_from_approved_email(cycle: InvigilationCycle, identity_key: str) -> int | None:
    """Use StaffProfile email only when an approved match row carries the same email."""
    for record in (
        InvigilationStaffNameMatch.objects.filter(cycle=cycle, staff_profile__isnull=False)
        .select_related("staff_profile")
        .only("raw_name", "staff_profile_id", "staff_profile__email", "mobile_number")
    ):
        if invigilator_identity_key(record.raw_name) != identity_key:
            continue
        email = (record.staff_profile.email or "").strip().casefold()
        mobile = (record.mobile_number or "").strip()
        if email and StaffProfile.objects.filter(email__iexact=email, pk=record.staff_profile_id).exists():
            return record.staff_profile_id
        if mobile and record.staff_profile_id:
            return record.staff_profile_id
    return None


def resolve_profile_for_ledger_identity(
    cycle: InvigilationCycle,
    *,
    identity_key: str,
    raw_staff_name: str = "",
) -> tuple[int | None, str]:
    if not identity_key:
        return None, ""

    profile_id = _profile_from_staff_name_match(cycle, identity_key)
    if profile_id:
        return profile_id, "staff_name_match"

    profile_id = _profile_from_assignment(cycle, identity_key)
    if profile_id:
        return profile_id, "assignment"

    profile_id = _profile_from_chart_row(cycle, identity_key)
    if profile_id:
        return profile_id, "chart_row"

    raw_names = [raw_staff_name] if raw_staff_name else []
    raw_names.extend(collect_raw_variants_for_identity(cycle, identity_key))
    profile_id = _profile_from_saved_correction(cycle, raw_names=raw_names)
    if profile_id:
        return profile_id, "saved_correction"

    profile_id = _profile_from_equivalent_variants(cycle, identity_key)
    if profile_id:
        return profile_id, "equivalent_variant"

    profile_id = _profile_from_approved_email(cycle, identity_key)
    if profile_id:
        return profile_id, "approved_email"

    return None, ""


def _match_record_for_identity(cycle: InvigilationCycle, identity_key: str) -> InvigilationStaffNameMatch | None:
    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle).only(
        "raw_name",
        "status",
        "remarks",
        "staff_profile_id",
    ):
        if invigilator_identity_key(record.raw_name) == identity_key:
            return record
    return None


def entry_allowed_unresolved_without_profile(
    cycle: InvigilationCycle,
    entry: InvigilationDutyLedgerEntry,
) -> bool:
    if not entry.counts_toward_official_total:
        return True
    record = _match_record_for_identity(cycle, entry.normalized_identity_key)
    if staff_alias_services.is_fragment_quarantined_name(entry.raw_staff_name, record=record):
        return True
    if assess_invigilator_raw_name(entry.raw_staff_name).action == ACTION_QUARANTINE:
        return True
    if record and record.status == InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED and not record.staff_profile_id:
        if "FRAGMENT_QUARANTINED" not in (record.remarks or ""):
            return True
    return False


def classify_unresolved_ledger_reason(
    cycle: InvigilationCycle,
    entry: InvigilationDutyLedgerEntry,
    *,
    resolvable_profile_id: int | None = None,
    resolve_source: str = "",
) -> str:
    if entry_allowed_unresolved_without_profile(cycle, entry):
        if assess_invigilator_raw_name(entry.raw_staff_name).action == ACTION_QUARANTINE:
            return REASON_FRAGMENT_POLLUTED
        record = _match_record_for_identity(cycle, entry.normalized_identity_key)
        if record and record.status == InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED:
            return REASON_EXTERNAL_NON_PROFILE
        return REASON_FRAGMENT_POLLUTED

    if resolvable_profile_id and resolve_source:
        return REASON_CYCLE_PROFILE_AVAILABLE

    if assess_invigilator_raw_name(entry.raw_staff_name).action == ACTION_QUARANTINE:
        return REASON_SUPPLEMENTAL_POLLUTION

    lookup = staff_alias_services.lookup_alias_for_name(cycle=cycle, raw_name=entry.raw_staff_name)
    if lookup.status == "CONFLICTED":
        return REASON_VARIANT_NOT_CORRECTED
    if lookup.status == "MATCHED" and lookup.profile_id and not StaffProfile.objects.filter(pk=lookup.profile_id).exists():
        return REASON_PROFILE_MISSING_DB

    has_cycle_profile = any(
        [
            _profile_from_staff_name_match(cycle, entry.normalized_identity_key),
            _profile_from_assignment(cycle, entry.normalized_identity_key),
            _profile_from_chart_row(cycle, entry.normalized_identity_key),
        ]
    )
    if has_cycle_profile:
        return REASON_CYCLE_PROFILE_AVAILABLE

    if lookup.status == "NONE" and not has_cycle_profile:
        if not any(_cycle_identity_flags(cycle, entry.normalized_identity_key)):
            return REASON_IDENTITY_MISMATCH
        return REASON_VARIANT_NOT_CORRECTED

    return REASON_NO_CYCLE_PROFILE


def _cycle_identity_flags(cycle: InvigilationCycle, identity_key: str) -> tuple[bool, bool, bool]:
    in_match = any(
        invigilator_identity_key(raw) == identity_key
        for raw in InvigilationStaffNameMatch.objects.filter(cycle=cycle).values_list("raw_name", flat=True)
    )
    in_assignment = any(
        invigilator_identity_key(raw) == identity_key
        for raw in InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .values_list("staff_name_raw", flat=True)
    )
    run = _latest_completed_run(cycle)
    in_chart = False
    if run:
        in_chart = any(
            invigilator_identity_key(raw) == identity_key
            for raw in StaffDutyChartRow.objects.filter(extraction_run=run)
            .exclude(staff_name_raw="")
            .values_list("staff_name_raw", flat=True)
        )
    return in_match, in_assignment, in_chart


def _has_active_saved_correction(cycle: InvigilationCycle, raw_staff_name: str) -> bool:
    lookup = staff_alias_services.lookup_alias_for_name(cycle=cycle, raw_name=raw_staff_name)
    return lookup.status == "MATCHED"


def _diagnostic_suggestion(cycle: InvigilationCycle, raw_staff_name: str) -> tuple[int | None, str]:
    from apps.exams_invigilation.services.staff_matching import suggest_staff_candidates

    candidates = suggest_staff_candidates(raw_staff_name, cycle=cycle)
    if not candidates:
        return None, ""
    top = candidates[0]
    return top.profile_id, top.name


@transaction.atomic
def backfill_ledger_staff_profiles_for_cycle(cycle: InvigilationCycle) -> LedgerProfileBackfillResult:
    run = _latest_completed_run(cycle)
    result = LedgerProfileBackfillResult()
    if not run:
        return result

    unresolved = list(
        InvigilationDutyLedgerEntry.objects.filter(
            extraction_run=run,
            staff_profile__isnull=True,
        )
        .exclude(raw_staff_name="")
        .only(
            "id",
            "raw_staff_name",
            "normalized_identity_key",
            "counts_toward_official_total",
            "duty_code",
            "duty_type",
            "source_section",
        )
    )
    result.scanned = len(unresolved)

    for entry in unresolved:
        profile_id, source = resolve_profile_for_ledger_identity(
            cycle,
            identity_key=entry.normalized_identity_key,
            raw_staff_name=entry.raw_staff_name,
        )
        if not profile_id:
            if entry_allowed_unresolved_without_profile(cycle, entry):
                result.skipped_allowed_unresolved += 1
            continue
        updated = InvigilationDutyLedgerEntry.objects.filter(pk=entry.pk, staff_profile__isnull=True).update(
            staff_profile_id=profile_id
        )
        if updated:
            result.updated += 1
            result.by_source[source] = result.by_source.get(source, 0) + 1

    return result


def counting_unresolved_ledger_entries_needing_review(cycle: InvigilationCycle) -> int:
    run = _latest_completed_run(cycle)
    if not run:
        return 0
    count = 0
    entries = InvigilationDutyLedgerEntry.objects.filter(
        extraction_run=run,
        staff_profile__isnull=True,
        counts_toward_official_total=True,
    ).exclude(raw_staff_name="")
    for entry in entries.only("raw_staff_name", "normalized_identity_key", "counts_toward_official_total"):
        if entry_allowed_unresolved_without_profile(cycle, entry):
            continue
        count += 1
    return count


def inspect_unresolved_ledger_entries(
    cycle: InvigilationCycle,
    *,
    limit: int | None = None,
) -> list[UnresolvedLedgerEntryInspection]:
    run = _latest_completed_run(cycle)
    if not run:
        return []

    entries = (
        InvigilationDutyLedgerEntry.objects.filter(
            extraction_run=run,
            staff_profile__isnull=True,
        )
        .exclude(raw_staff_name="")
        .order_by("normalized_identity_key", "duty_code")
    )
    if limit is not None:
        entries = entries[:limit]

    inspections: list[UnresolvedLedgerEntryInspection] = []
    for entry in entries:
        in_match, in_assignment, in_chart = _cycle_identity_flags(cycle, entry.normalized_identity_key)
        resolvable_id, resolve_source = resolve_profile_for_ledger_identity(
            cycle,
            identity_key=entry.normalized_identity_key,
            raw_staff_name=entry.raw_staff_name,
        )
        reason = classify_unresolved_ledger_reason(
            cycle,
            entry,
            resolvable_profile_id=resolvable_id,
            resolve_source=resolve_source,
        )
        allowed = entry_allowed_unresolved_without_profile(cycle, entry)
        suggested_id, suggested_name = _diagnostic_suggestion(cycle, entry.raw_staff_name)
        inspections.append(
            UnresolvedLedgerEntryInspection(
                entry_id=entry.pk,
                duty_code=entry.duty_code,
                duty_type=entry.duty_type,
                source_section=entry.source_section,
                source_page=entry.source_page,
                raw_staff_name=entry.raw_staff_name,
                normalized_identity_key=entry.normalized_identity_key,
                counts_toward_official_total=entry.counts_toward_official_total,
                in_staff_name_match=in_match,
                in_assignment=in_assignment,
                in_chart_row=in_chart,
                has_active_saved_correction=_has_active_saved_correction(cycle, entry.raw_staff_name),
                suggested_profile_id=suggested_id,
                suggested_profile_name=suggested_name,
                reason=reason,
                blocks_confirm=not allowed,
                resolvable_profile_id=resolvable_id,
                resolve_source=resolve_source,
            )
        )
    return inspections


def unresolved_reason_breakdown(
    inspections: list[UnresolvedLedgerEntryInspection],
) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for item in inspections:
        counts[item.reason] += 1
    return dict(counts)


@dataclass
class SupplementalOnlyIdentityRow:
    number: int
    raw_staff_name: str
    normalized_identity_key: str
    duty_codes: list[str]
    duty_types: list[str]
    source_sections: list[str]
    source_pages: list[int]
    suggested_profile_id: int | None = None
    suggested_profile_name: str = ""
    reason: str = ""
    blocks_confirm: bool = True


def _identity_has_schedule_or_chart(cycle: InvigilationCycle, identity_key: str) -> bool:
    in_match, in_assignment, in_chart = _cycle_identity_flags(cycle, identity_key)
    return in_assignment or in_chart


def is_supplemental_only_identity(cycle: InvigilationCycle, identity_key: str) -> bool:
    """Identity appears in standby/SRD ledger but not in schedule assignments or chart."""
    run = _latest_completed_run(cycle)
    if not run:
        return False
    if _identity_has_schedule_or_chart(cycle, identity_key):
        return False
    return InvigilationDutyLedgerEntry.objects.filter(
        extraction_run=run,
        normalized_identity_key=identity_key,
        duty_type__in=[
            InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY,
            InvigilationDutyLedgerEntry.DUTY_TYPE_SRD,
        ],
    ).exists()


def ledger_sync_metadata_for_cycle(cycle: InvigilationCycle) -> dict[str, dict]:
    """Per identity_key ledger metadata used when syncing staff name matches."""
    run = _latest_completed_run(cycle)
    metadata: dict[str, dict] = {}
    if not run:
        return metadata
    for entry in InvigilationDutyLedgerEntry.objects.filter(
        extraction_run=run,
        counts_toward_official_total=True,
    ).exclude(raw_staff_name=""):
        key = entry.normalized_identity_key
        bucket = metadata.setdefault(
            key,
            {
                "raw_name": entry.raw_staff_name,
                "supplemental_labels": set(),
                "duty_codes": set(),
            },
        )
        if len(entry.raw_staff_name) > len(bucket["raw_name"]):
            bucket["raw_name"] = entry.raw_staff_name
        if entry.duty_type == InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY:
            bucket["supplemental_labels"].add("STANDBY")
        elif entry.duty_type == InvigilationDutyLedgerEntry.DUTY_TYPE_SRD:
            bucket["supplemental_labels"].add("SRD")
        elif entry.source_section in {
            InvigilationDutyLedgerEntry.SOURCE_STANDBY,
            InvigilationDutyLedgerEntry.SOURCE_SRD,
            InvigilationDutyLedgerEntry.SOURCE_SUPPORTING_REQUIREMENTS,
        }:
            bucket["supplemental_labels"].add("SUPPLEMENTAL")
        bucket["duty_codes"].add(entry.duty_code)
    return metadata


def _safe_suggested_profile(
    cycle: InvigilationCycle,
    raw_staff_name: str,
) -> tuple[int | None, str]:
    from apps.exams_invigilation.services.staff_matching import (
        BULK_CONFIRM_THRESHOLD,
        suggest_staff_candidates,
    )

    candidates = suggest_staff_candidates(raw_staff_name, cycle=cycle)
    if not candidates:
        return None, ""
    top = candidates[0]
    if top.score >= BULK_CONFIRM_THRESHOLD:
        return top.profile_id, top.name
    return None, ""


def classify_supplemental_unresolved_reason(
    cycle: InvigilationCycle,
    *,
    identity_key: str,
    raw_staff_name: str,
) -> str:
    if assess_invigilator_raw_name(raw_staff_name).action == ACTION_QUARANTINE:
        return REASON_PARSER_NON_STAFF

    lookup = staff_alias_services.lookup_alias_for_name(cycle=cycle, raw_name=raw_staff_name)
    if lookup.status == "MATCHED" and lookup.profile_id:
        if StaffProfile.objects.filter(pk=lookup.profile_id).exists():
            return REASON_VARIANT_DIFFERS
        return REASON_MISSING_PROFILE_USER
    if lookup.status == "CONFLICTED":
        return REASON_VARIANT_DIFFERS

    for variant in collect_raw_variants_for_identity(cycle, identity_key):
        if variant == raw_staff_name:
            continue
        variant_lookup = staff_alias_services.lookup_alias_for_name(cycle=cycle, raw_name=variant)
        if variant_lookup.status == "MATCHED":
            return REASON_VARIANT_DIFFERS

    suggested_id, _ = _safe_suggested_profile(cycle, raw_staff_name)
    if suggested_id:
        return REASON_UNSAFE_FUZZY

    profile_id, _ = resolve_profile_for_ledger_identity(
        cycle,
        identity_key=identity_key,
        raw_staff_name=raw_staff_name,
    )
    if not profile_id:
        return REASON_NO_SAVED_CORRECTION
    return REASON_NO_SAVED_CORRECTION


def build_supplemental_only_unresolved_table(
    cycle: InvigilationCycle,
) -> list[SupplementalOnlyIdentityRow]:
    run = _latest_completed_run(cycle)
    if not run:
        return []

    by_identity: dict[str, dict] = {}
    entries = InvigilationDutyLedgerEntry.objects.filter(
        extraction_run=run,
        staff_profile__isnull=True,
        counts_toward_official_total=True,
    ).exclude(raw_staff_name="").order_by("normalized_identity_key", "duty_code")

    for entry in entries:
        if entry_allowed_unresolved_without_profile(cycle, entry):
            continue
        key = entry.normalized_identity_key
        if not is_supplemental_only_identity(cycle, key):
            continue
        bucket = by_identity.setdefault(
            key,
            {
                "raw_staff_name": entry.raw_staff_name,
                "duty_codes": [],
                "duty_types": set(),
                "source_sections": set(),
                "source_pages": set(),
            },
        )
        if len(entry.raw_staff_name) > len(bucket["raw_staff_name"]):
            bucket["raw_staff_name"] = entry.raw_staff_name
        if entry.duty_code and entry.duty_code not in bucket["duty_codes"]:
            bucket["duty_codes"].append(entry.duty_code)
        bucket["duty_types"].add(entry.duty_type)
        bucket["source_sections"].add(entry.source_section)
        if entry.source_page:
            bucket["source_pages"].add(entry.source_page)

    rows: list[SupplementalOnlyIdentityRow] = []
    for index, (key, data) in enumerate(sorted(by_identity.items(), key=lambda item: item[1]["raw_staff_name"].casefold()), start=1):
        raw = data["raw_staff_name"]
        suggested_id, suggested_name = _safe_suggested_profile(cycle, raw)
        reason = classify_supplemental_unresolved_reason(cycle, identity_key=key, raw_staff_name=raw)
        rows.append(
            SupplementalOnlyIdentityRow(
                number=index,
                raw_staff_name=raw,
                normalized_identity_key=key,
                duty_codes=data["duty_codes"],
                duty_types=sorted(data["duty_types"]),
                source_sections=sorted(data["source_sections"]),
                source_pages=sorted(data["source_pages"]),
                suggested_profile_id=suggested_id,
                suggested_profile_name=suggested_name,
                reason=reason,
                blocks_confirm=True,
            )
        )
    return rows


def supplemental_unresolved_reason_breakdown(rows: list[SupplementalOnlyIdentityRow]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        counts[row.reason] += 1
    return dict(counts)
