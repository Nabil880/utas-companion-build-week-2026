from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationDutyLedgerEntry,
    InvigilationStaffNameMatch,
    PdfExtractionRun,
    StaffDutyChartRow,
)
from apps.exams_invigilation.services.staff_matching import (
    BULK_CONFIRM_THRESHOLD,
    _digits_only,
    invigilator_identity_key,
    match_staff_name,
    normalize_invigilator_name,
    search_staff_profiles,
    suggest_staff_candidates,
)
from apps.exams_invigilation.services.staff_name_variants import (
    collect_all_raw_names,
    collect_raw_variants_for_identity,
    equivalent_pending_records,
    equivalent_variant_map,
    refresh_pending_normalized_names,
)
from apps.exams_invigilation.parser.staff_name_fragment_guard import (
    ACTION_CLEAN,
    ACTION_QUARANTINE,
    assess_invigilator_raw_name,
)
from apps.exams_invigilation.scope import profile_matches_cycle_scope
from apps.exams_invigilation.services import staff_alias_services
from apps.exams_invigilation.services.staff_duty_review_summary import (
    StaffDutyReviewSummary,
    build_duty_summaries_for_cycle,
)
from apps.exams_invigilation.models import InvigilationStaffNameAlias
from apps.exams_invigilation.services.staff_name_safety import (
    INCORRECT_ALIAS_DISABLE_NOTE,
    is_unsafe_token_only_match,
)


@dataclass
class StaffMatchingReviewRow:
    raw_name: str
    normalized_name: str
    sources: list[str] = field(default_factory=list)
    mobile_number: str = ""
    auto_match_status: str = ""
    review_status: str = InvigilationStaffNameMatch.STATUS_PENDING
    staff_profile_id: int | None = None
    staff_profile_name: str = ""
    assignment_count: int = 0
    suggested_candidates: list[dict] = field(default_factory=list)
    remarks: str = ""
    match_record_id: int | None = None
    equivalent_raw_variants: list[str] = field(default_factory=list)
    official_duty_count: int = 0
    duty_codes: list[str] = field(default_factory=list)
    linked_schedule_duty_count: int = 0
    chart_only_standby_count: int = 0
    requires_manual_review: bool = True
    review_display_label: str = "Needs review"
    parser_display_name: str = ""
    parser_evidence_raw: str = ""
    is_suppressed_fragment: bool = False


@dataclass
class StaffMatchingReviewResult:
    normal_rows: list[StaffMatchingReviewRow] = field(default_factory=list)
    suppressed_fragment_rows: list[StaffMatchingReviewRow] = field(default_factory=list)

    @property
    def all_rows(self) -> list[StaffMatchingReviewRow]:
        return self.normal_rows + self.suppressed_fragment_rows


@dataclass
class BulkHighConfidenceRow:
    raw_name: str
    normalized_name: str
    mobile_number: str
    assignment_count: int
    staff_profile_id: int
    staff_profile_name: str
    score: float
    confidence_label: str
    reason: str
    sources: list[str] = field(default_factory=list)


@dataclass
class BulkConfirmResult:
    confirmed_count: int = 0
    skipped_count: int = 0
    assignment_updates: int = 0
    chart_updates: int = 0
    confirmed_names: list[str] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)


@dataclass
class StaffMatchCorrectionResult:
    success: bool = False
    message: str = ""
    match_id: int | None = None
    raw_name: str = ""
    old_profile_id: int | None = None
    old_profile_name: str = ""
    new_status: str = ""
    aliases_disabled: int = 0
    assignment_updates: int = 0
    chart_updates: int = 0


@dataclass
class PublishReadiness:
    blocking_issue_count: int = 0
    unique_raw_names_count: int = 0
    unmatched_count: int = 0
    ambiguous_count: int = 0
    pending_review_count: int = 0
    auto_matched_count: int = 0
    confirmed_manual_count: int = 0
    bulk_confirmed_count: int = 0
    alias_matched_count: int = 0
    aliases_available_count: int = 0
    aliases_applied_to_cycle_count: int = 0
    bulk_ready_count: int = 0
    remaining_unresolved_count: int = 0
    conflicted_alias_count: int = 0
    left_unresolved_count: int = 0
    special_session_count: int = 0
    merge_fragments_count: int = 0
    technically_publishable: bool = False
    staff_ready: bool = False
    readiness_label: str = "Not ready"
    publish_warning: str = ""
    staff_recognized_count: int = 0
    new_or_unresolved_count: int = 0
    fragments_suppressed_count: int = 0
    conflicted_corrections_count: int = 0
    operational_readiness_label: str = "Run extraction first"
    ledger_warnings: list[str] = field(default_factory=list)
    parsed_duties_needing_profile_count: int = 0
    ledger_profiles_backfilled_count: int = 0


def _latest_run(cycle: InvigilationCycle) -> PdfExtractionRun | None:
    return cycle.extraction_runs.order_by("-run_number").first()


def _resolved_profile_for_identity(cycle: InvigilationCycle, identity_key: str) -> int | None:
    for assignment in (
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .exclude(status=InvigilationAssignment.STATUS_CANCELLED)
        .only("staff_name_raw", "staff_profile_id")
    ):
        if invigilator_identity_key(assignment.staff_name_raw) == identity_key and assignment.staff_profile_id:
            return assignment.staff_profile_id
    latest_run = _latest_run(cycle)
    if latest_run:
        for chart_row in (
            StaffDutyChartRow.objects.filter(extraction_run=latest_run)
            .exclude(staff_name_raw="")
            .only("staff_name_raw", "staff_profile_id")
        ):
            if invigilator_identity_key(chart_row.staff_name_raw) == identity_key and chart_row.staff_profile_id:
                return chart_row.staff_profile_id
    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle).only(
        "raw_name", "staff_profile_id"
    ):
        if invigilator_identity_key(record.raw_name) == identity_key and record.staff_profile_id:
            return record.staff_profile_id
    return None


def _identity_is_suppressed_fragment(
    cycle: InvigilationCycle,
    identity_key: str,
    *,
    match_by_key: dict[str, InvigilationStaffNameMatch],
) -> bool:
    record = match_by_key.get(identity_key)
    for raw_variant in collect_raw_variants_for_identity(cycle, identity_key):
        if staff_alias_services.is_fragment_quarantined_name(raw_variant, record=record):
            return True
    return False


def _identity_is_unresolved(
    cycle: InvigilationCycle,
    identity_key: str,
    *,
    match_by_key: dict[str, InvigilationStaffNameMatch],
) -> bool:
    if _identity_is_suppressed_fragment(cycle, identity_key, match_by_key=match_by_key):
        return False
    if _resolved_profile_for_identity(cycle, identity_key):
        return False
    record = match_by_key.get(identity_key)
    if record and record.status == InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED:
        if "FRAGMENT_QUARANTINED" not in (record.remarks or ""):
            return True
    if record and record.status == InvigilationStaffNameMatch.STATUS_AMBIGUOUS:
        return True
    return True


@dataclass
class StaffIdentityReadinessSummary:
    staff_recognized_count: int = 0
    new_or_unresolved_count: int = 0
    remaining_unresolved_count: int = 0
    fragments_suppressed_count: int = 0


def _compute_staff_identity_readiness(cycle: InvigilationCycle) -> StaffIdentityReadinessSummary:
    match_by_key: dict[str, InvigilationStaffNameMatch] = {}
    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle):
        key = invigilator_identity_key(record.raw_name)
        existing = match_by_key.get(key)
        if not existing or (record.staff_profile_id and not existing.staff_profile_id):
            match_by_key[key] = record

    identity_keys = {invigilator_identity_key(raw) for raw in collect_all_raw_names(cycle)}
    summary = StaffIdentityReadinessSummary()
    for identity_key in identity_keys:
        if _identity_is_suppressed_fragment(cycle, identity_key, match_by_key=match_by_key):
            summary.fragments_suppressed_count += 1
            continue
        if _resolved_profile_for_identity(cycle, identity_key):
            summary.staff_recognized_count += 1
            continue
        if _identity_is_unresolved(cycle, identity_key, match_by_key=match_by_key):
            summary.new_or_unresolved_count += 1
    summary.remaining_unresolved_count = summary.new_or_unresolved_count
    return summary


def _should_preserve_match_row_on_sync(existing: InvigilationStaffNameMatch) -> bool:
    if existing.status in {
        InvigilationStaffNameMatch.STATUS_CONFIRMED,
        InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
        InvigilationStaffNameMatch.STATUS_AMBIGUOUS,
    }:
        return True
    if staff_alias_services.is_saved_correction_resolved(existing):
        return True
    if existing.staff_profile_id:
        return True
    return False


def _refresh_preserved_match_row(
    existing: InvigilationStaffNameMatch,
    *,
    source: str,
    mobile_number: str,
    raw_name: str,
    auto_status: str,
) -> None:
    existing.source = _merge_source(existing.source, source)
    existing.mobile_number = existing.mobile_number or mobile_number
    if not existing.raw_name:
        existing.raw_name = raw_name
    if not existing.staff_profile_id:
        existing.auto_match_status = auto_status
    elif staff_alias_services.is_saved_correction_resolved(existing):
        remarks = existing.remarks or ""
        if "FRAGMENT_QUARANTINED" not in remarks and (
            not remarks.strip()
            or staff_alias_services.SAVED_CORRECTION_RESOLVED_LABEL not in remarks
        ):
            existing.remarks = staff_alias_services.SAVED_CORRECTION_RESOLVED_REMARK
    update_fields = ["source", "mobile_number", "auto_match_status", "raw_name"]
    if staff_alias_services.is_saved_correction_resolved(existing):
        update_fields.append("remarks")
    existing.save(update_fields=update_fields)


def _merge_source(existing: str, new: str) -> str:
    if not existing:
        return new
    if existing == new:
        return existing
    return InvigilationStaffNameMatch.SOURCE_BOTH


def _identity_has_schedule_assignment(cycle: InvigilationCycle, identity_key: str) -> bool:
    for raw in (
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .exclude(status=InvigilationAssignment.STATUS_CANCELLED)
        .values_list("staff_name_raw", flat=True)
    ):
        if invigilator_identity_key(raw) == identity_key:
            return True
    return False


def _identity_has_chart_row(cycle: InvigilationCycle, identity_key: str) -> bool:
    latest_run = _latest_run(cycle)
    if not latest_run:
        return False
    for raw in (
        StaffDutyChartRow.objects.filter(extraction_run=latest_run)
        .exclude(staff_name_raw="")
        .values_list("staff_name_raw", flat=True)
    ):
        if invigilator_identity_key(raw) == identity_key:
            return True
    return False


def _supplemental_source_labels_for_identity(cycle: InvigilationCycle, identity_key: str) -> list[str]:
    latest_run = _latest_run(cycle)
    if not latest_run:
        return []
    labels: set[str] = set()
    for entry in InvigilationDutyLedgerEntry.objects.filter(
        extraction_run=latest_run,
        normalized_identity_key=identity_key,
        counts_toward_official_total=True,
    ):
        if entry.duty_type == InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY:
            labels.add("STANDBY")
        elif entry.duty_type == InvigilationDutyLedgerEntry.DUTY_TYPE_SRD:
            labels.add("SRD")
        elif entry.source_section in {
            InvigilationDutyLedgerEntry.SOURCE_STANDBY,
            InvigilationDutyLedgerEntry.SOURCE_SRD,
            InvigilationDutyLedgerEntry.SOURCE_SUPPORTING_REQUIREMENTS,
        }:
            labels.add("SUPPLEMENTAL")
    return sorted(labels)


def _review_display_sources(
    cycle: InvigilationCycle,
    identity_key: str,
    record: InvigilationStaffNameMatch,
) -> list[str]:
    labels: list[str] = []
    if record.source == InvigilationStaffNameMatch.SOURCE_BOTH:
        labels = ["SCHEDULE", "CHART"]
    elif record.source == InvigilationStaffNameMatch.SOURCE_CHART:
        labels = ["CHART"]
    elif _identity_has_schedule_assignment(cycle, identity_key):
        labels = ["SCHEDULE"]

    supplemental = _supplemental_source_labels_for_identity(cycle, identity_key)
    if supplemental and not labels:
        labels = supplemental
    else:
        for label in supplemental:
            if label not in labels:
                labels.append(label)
    return labels or ["SCHEDULE"]


@transaction.atomic
def sync_staff_name_matches_for_cycle(cycle: InvigilationCycle) -> int:
    """Create or refresh cycle-scoped name match rows from assignments and chart staff."""
    aggregates: dict[str, dict] = {}

    assignment_rows = (
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .values("staff_name_raw")
        .annotate(count=Count("id"))
    )
    for row in assignment_rows:
        raw = (row["staff_name_raw"] or "").strip()
        if not raw:
            continue
        key = invigilator_identity_key(raw)
        bucket = aggregates.setdefault(
            key,
            {
                "raw_name": raw,
                "normalized_name": key,
                "sources": set(),
                "mobile_number": "",
                "assignment_count": 0,
            },
        )
        bucket["sources"].add(InvigilationStaffNameMatch.SOURCE_SCHEDULE)
        bucket["assignment_count"] += row["count"]
        if len(raw) > len(bucket["raw_name"]):
            bucket["raw_name"] = raw

    latest_run = _latest_run(cycle)
    if latest_run:
        for chart_row in StaffDutyChartRow.objects.filter(extraction_run=latest_run).exclude(staff_name_raw=""):
            raw = chart_row.staff_name_raw.strip()
            key = invigilator_identity_key(raw)
            bucket = aggregates.setdefault(
                key,
                {
                    "raw_name": raw,
                    "normalized_name": key,
                    "sources": set(),
                    "mobile_number": "",
                    "assignment_count": 0,
                },
            )
            bucket["sources"].add(InvigilationStaffNameMatch.SOURCE_CHART)
            if len(raw) > len(bucket["raw_name"]):
                bucket["raw_name"] = raw
            if chart_row.mobile_number and not bucket["mobile_number"]:
                bucket["mobile_number"] = chart_row.mobile_number

    from apps.exams_invigilation.services.ledger_profile_backfill_services import (
        ledger_sync_metadata_for_cycle,
    )

    for key, ledger_data in ledger_sync_metadata_for_cycle(cycle).items():
        bucket = aggregates.setdefault(
            key,
            {
                "raw_name": ledger_data["raw_name"],
                "normalized_name": key,
                "sources": set(),
                "mobile_number": "",
                "assignment_count": 0,
            },
        )
        if len(ledger_data["raw_name"]) > len(bucket["raw_name"]):
            bucket["raw_name"] = ledger_data["raw_name"]

    created_or_updated = 0
    for key, data in aggregates.items():
        sources = data["sources"]
        if InvigilationStaffNameMatch.SOURCE_SCHEDULE in sources and InvigilationStaffNameMatch.SOURCE_CHART in sources:
            source = InvigilationStaffNameMatch.SOURCE_BOTH
        elif InvigilationStaffNameMatch.SOURCE_CHART in sources:
            source = InvigilationStaffNameMatch.SOURCE_CHART
        else:
            source = InvigilationStaffNameMatch.SOURCE_SCHEDULE

        auto = match_staff_name(data["raw_name"])
        existing = InvigilationStaffNameMatch.objects.filter(cycle=cycle, normalized_name=key).first()
        inferred_profile_id = _resolved_profile_for_identity(cycle, key)
        if existing and _should_preserve_match_row_on_sync(existing):
            _refresh_preserved_match_row(
                existing,
                source=source,
                mobile_number=data["mobile_number"],
                raw_name=data["raw_name"],
                auto_status=auto.status,
            )
            created_or_updated += 1
            continue

        defaults = {
            "raw_name": data["raw_name"],
            "mobile_number": data["mobile_number"],
            "source": source,
            "auto_match_status": auto.status,
            "status": InvigilationStaffNameMatch.STATUS_PENDING,
            "staff_profile_id": auto.profile_id if auto.status == "MATCHED" else None,
        }
        fragment_assessment = assess_invigilator_raw_name(data["raw_name"])
        if fragment_assessment.action == ACTION_QUARANTINE:
            defaults["status"] = InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED
            defaults["remarks"] = (
                f"FRAGMENT_QUARANTINED: {fragment_assessment.reason}; raw preserved."
            )
            defaults["staff_profile_id"] = None
        elif auto.status == "AMBIGUOUS":
            defaults["status"] = InvigilationStaffNameMatch.STATUS_AMBIGUOUS
        elif inferred_profile_id:
            defaults["staff_profile_id"] = inferred_profile_id
            defaults["auto_match_status"] = InvigilationAssignment.MATCH_ALIAS_MATCHED
        InvigilationStaffNameMatch.objects.update_or_create(
            cycle=cycle,
            normalized_name=key,
            defaults=defaults,
        )
        created_or_updated += 1
    refresh_pending_normalized_names(cycle)
    return created_or_updated


def _chart_mobile_conflict(cycle: InvigilationCycle, normalized_name: str) -> bool:
    latest_run = _latest_run(cycle)
    if not latest_run:
        return False
    mobiles: set[str] = set()
    for chart_row in StaffDutyChartRow.objects.filter(extraction_run=latest_run).exclude(staff_name_raw=""):
        key = invigilator_identity_key(chart_row.staff_name_raw)
        if key != normalized_name:
            continue
        digits = _digits_only(chart_row.mobile_number)
        if digits:
            mobiles.add(digits)
    return len(mobiles) > 1


def _high_confidence_candidate(
    record: InvigilationStaffNameMatch,
    candidates: list,
    *,
    threshold: float = BULK_CONFIRM_THRESHOLD,
) -> tuple[bool, str, object | None]:
    if record.status in {
        InvigilationStaffNameMatch.STATUS_CONFIRMED,
        InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
    }:
        return False, "already reviewed", None
    if record.staff_profile_id or staff_alias_services.is_saved_correction_resolved(record):
        return False, "already resolved", None
    if record.status == InvigilationStaffNameMatch.STATUS_AMBIGUOUS or record.auto_match_status == "AMBIGUOUS":
        return False, "ambiguous name", None

    high = [candidate for candidate in candidates if candidate.score >= threshold]
    if len(high) != 1:
        return False, "not exactly one high-confidence candidate", None

    top = high[0]
    if len(candidates) > 1:
        runners_up = [c for c in candidates if c.profile_id != top.profile_id and c.score >= threshold - 0.05]
        if runners_up:
            return False, "competing close candidates", None

    if is_unsafe_token_only_match(record.raw_name, top.name):
        return False, "surname anchor or weak-token-only overlap", None

    return True, "", top


def build_bulk_high_confidence_preview(
    cycle: InvigilationCycle,
    *,
    threshold: float = BULK_CONFIRM_THRESHOLD,
) -> list[BulkHighConfidenceRow]:
    sync_staff_name_matches_for_cycle(cycle)
    preview: list[BulkHighConfidenceRow] = []
    assignment_counts = dict(
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .values("staff_name_raw")
        .annotate(count=Count("id"))
        .values_list("staff_name_raw", "count")
    )
    normalized_assignment_counts: dict[str, int] = {}
    for raw, count in assignment_counts.items():
        key = invigilator_identity_key(raw)
        normalized_assignment_counts[key] = normalized_assignment_counts.get(key, 0) + count

    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle):
        if _chart_mobile_conflict(cycle, record.normalized_name):
            continue
        identity_key = invigilator_identity_key(record.raw_name)
        if _resolved_profile_for_identity(cycle, identity_key):
            continue
        candidates = suggest_staff_candidates(record.raw_name, cycle=cycle, mobile=record.mobile_number, limit=8)
        eligible, reason, top = _high_confidence_candidate(record, candidates, threshold=threshold)
        if not eligible or top is None:
            continue
        sources = (
            ["SCHEDULE", "CHART"]
            if record.source == InvigilationStaffNameMatch.SOURCE_BOTH
            else [record.source]
        )
        preview.append(
            BulkHighConfidenceRow(
                raw_name=record.raw_name,
                normalized_name=record.normalized_name,
                mobile_number=record.mobile_number,
                assignment_count=normalized_assignment_counts.get(
                    invigilator_identity_key(record.raw_name), 0
                ),
                staff_profile_id=top.profile_id,
                staff_profile_name=top.name,
                score=top.score,
                confidence_label=top.confidence_label(),
                reason=top.reason,
                sources=sources,
            )
        )
    return sorted(preview, key=lambda row: row.raw_name.casefold())


def _parser_name_fields(raw_name: str) -> tuple[str, str]:
    assessment = assess_invigilator_raw_name(raw_name)
    if assessment.action == ACTION_CLEAN and assessment.effective_name:
        return assessment.effective_name, raw_name
    return raw_name, ""


def _review_display_fields(
    record: InvigilationStaffNameMatch,
    *,
    cycle: InvigilationCycle,
) -> tuple[bool, str, bool]:
    """Return requires_manual_review, review_display_label, is_suppressed_fragment."""
    if staff_alias_services.is_fragment_quarantined_name(record.raw_name, record=record):
        return False, "Fragment suppressed", True
    if record.status == InvigilationStaffNameMatch.STATUS_CONFIRMED:
        return False, "Confirmed", False
    if staff_alias_services.is_saved_correction_resolved(record):
        return False, staff_alias_services.SAVED_CORRECTION_RESOLVED_LABEL, False
    if record.status == InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED:
        return False, "Left unresolved", False
    if record.status == InvigilationStaffNameMatch.STATUS_AMBIGUOUS:
        return True, "Ambiguous — needs review", False
    if not record.staff_profile_id:
        return True, "Needs review", False
    return True, "Needs review", False


def _build_review_row(
    record: InvigilationStaffNameMatch,
    *,
    cycle: InvigilationCycle,
    variant_map: dict[str, list[str]],
    duty_summaries: dict[str, StaffDutyReviewSummary],
    bulk_eligible_keys: set[str],
    include_suggestions: bool = True,
) -> StaffMatchingReviewRow:
    identity_key = invigilator_identity_key(record.raw_name)
    equivalent_variants = [
        variant
        for variant in variant_map.get(identity_key, [])
        if variant != record.raw_name
    ]
    requires_manual, review_label, is_fragment = _review_display_fields(record, cycle=cycle)
    parser_display, parser_evidence = _parser_name_fields(record.raw_name)
    duty = duty_summaries.get(identity_key, StaffDutyReviewSummary(identity_key=identity_key))

    suggested: list[dict] = []
    if include_suggestions and requires_manual:
        candidates = suggest_staff_candidates(
            record.raw_name,
            cycle=cycle,
            mobile=record.mobile_number,
        )
        high_count = sum(1 for c in candidates if c.score >= BULK_CONFIRM_THRESHOLD)
        suggested = [
            c.to_dict(
                is_only_high_confidence=(
                    high_count == 1
                    and c.score >= BULK_CONFIRM_THRESHOLD
                    and record.normalized_name in bulk_eligible_keys
                )
            )
            for c in candidates
        ]

    profile_name = record.staff_profile.name if record.staff_profile_id else ""
    return StaffMatchingReviewRow(
        raw_name=record.raw_name,
        normalized_name=record.normalized_name,
        sources=(
            _review_display_sources(cycle, identity_key, record)
        ),
        mobile_number=record.mobile_number,
        auto_match_status=record.auto_match_status,
        review_status=record.status,
        staff_profile_id=record.staff_profile_id,
        staff_profile_name=profile_name,
        assignment_count=duty.legacy_assignment_count,
        suggested_candidates=suggested,
        remarks=record.remarks,
        match_record_id=record.pk,
        equivalent_raw_variants=equivalent_variants,
        official_duty_count=duty.official_duty_count,
        duty_codes=duty.duty_codes,
        linked_schedule_duty_count=duty.linked_schedule_duty_count,
        chart_only_standby_count=duty.chart_only_standby_count,
        requires_manual_review=requires_manual,
        review_display_label=review_label,
        parser_display_name=parser_display,
        parser_evidence_raw=parser_evidence,
        is_suppressed_fragment=is_fragment,
    )


def build_staff_matching_review(cycle: InvigilationCycle) -> StaffMatchingReviewResult:
    sync_staff_name_matches_for_cycle(cycle)
    variant_map = equivalent_variant_map(cycle)
    duty_summaries = build_duty_summaries_for_cycle(cycle)
    bulk_eligible_keys = {row.normalized_name for row in build_bulk_high_confidence_preview(cycle)}

    normal_rows: list[StaffMatchingReviewRow] = []
    suppressed_rows: list[StaffMatchingReviewRow] = []

    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle).select_related("staff_profile"):
        row = _build_review_row(
            record,
            cycle=cycle,
            variant_map=variant_map,
            duty_summaries=duty_summaries,
            bulk_eligible_keys=bulk_eligible_keys,
        )
        if row.is_suppressed_fragment:
            suppressed_rows.append(row)
        else:
            normal_rows.append(row)

    sort_key = lambda row: (row.requires_manual_review, row.parser_display_name.casefold())
    return StaffMatchingReviewResult(
        normal_rows=sorted(normal_rows, key=sort_key),
        suppressed_fragment_rows=sorted(suppressed_rows, key=lambda row: row.raw_name.casefold()),
    )


def search_profiles_for_staff_match(
    cycle: InvigilationCycle,
    *,
    query: str,
    limit: int = 20,
) -> list[dict]:
    return [candidate.to_dict() for candidate in search_staff_profiles(query, cycle=cycle, limit=limit)]


def _suggested_profile_ids(cycle: InvigilationCycle, record: InvigilationStaffNameMatch) -> set[int]:
    candidates = suggest_staff_candidates(
        record.raw_name,
        cycle=cycle,
        mobile=record.mobile_number,
    )
    return {candidate.profile_id for candidate in candidates}


def _apply_profile_to_cycle_names(
    cycle: InvigilationCycle,
    *,
    normalized_name: str,
    profile: StaffProfile | None,
    match_status: str,
) -> tuple[int, int]:
    identity_key = normalized_name
    assignment_qs = InvigilationAssignment.objects.filter(cycle=cycle).exclude(staff_name_raw="")
    assignment_updates = 0
    for assignment in assignment_qs:
        key = invigilator_identity_key(assignment.staff_name_raw)
        if key != identity_key:
            continue
        assignment.staff_profile = profile
        assignment.match_status = match_status
        assignment.save(update_fields=["staff_profile", "match_status"])
        assignment_updates += 1

    chart_updates = 0
    latest_run = _latest_run(cycle)
    if latest_run:
        chart_qs = StaffDutyChartRow.objects.filter(extraction_run=latest_run).exclude(staff_name_raw="")
        for chart_row in chart_qs:
            key = invigilator_identity_key(chart_row.staff_name_raw)
            if key != identity_key:
                continue
            chart_row.staff_profile = profile
            chart_row.match_status = match_status
            chart_row.save(update_fields=["staff_profile", "match_status"])
            chart_updates += 1

    from apps.exams_invigilation.services.ledger_persistence_services import (
        update_ledger_staff_profiles_for_identity,
    )

    update_ledger_staff_profiles_for_identity(
        cycle,
        identity_key=identity_key,
        profile_id=profile.pk if profile else None,
    )
    return assignment_updates, chart_updates


def _find_staff_name_match(
    cycle: InvigilationCycle,
    normalized_name: str,
) -> InvigilationStaffNameMatch | None:
    record = InvigilationStaffNameMatch.objects.filter(cycle=cycle, normalized_name=normalized_name).first()
    if record:
        return record
    identity_key = invigilator_identity_key(normalized_name) if normalized_name else ""
    for candidate in InvigilationStaffNameMatch.objects.filter(cycle=cycle):
        if invigilator_identity_key(candidate.raw_name) == identity_key:
            return candidate
    return None


@transaction.atomic
def confirm_staff_name_match(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    normalized_name: str,
    staff_profile_id: int,
    remarks: str = "",
    save_for_future: bool = False,
    alias_source: str | None = None,
    via_profile_search: bool = False,
) -> tuple[bool, str]:
    record = _find_staff_name_match(cycle, normalized_name)
    if not record:
        return False, "Staff name match record was not found."
    profile = StaffProfile.objects.filter(pk=staff_profile_id).select_related("user").first()
    if not profile:
        return False, "Choose a valid staff profile."
    if not profile_matches_cycle_scope(profile, cycle):
        return False, "Selected staff profile is outside this cycle's unit and branch scope."
    if not via_profile_search and is_unsafe_token_only_match(record.raw_name, profile.name):
        return False, (
            "This match shares only common name tokens and the surname anchor does not match the profile. "
            "Use manual review or search for the correct person."
        )

    identity_key = invigilator_identity_key(record.raw_name)

    suggested_ids = _suggested_profile_ids(cycle, record)
    used_profile_search = via_profile_search or staff_profile_id not in suggested_ids

    record.staff_profile = profile
    record.status = InvigilationStaffNameMatch.STATUS_CONFIRMED
    record.confirmed_by = user
    record.confirmed_at = timezone.now()
    if remarks:
        record.remarks = remarks.strip()
    record.save()

    equivalent_records = equivalent_pending_records(
        cycle,
        identity_key=identity_key,
        exclude_record_id=record.pk,
    )
    equivalent_raw_names: list[str] = []
    for equivalent in equivalent_records:
        if (
            equivalent.status == InvigilationStaffNameMatch.STATUS_CONFIRMED
            and equivalent.staff_profile_id
            and equivalent.staff_profile_id != profile.pk
        ):
            continue
        equivalent.staff_profile = profile
        equivalent.status = InvigilationStaffNameMatch.STATUS_CONFIRMED
        equivalent.confirmed_by = user
        equivalent.confirmed_at = timezone.now()
        if remarks:
            equivalent.remarks = remarks.strip()
        if equivalent.normalized_name != identity_key:
            equivalent.normalized_name = identity_key
        equivalent.save()
        equivalent_raw_names.append(equivalent.raw_name)

    if record.normalized_name != identity_key:
        if not InvigilationStaffNameMatch.objects.filter(
            cycle=cycle,
            normalized_name=identity_key,
        ).exclude(pk=record.pk).exists():
            record.normalized_name = identity_key
            record.save(update_fields=["normalized_name"])

    assignment_updates, chart_updates = _apply_profile_to_cycle_names(
        cycle,
        normalized_name=identity_key,
        profile=profile,
        match_status=InvigilationAssignment.MATCH_CONFIRMED,
    )
    aliases_created = 0
    if save_for_future:
        for raw_variant in collect_raw_variants_for_identity(cycle, identity_key):
            staff_alias_services.create_or_update_alias(
                user=user,
                cycle=cycle,
                raw_name=raw_variant,
                staff_profile=profile,
                source=alias_source or InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
                mobile_number=record.mobile_number,
                notes=remarks or record.remarks,
            )
            aliases_created += 1
    audit_action = (
        "INVIGILATION_MANUAL_PROFILE_SEARCH_MATCH_CONFIRMED"
        if used_profile_search
        else "INVIGILATION_STAFF_MATCH_CONFIRMED"
    )
    log_invigilation(
        user,
        audit_action,
        "InvigilationStaffNameMatch",
        record.pk,
        before={"raw_name": record.raw_name, "normalized_name": normalized_name},
        after={
            "staff_profile_id": profile.pk,
            "staff_profile_name": profile.name,
            "assignment_updates": assignment_updates,
            "chart_row_updates": chart_updates,
            "via_profile_search": used_profile_search,
        },
    )
    if equivalent_raw_names:
        log_invigilation(
            user,
            "INVIGILATION_STAFF_EQUIVALENT_VARIANT_MATCH_APPLIED",
            "InvigilationCycle",
            cycle.pk,
            after={
                "cycle_id": cycle.pk,
                "confirmed_raw_name": record.raw_name,
                "equivalent_raw_names": equivalent_raw_names,
                "staff_profile_id": profile.pk,
                "staff_profile_name": profile.name,
                "assignment_updates": assignment_updates,
                "chart_row_updates": chart_updates,
                "aliases_created": aliases_created if save_for_future else 0,
            },
        )
    return True, ""


@transaction.atomic
def leave_staff_name_unresolved(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    normalized_name: str,
    remarks: str,
) -> tuple[bool, str]:
    if not (remarks or "").strip():
        return False, "Add a short remark when leaving a name unresolved."
    record = InvigilationStaffNameMatch.objects.filter(cycle=cycle, normalized_name=normalized_name).first()
    if not record:
        return False, "Staff name match record was not found."

    record.status = InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED
    record.staff_profile = None
    record.confirmed_by = user
    record.confirmed_at = timezone.now()
    record.remarks = remarks.strip()
    record.save()

    log_invigilation(
        user,
        "INVIGILATION_STAFF_MATCH_LEFT_UNRESOLVED",
        "InvigilationStaffNameMatch",
        record.pk,
        after={"raw_name": record.raw_name, "remarks": record.remarks},
    )
    return True, ""


def _operational_unmatched_assignment_count(cycle: InvigilationCycle) -> int:
    """Unmatched assignments that still require Head attention (excludes cancelled fragments)."""
    match_by_key: dict[str, InvigilationStaffNameMatch] = {}
    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle).only(
        "normalized_name",
        "raw_name",
        "status",
        "remarks",
    ):
        for key in {record.normalized_name, invigilator_identity_key(record.raw_name)}:
            if key:
                match_by_key[key] = record

    count = 0
    assignment_qs = (
        InvigilationAssignment.objects.filter(cycle=cycle, staff_profile__isnull=True)
        .exclude(staff_name_raw="")
        .exclude(status=InvigilationAssignment.STATUS_CANCELLED)
    )
    for assignment in assignment_qs.only("staff_name_raw"):
        raw = assignment.staff_name_raw
        key = invigilator_identity_key(raw)
        record = match_by_key.get(key)
        if staff_alias_services.is_fragment_quarantined_name(raw, record=record):
            continue
        count += 1
    return count


def compute_publish_readiness(cycle: InvigilationCycle) -> PublishReadiness:
    latest_run = _latest_run(cycle)
    reconciliation = (latest_run.reconciliation_summary_json if latest_run else {}) or {}
    readiness = PublishReadiness(
        blocking_issue_count=latest_run.blocking_issue_count if latest_run else 0,
        special_session_count=int((reconciliation.get("special_sessions") or {}).get("special_session_duties_added", 0)),
        merge_fragments_count=int((reconciliation.get("duty_merge") or {}).get("fragments_merged", 0)),
    )

    sync_staff_name_matches_for_cycle(cycle)
    match_qs = InvigilationStaffNameMatch.objects.filter(cycle=cycle)
    identity_summary = _compute_staff_identity_readiness(cycle)
    readiness.unique_raw_names_count = len({invigilator_identity_key(raw) for raw in collect_all_raw_names(cycle)})
    readiness.bulk_confirmed_count = match_qs.filter(
        status=InvigilationStaffNameMatch.STATUS_CONFIRMED,
        remarks__icontains="Bulk high-confidence",
    ).count()
    readiness.confirmed_manual_count = (
        match_qs.filter(status=InvigilationStaffNameMatch.STATUS_CONFIRMED).count()
        - readiness.bulk_confirmed_count
    )
    readiness.auto_matched_count = InvigilationAssignment.objects.filter(
        cycle=cycle,
        match_status=InvigilationAssignment.MATCH_MATCHED,
    ).count()
    readiness.alias_matched_count = InvigilationAssignment.objects.filter(
        cycle=cycle,
        match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
    ).count()
    readiness.aliases_applied_to_cycle_count = (
        InvigilationAssignment.objects.filter(
            cycle=cycle,
            match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
        )
        .values("staff_name_raw")
        .distinct()
        .count()
    )
    readiness.aliases_available_count = InvigilationStaffNameAlias.objects.filter(
        unit=cycle.unit,
        branch=cycle.branch,
        status=InvigilationStaffNameAlias.STATUS_ACTIVE,
    ).count()
    readiness.bulk_ready_count = len(build_bulk_high_confidence_preview(cycle))
    readiness.conflicted_alias_count = InvigilationStaffNameAlias.objects.filter(
        unit=cycle.unit,
        branch=cycle.branch,
        status=InvigilationStaffNameAlias.STATUS_CONFLICTED,
    ).count()
    readiness.left_unresolved_count = match_qs.filter(status=InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED).count()
    readiness.ambiguous_count = match_qs.filter(
        Q(status=InvigilationStaffNameMatch.STATUS_AMBIGUOUS)
        | Q(auto_match_status=InvigilationAssignment.MATCH_AMBIGUOUS, status=InvigilationStaffNameMatch.STATUS_PENDING)
    ).count()
    readiness.pending_review_count = identity_summary.new_or_unresolved_count
    readiness.remaining_unresolved_count = identity_summary.remaining_unresolved_count

    unmatched_assignments = (
        InvigilationAssignment.objects.filter(cycle=cycle, staff_profile__isnull=True)
        .exclude(staff_name_raw="")
        .exclude(status=InvigilationAssignment.STATUS_CANCELLED)
        .count()
    )
    readiness.unmatched_count = unmatched_assignments

    readiness.technically_publishable = bool(
        latest_run
        and latest_run.status == PdfExtractionRun.STATUS_COMPLETED
        and readiness.blocking_issue_count == 0
    )
    readiness.staff_ready = (
        identity_summary.new_or_unresolved_count == 0 and readiness.unmatched_count == 0
    )

    if readiness.blocking_issue_count > 0:
        readiness.readiness_label = "Blocked — resolve parser issues"
    elif identity_summary.new_or_unresolved_count > 0:
        readiness.readiness_label = "Needs staff matching review"
    elif readiness.unmatched_count > 0:
        readiness.readiness_label = "Publishable with staff warnings"
    elif readiness.technically_publishable:
        readiness.readiness_label = "Ready to publish"
    else:
        readiness.readiness_label = "Run extraction first"

    if readiness.unmatched_count > 0:
        readiness.publish_warning = (
            "Some staff names are not linked to user profiles. These staff may not see duties "
            "under My Invigilation Duties until matching is resolved."
        )

    readiness.fragments_suppressed_count = identity_summary.fragments_suppressed_count
    readiness.staff_recognized_count = identity_summary.staff_recognized_count
    readiness.new_or_unresolved_count = identity_summary.new_or_unresolved_count
    readiness.conflicted_corrections_count = readiness.conflicted_alias_count

    operational_unmatched_count = _operational_unmatched_assignment_count(cycle)

    ledger_profile_blocking_count = 0
    if latest_run and latest_run.status == PdfExtractionRun.STATUS_COMPLETED:
        from apps.exams_invigilation.services.ledger_profile_backfill_services import (
            backfill_ledger_staff_profiles_for_cycle,
            counting_unresolved_ledger_entries_needing_review,
        )

        backfill_result = backfill_ledger_staff_profiles_for_cycle(cycle)
        readiness.ledger_profiles_backfilled_count = backfill_result.updated
        if backfill_result.updated:
            sync_staff_name_matches_for_cycle(cycle)
            identity_summary = _compute_staff_identity_readiness(cycle)
            readiness.fragments_suppressed_count = identity_summary.fragments_suppressed_count
            readiness.staff_recognized_count = identity_summary.staff_recognized_count
            readiness.new_or_unresolved_count = identity_summary.new_or_unresolved_count
            readiness.pending_review_count = identity_summary.new_or_unresolved_count
            readiness.remaining_unresolved_count = identity_summary.remaining_unresolved_count
        ledger_profile_blocking_count = counting_unresolved_ledger_entries_needing_review(cycle)
        readiness.parsed_duties_needing_profile_count = ledger_profile_blocking_count

    if readiness.blocking_issue_count > 0:
        readiness.operational_readiness_label = "Blocked — resolve parser issues"
    elif ledger_profile_blocking_count > 0:
        readiness.operational_readiness_label = "Needs duty profile review"
        duty_profile_warning = (
            "Some parsed duties are not linked to staff profiles. "
            "These duties may not appear in My Invigilation Duties until resolved."
        )
        if readiness.publish_warning:
            readiness.publish_warning = f"{readiness.publish_warning} {duty_profile_warning}"
        else:
            readiness.publish_warning = duty_profile_warning
    elif identity_summary.new_or_unresolved_count > 0 or operational_unmatched_count > 0:
        readiness.operational_readiness_label = "Needs review"
    elif not latest_run or latest_run.status != PdfExtractionRun.STATUS_COMPLETED:
        readiness.operational_readiness_label = "Run extraction first"
    elif not cycle.extraction_confirmed_at:
        readiness.operational_readiness_label = "Ready to confirm extraction"
    elif readiness.technically_publishable:
        readiness.operational_readiness_label = "Ready to publish"
    else:
        readiness.operational_readiness_label = "Needs review"

    from apps.exams_invigilation.services.staff_duty_ledger_services import ledger_readiness_warnings

    readiness.ledger_warnings = ledger_readiness_warnings(cycle)
    for warning in readiness.ledger_warnings:
        if readiness.publish_warning:
            readiness.publish_warning = f"{readiness.publish_warning} {warning}"
        else:
            readiness.publish_warning = warning

    return readiness


@transaction.atomic
def bulk_confirm_staff_matches(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    normalized_names: list[str],
    threshold: float = BULK_CONFIRM_THRESHOLD,
    save_aliases: bool = False,
    save_alias_names: list[str] | None = None,
) -> BulkConfirmResult:
    """Confirm only selected names that still pass high-confidence safety rules."""
    result = BulkConfirmResult()
    preview_by_key = {row.normalized_name: row for row in build_bulk_high_confidence_preview(cycle, threshold=threshold)}
    selected = {name.strip() for name in normalized_names if name.strip()}

    for normalized_name in sorted(selected):
        preview_row = preview_by_key.get(normalized_name)
        if not preview_row:
            result.skipped_count += 1
            result.skipped.append({"normalized_name": normalized_name, "reason": "not eligible for bulk confirm"})
            continue
        ok, message = confirm_staff_name_match(
            user=user,
            cycle=cycle,
            normalized_name=normalized_name,
            staff_profile_id=preview_row.staff_profile_id,
            remarks="Bulk high-confidence confirmation",
            save_for_future=save_aliases
            and (not save_alias_names or normalized_name in set(save_alias_names)),
            alias_source=InvigilationStaffNameAlias.SOURCE_BULK_CONFIRMATION,
        )
        if not ok:
            result.skipped_count += 1
            result.skipped.append({"normalized_name": normalized_name, "reason": message})
            continue
        result.confirmed_count += 1
        result.confirmed_names.append(preview_row.raw_name)

    if result.confirmed_count:
        log_invigilation(
            user,
            "INVIGILATION_STAFF_MATCH_BULK_CONFIRMED",
            "InvigilationCycle",
            cycle.pk,
            after={
                "threshold": threshold,
                "confirmed_count": result.confirmed_count,
                "skipped_count": result.skipped_count,
                "raw_names": result.confirmed_names[:50],
                "raw_names_truncated": len(result.confirmed_names) > 50,
            },
        )
    return result


def unmatched_assignment_count(cycle: InvigilationCycle) -> int:
    return (
        InvigilationAssignment.objects.filter(cycle=cycle, staff_profile__isnull=True)
        .exclude(staff_name_raw="")
        .count()
    )


@transaction.atomic
def correct_incorrect_staff_match(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    raw_name: str,
    remarks: str = "",
    disable_wrong_aliases: bool = True,
) -> StaffMatchCorrectionResult:
    """Revert a wrong confirmed match for one raw PDF name and disable bad aliases."""
    normalized = normalize_invigilator_name(raw_name) or raw_name.strip().casefold()
    record = (
        InvigilationStaffNameMatch.objects.filter(cycle=cycle, normalized_name=normalized)
        .select_related("staff_profile")
        .first()
    )
    if not record:
        record = InvigilationStaffNameMatch.objects.filter(cycle=cycle, raw_name=raw_name).select_related("staff_profile").first()
    if not record:
        return StaffMatchCorrectionResult(success=False, message="Staff name match record was not found.")

    old_profile = record.staff_profile
    if record.status != InvigilationStaffNameMatch.STATUS_CONFIRMED or not old_profile:
        return StaffMatchCorrectionResult(
            success=False,
            message="Match is not in a confirmed state with a linked profile.",
            match_id=record.pk,
            raw_name=record.raw_name,
        )

    old_profile_id = old_profile.pk
    old_profile_name = old_profile.name
    correction_remarks = (remarks or INCORRECT_ALIAS_DISABLE_NOTE).strip()

    record.status = InvigilationStaffNameMatch.STATUS_PENDING
    record.staff_profile = None
    record.confirmed_by = None
    record.confirmed_at = None
    record.remarks = correction_remarks
    record.save()

    assignment_updates, chart_updates = _apply_profile_to_cycle_names(
        cycle,
        normalized_name=record.normalized_name,
        profile=None,
        match_status=InvigilationAssignment.MATCH_UNMATCHED,
    )

    aliases_disabled = 0
    if disable_wrong_aliases:
        alias_qs = InvigilationStaffNameAlias.objects.filter(
            normalized_name=record.normalized_name,
            unit=cycle.unit,
            branch=cycle.branch,
            staff_profile_id=old_profile_id,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        for alias in alias_qs:
            alias.status = InvigilationStaffNameAlias.STATUS_CONFLICTED
            alias.notes = correction_remarks
            alias.save(update_fields=["status", "notes"])
            aliases_disabled += 1

    log_invigilation(
        user,
        "INVIGILATION_STAFF_MATCH_CORRECTED",
        "InvigilationStaffNameMatch",
        record.pk,
        before={
            "cycle_id": cycle.pk,
            "raw_name": record.raw_name,
            "normalized_name": record.normalized_name,
            "old_staff_profile_id": old_profile_id,
            "old_staff_profile_name": old_profile_name,
            "old_status": InvigilationStaffNameMatch.STATUS_CONFIRMED,
        },
        after={
            "cycle_id": cycle.pk,
            "raw_name": record.raw_name,
            "new_status": record.status,
            "aliases_disabled": aliases_disabled,
            "assignment_updates": assignment_updates,
            "chart_row_updates": chart_updates,
            "remarks": correction_remarks,
        },
    )

    return StaffMatchCorrectionResult(
        success=True,
        message="",
        match_id=record.pk,
        raw_name=record.raw_name,
        old_profile_id=old_profile_id,
        old_profile_name=old_profile_name,
        new_status=record.status,
        aliases_disabled=aliases_disabled,
        assignment_updates=assignment_updates,
        chart_updates=chart_updates,
    )
