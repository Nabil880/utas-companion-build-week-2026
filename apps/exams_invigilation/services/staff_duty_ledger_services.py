"""Global per-staff duty ledger summaries for invigilation cycles."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Count

from apps.exams_invigilation.models import (
    InvigilationCycle,
    InvigilationDutyLedgerEntry,
    PdfExtractionRun,
    StaffDutyChartRow,
)
from apps.exams_invigilation.parser.duty_code_classifier import normalize_duty_code
from apps.exams_invigilation.services.ledger_persistence_services import persist_duty_ledger_for_extraction
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key


@dataclass
class StaffDutyLedgerSummary:
    identity_key: str
    official_duty_count: int = 0
    duty_codes: list[str] = field(default_factory=list)
    linked_schedule_duty_count: int = 0
    other_duty_count: int = 0
    standby_count: int = 0
    srd_count: int = 0
    chart_only_count: int = 0
    is_chart_backed: bool = False
    legacy_assignment_count: int = 0


def _latest_completed_run(cycle: InvigilationCycle) -> PdfExtractionRun | None:
    return (
        cycle.extraction_runs.filter(status=PdfExtractionRun.STATUS_COMPLETED)
        .order_by("-run_number")
        .first()
    )


def _chart_backed_identities(cycle: InvigilationCycle, extraction_run: PdfExtractionRun) -> set[str]:
    keys: set[str] = set()
    for chart_row in StaffDutyChartRow.objects.filter(extraction_run=extraction_run).exclude(staff_name_raw=""):
        keys.add(invigilator_identity_key(chart_row.staff_name_raw))
    return keys


def _legacy_assignment_counts(cycle: InvigilationCycle) -> dict[str, int]:
    from apps.exams_invigilation.models import InvigilationAssignment

    counts: dict[str, int] = {}
    rows = (
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .values("staff_name_raw")
        .annotate(count=Count("id"))
    )
    for row in rows:
        key = invigilator_identity_key(row["staff_name_raw"])
        counts[key] = counts.get(key, 0) + row["count"]
    return counts


def _ordered_duty_codes(
    cycle: InvigilationCycle,
    extraction_run: PdfExtractionRun,
    identity_key: str,
    countable: list[InvigilationDutyLedgerEntry],
) -> list[str]:
    countable_codes = {entry.duty_code for entry in countable if entry.duty_code}
    for chart_row in StaffDutyChartRow.objects.filter(extraction_run=extraction_run).exclude(staff_name_raw=""):
        if invigilator_identity_key(chart_row.staff_name_raw) != identity_key:
            continue
        ordered: list[str] = []
        for cell in chart_row.cells.all().order_by("column_index"):
            code = cell.duty_code_normalized
            if code in countable_codes and code not in ordered:
                ordered.append(code)
        if ordered:
            return ordered

    supplemental_order: list[str] = []
    for entry in countable:
        if entry.duty_code and entry.duty_code not in supplemental_order:
            supplemental_order.append(entry.duty_code)
    return supplemental_order


def _summary_from_entries(
    identity_key: str,
    entries: list[InvigilationDutyLedgerEntry],
    *,
    is_chart_backed: bool,
    legacy_assignment_count: int,
    cycle: InvigilationCycle,
    extraction_run: PdfExtractionRun,
) -> StaffDutyLedgerSummary:
    countable = [entry for entry in entries if entry.counts_toward_official_total]
    codes = _ordered_duty_codes(cycle, extraction_run, identity_key, countable)
    linked_codes = {
        entry.duty_code
        for entry in countable
        if entry.duty_type == InvigilationDutyLedgerEntry.DUTY_TYPE_REGULAR
        and entry.linked_exam_duty_id
    }
    standby_count = sum(1 for entry in countable if entry.duty_type == InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY)
    srd_count = sum(1 for entry in countable if entry.duty_type == InvigilationDutyLedgerEntry.DUTY_TYPE_SRD)
    chart_only_count = sum(
        1
        for entry in countable
        if entry.source_section == InvigilationDutyLedgerEntry.SOURCE_CHART
        and entry.duty_code not in linked_codes
        and entry.duty_type
        not in {
            InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY,
            InvigilationDutyLedgerEntry.DUTY_TYPE_SRD,
        }
    )
    official = len(codes)
    linked = len(linked_codes)
    return StaffDutyLedgerSummary(
        identity_key=identity_key,
        official_duty_count=official,
        duty_codes=codes,
        linked_schedule_duty_count=linked,
        other_duty_count=max(0, official - linked),
        standby_count=standby_count,
        srd_count=srd_count,
        chart_only_count=chart_only_count,
        is_chart_backed=is_chart_backed,
        legacy_assignment_count=legacy_assignment_count,
    )


def build_staff_duty_ledger_for_cycle(
    cycle: InvigilationCycle,
    *,
    extraction_run: PdfExtractionRun | None = None,
    supplemental_entries=None,
    force_rebuild: bool = False,
) -> list[InvigilationDutyLedgerEntry]:
    """Ensure ledger rows exist for the latest completed extraction run."""
    run = extraction_run or _latest_completed_run(cycle)
    if not run:
        return []
    if force_rebuild or not InvigilationDutyLedgerEntry.objects.filter(extraction_run=run).exists():
        persist_duty_ledger_for_extraction(
            cycle=cycle,
            extraction_run=run,
            supplemental_entries=supplemental_entries,
        )
    return list(
        InvigilationDutyLedgerEntry.objects.filter(extraction_run=run)
        .select_related("linked_exam_duty", "linked_exam_duty__session", "staff_profile")
        .order_by("normalized_identity_key", "duty_code")
    )


def official_duty_summary_for_identity(
    cycle: InvigilationCycle,
    identity_key: str,
    *,
    summaries: dict[str, StaffDutyLedgerSummary] | None = None,
) -> StaffDutyLedgerSummary:
    cache = summaries if summaries is not None else build_duty_ledger_summaries_for_cycle(cycle)
    return cache.get(identity_key) or StaffDutyLedgerSummary(identity_key=identity_key)


def build_duty_ledger_summaries_for_cycle(cycle: InvigilationCycle) -> dict[str, StaffDutyLedgerSummary]:
    run = _latest_completed_run(cycle)
    if not run:
        return {}
    if not InvigilationDutyLedgerEntry.objects.filter(extraction_run=run).exists():
        build_staff_duty_ledger_for_cycle(cycle, extraction_run=run)

    legacy_counts = _legacy_assignment_counts(cycle)
    chart_keys = _chart_backed_identities(cycle, run)
    entries = list(
        InvigilationDutyLedgerEntry.objects.filter(extraction_run=run)
        .select_related("linked_exam_duty")
        .order_by("normalized_identity_key", "duty_code")
    )
    by_identity: dict[str, list[InvigilationDutyLedgerEntry]] = defaultdict(list)
    for entry in entries:
        by_identity[entry.normalized_identity_key].append(entry)

    summaries: dict[str, StaffDutyLedgerSummary] = {}
    all_keys = set(by_identity) | set(legacy_counts)
    for key in all_keys:
        summaries[key] = _summary_from_entries(
            key,
            by_identity.get(key, []),
            is_chart_backed=key in chart_keys,
            legacy_assignment_count=legacy_counts.get(key, 0),
            cycle=cycle,
            extraction_run=run,
        )
    return summaries


def duplicate_duty_codes_by_identity(cycle: InvigilationCycle) -> dict[str, list[str]]:
    """Return identity keys with duplicate countable duty codes (parser pollution)."""
    run = _latest_completed_run(cycle)
    if not run:
        return {}
    from collections import Counter

    pairs = InvigilationDutyLedgerEntry.objects.filter(
        extraction_run=run,
        counts_toward_official_total=True,
    ).values_list("normalized_identity_key", "duty_code")
    counter = Counter(pairs)
    duplicates: dict[str, list[str]] = {}
    for (identity_key, duty_code), count in counter.items():
        if count > 1:
            duplicates.setdefault(identity_key, []).append(duty_code)
    return duplicates


def ledger_readiness_warnings(cycle: InvigilationCycle) -> list[str]:
    run = _latest_completed_run(cycle)
    if not run:
        return []
    warnings: list[str] = []
    reconciliation = run.reconciliation_summary_json or {}
    supplemental = reconciliation.get("supplemental_duty_parse") or {}
    ledger_qs = InvigilationDutyLedgerEntry.objects.filter(extraction_run=run)
    standby_count = ledger_qs.filter(duty_type=InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY).count()
    srd_count = ledger_qs.filter(duty_type=InvigilationDutyLedgerEntry.DUTY_TYPE_SRD).count()
    if supplemental.get("standby_sections_found") and standby_count == 0:
        warnings.append("PDF contains standby sections but the duty ledger has no standby entries.")
    if supplemental.get("srd_sections_found") and srd_count == 0:
        warnings.append("PDF contains supporting-requirements sections but the duty ledger has no SRD entries.")
    from apps.exams_invigilation.services.ledger_profile_backfill_services import (
        counting_unresolved_ledger_entries_needing_review,
    )

    unresolved = counting_unresolved_ledger_entries_needing_review(cycle)
    if unresolved:
        warnings.append(f"{unresolved} parsed duties need a staff profile link.")
    malformed = ledger_qs.filter(duty_code="").count()
    if malformed:
        warnings.append(f"{malformed} ledger entries have malformed or empty duty codes.")
    duplicates = duplicate_duty_codes_by_identity(cycle)
    if duplicates:
        warnings.append(
            f"{len(duplicates)} staff identities have duplicate duty codes in the ledger."
        )
    return warnings
