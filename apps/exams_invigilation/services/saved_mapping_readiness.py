"""Diagnostic helpers for saved staff-name correction readiness after extraction."""

from __future__ import annotations

from dataclasses import dataclass, field

from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
)
from apps.exams_invigilation.services import staff_alias_services, staff_matching_review_services
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from apps.exams_invigilation.services.staff_name_variants import collect_all_raw_names


@dataclass
class SavedMappingExtractionDiagnostic:
    cycle_id: int
    cycle_title: str
    unique_raw_identities: int = 0
    resolved_by_saved_correction: int = 0
    resolved_by_parse_time: int = 0
    resolved_manual_or_bulk: int = 0
    real_unresolved_identities: int = 0
    suppressed_fragments: int = 0
    conflicted_inactive_corrections: int = 0
    assignments_with_profile: int = 0
    assignments_without_profile_active: int = 0
    stale_unresolved_match_rows: int = 0
    correction_applied_match_not_updated: int = 0
    operational_readiness_label: str = ""
    staff_recognized_count: int = 0
    new_or_unresolved_count: int = 0
    remaining_unresolved_count: int = 0
    bulk_ready_count: int = 0
    notes: list[str] = field(default_factory=list)


def build_saved_mapping_extraction_diagnostic(cycle: InvigilationCycle) -> SavedMappingExtractionDiagnostic:
    readiness = staff_matching_review_services.compute_publish_readiness(cycle)
    identity_keys = {invigilator_identity_key(raw) for raw in collect_all_raw_names(cycle)}
    match_by_key: dict[str, InvigilationStaffNameMatch] = {}
    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle):
        key = invigilator_identity_key(record.raw_name)
        existing = match_by_key.get(key)
        if not existing or (record.staff_profile_id and not existing.staff_profile_id):
            match_by_key[key] = record

    diagnostic = SavedMappingExtractionDiagnostic(
        cycle_id=cycle.pk,
        cycle_title=cycle.display_title,
        unique_raw_identities=len(identity_keys),
        suppressed_fragments=readiness.fragments_suppressed_count,
        conflicted_inactive_corrections=readiness.conflicted_corrections_count,
        operational_readiness_label=readiness.operational_readiness_label,
        staff_recognized_count=readiness.staff_recognized_count,
        new_or_unresolved_count=readiness.new_or_unresolved_count,
        remaining_unresolved_count=readiness.remaining_unresolved_count,
        bulk_ready_count=readiness.bulk_ready_count,
    )

    for identity_key in identity_keys:
        if staff_matching_review_services._identity_is_suppressed_fragment(
            cycle, identity_key, match_by_key=match_by_key
        ):
            continue
        profile_id = staff_matching_review_services._resolved_profile_for_identity(cycle, identity_key)
        if not profile_id:
            diagnostic.real_unresolved_identities += 1
            continue
        record = match_by_key.get(identity_key)
        if record and record.status == InvigilationStaffNameMatch.STATUS_CONFIRMED:
            if record.remarks and "Bulk high-confidence" in record.remarks:
                diagnostic.resolved_manual_or_bulk += 1
            else:
                diagnostic.resolved_manual_or_bulk += 1
        elif record and record.auto_match_status == InvigilationAssignment.MATCH_ALIAS_MATCHED:
            diagnostic.resolved_by_saved_correction += 1
        elif record and record.auto_match_status == InvigilationAssignment.MATCH_MATCHED:
            diagnostic.resolved_by_parse_time += 1
        else:
            has_alias_assignment = InvigilationAssignment.objects.filter(
                cycle=cycle,
                match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
                staff_profile_id=profile_id,
            ).exclude(staff_name_raw="").filter(
                staff_name_raw__in=[
                    raw
                    for raw in collect_all_raw_names(cycle)
                    if invigilator_identity_key(raw) == identity_key
                ]
            ).exists()
            if has_alias_assignment:
                diagnostic.resolved_by_saved_correction += 1
            else:
                diagnostic.resolved_by_parse_time += 1

    diagnostic.assignments_with_profile = (
        InvigilationAssignment.objects.filter(cycle=cycle, staff_profile__isnull=False)
        .exclude(staff_name_raw="")
        .exclude(status=InvigilationAssignment.STATUS_CANCELLED)
        .count()
    )
    diagnostic.assignments_without_profile_active = (
        InvigilationAssignment.objects.filter(cycle=cycle, staff_profile__isnull=True)
        .exclude(staff_name_raw="")
        .exclude(status=InvigilationAssignment.STATUS_CANCELLED)
        .count()
    )

    for assignment in (
        InvigilationAssignment.objects.filter(
            cycle=cycle,
            match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
            staff_profile__isnull=False,
        )
        .exclude(staff_name_raw="")
        .only("staff_name_raw", "staff_profile_id")
    ):
        key = invigilator_identity_key(assignment.staff_name_raw)
        record = match_by_key.get(key)
        if not record or not record.staff_profile_id:
            diagnostic.correction_applied_match_not_updated += 1
        elif record.status in {
            InvigilationStaffNameMatch.STATUS_PENDING,
            InvigilationStaffNameMatch.STATUS_AMBIGUOUS,
        } and not staff_alias_services.is_saved_correction_resolved(record):
            diagnostic.stale_unresolved_match_rows += 1

    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle, staff_profile__isnull=True):
        if record.status not in {
            InvigilationStaffNameMatch.STATUS_PENDING,
            InvigilationStaffNameMatch.STATUS_AMBIGUOUS,
        }:
            continue
        key = invigilator_identity_key(record.raw_name)
        if staff_matching_review_services._resolved_profile_for_identity(cycle, key):
            diagnostic.stale_unresolved_match_rows += 1

    diagnostic.conflicted_inactive_corrections = InvigilationStaffNameAlias.objects.filter(
        unit=cycle.unit,
        branch=cycle.branch,
        status=InvigilationStaffNameAlias.STATUS_CONFLICTED,
    ).count()

    return diagnostic
