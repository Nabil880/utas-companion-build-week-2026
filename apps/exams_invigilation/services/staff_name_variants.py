"""Equivalent raw-name variant helpers for invigilation staff matching."""

from __future__ import annotations

from collections import defaultdict

from django.db import transaction

from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationDutyLedgerEntry,
    InvigilationStaffNameMatch,
    PdfExtractionRun,
    StaffDutyChartRow,
)
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key


def collect_raw_variants_for_identity(
    cycle: InvigilationCycle,
    identity_key: str,
) -> list[str]:
    """Distinct extracted raw names that share the same invigilator identity key."""
    variants: set[str] = set()
    for raw in (
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .values_list("staff_name_raw", flat=True)
    ):
        if invigilator_identity_key(raw) == identity_key:
            variants.add(raw.strip())
    latest_run = (
        PdfExtractionRun.objects.filter(cycle=cycle).order_by("-run_number").first()
    )
    if latest_run:
        for raw in (
            StaffDutyChartRow.objects.filter(extraction_run=latest_run)
            .exclude(staff_name_raw="")
            .values_list("staff_name_raw", flat=True)
        ):
            if invigilator_identity_key(raw) == identity_key:
                variants.add(raw.strip())
        for raw in (
            InvigilationDutyLedgerEntry.objects.filter(extraction_run=latest_run)
            .exclude(raw_staff_name="")
            .values_list("raw_staff_name", flat=True)
        ):
            if invigilator_identity_key(raw) == identity_key:
                variants.add(raw.strip())
    for raw in (
        InvigilationStaffNameMatch.objects.filter(cycle=cycle)
        .exclude(raw_name="")
        .values_list("raw_name", flat=True)
    ):
        if invigilator_identity_key(raw) == identity_key:
            variants.add(raw.strip())
    return sorted(variants, key=str.casefold)


def equivalent_variant_map(cycle: InvigilationCycle) -> dict[str, list[str]]:
    """Map identity key -> sorted raw-name variants (only keys with 2+ variants)."""
    buckets: dict[str, set[str]] = defaultdict(set)
    for raw in collect_all_raw_names(cycle):
        buckets[invigilator_identity_key(raw)].add(raw)
    return {
        key: sorted(values, key=str.casefold)
        for key, values in buckets.items()
        if len(values) > 1
    }


def collect_all_raw_names(cycle: InvigilationCycle) -> set[str]:
    names: set[str] = set()
    for raw in (
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .values_list("staff_name_raw", flat=True)
    ):
        names.add(raw.strip())
    latest_run = (
        PdfExtractionRun.objects.filter(cycle=cycle).order_by("-run_number").first()
    )
    if latest_run:
        for raw in (
            StaffDutyChartRow.objects.filter(extraction_run=latest_run)
            .exclude(staff_name_raw="")
            .values_list("staff_name_raw", flat=True)
        ):
            names.add(raw.strip())
        for raw in (
            InvigilationDutyLedgerEntry.objects.filter(
                extraction_run=latest_run,
                counts_toward_official_total=True,
            )
            .exclude(raw_staff_name="")
            .values_list("raw_staff_name", flat=True)
        ):
            names.add(raw.strip())
    for raw in (
        InvigilationStaffNameMatch.objects.filter(cycle=cycle)
        .exclude(raw_name="")
        .values_list("raw_name", flat=True)
    ):
        names.add(raw.strip())
    return names


def equivalent_pending_records(
    cycle: InvigilationCycle,
    *,
    identity_key: str,
    exclude_record_id: int | None = None,
) -> list[InvigilationStaffNameMatch]:
    records: list[InvigilationStaffNameMatch] = []
    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle):
        if exclude_record_id and record.pk == exclude_record_id:
            continue
        if invigilator_identity_key(record.raw_name) != identity_key:
            continue
        if record.status in {
            InvigilationStaffNameMatch.STATUS_CONFIRMED,
            InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
        }:
            continue
        records.append(record)
    return records


@transaction.atomic
def refresh_pending_normalized_names(cycle: InvigilationCycle) -> dict[str, int | list[str]]:
    """Recompute normalized_name for pending rows and merge duplicate pending variants."""
    pending = list(
        InvigilationStaffNameMatch.objects.filter(
            cycle=cycle,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
    )
    groups: dict[str, list[InvigilationStaffNameMatch]] = defaultdict(list)
    updated_keys: list[str] = []
    for record in pending:
        new_key = invigilator_identity_key(record.raw_name)
        groups[new_key].append(record)

    merged = 0
    updated = 0
    for identity_key, records in groups.items():
        records.sort(
            key=lambda item: (
                0 if item.staff_profile_id else 1,
                item.normalized_name != identity_key,
                -len(item.raw_name),
                item.raw_name.casefold(),
            )
        )
        canonical = records[0]
        for duplicate in records[1:]:
            updated_keys.append(
                f"merged duplicate {duplicate.raw_name!r} ({duplicate.normalized_name!r}) into {canonical.raw_name!r}"
            )
            duplicate.delete()
            merged += 1
        if canonical.normalized_name != identity_key:
            updated_keys.append(
                f"{canonical.raw_name!r}: {canonical.normalized_name!r} -> {identity_key!r}"
            )
            canonical.normalized_name = identity_key
            canonical.save(update_fields=["normalized_name"])
            updated += 1

    return {
        "pending_scanned": len(pending),
        "normalized_updated": updated,
        "duplicates_merged": merged,
        "changes": updated_keys,
    }
