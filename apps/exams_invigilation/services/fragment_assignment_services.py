"""Suppress fragment-quarantined invigilation assignments so they cannot publish."""

from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction

from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameMatch,
)
from apps.exams_invigilation.parser.staff_name_fragment_guard import (
    ACTION_QUARANTINE,
    assess_invigilator_raw_name,
)
from apps.exams_invigilation.services.staff_alias_services import is_fragment_quarantined_name
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key


@dataclass
class FragmentRawSuppression:
    raw_name: str
    identity_key: str
    assignment_ids: list[int] = field(default_factory=list)
    assignments_cancelled: int = 0
    match_rows_updated: int = 0


@dataclass
class FragmentAssignmentSuppressionResult:
    fragments: list[FragmentRawSuppression] = field(default_factory=list)
    assignments_cancelled: int = 0
    match_rows_updated: int = 0

    @property
    def assignment_ids(self) -> list[int]:
        ids: list[int] = []
        for fragment in self.fragments:
            ids.extend(fragment.assignment_ids)
        return ids


def _fragment_remarks(raw_name: str) -> str:
    assessment = assess_invigilator_raw_name(raw_name)
    if assessment.action == ACTION_QUARANTINE:
        return f"FRAGMENT_QUARANTINED: {assessment.reason}; raw preserved."
    return "FRAGMENT_QUARANTINED: parser fragment; raw preserved."


def _draft_fragment_raw_names(cycle: InvigilationCycle) -> list[str]:
    raw_names: set[str] = set()
    for raw in (
        InvigilationAssignment.objects.filter(
            cycle=cycle,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        .exclude(staff_name_raw="")
        .values_list("staff_name_raw", flat=True)
    ):
        cleaned = (raw or "").strip()
        if cleaned and is_fragment_quarantined_name(cleaned):
            raw_names.add(cleaned)
    return sorted(raw_names, key=str.casefold)


@transaction.atomic
def suppress_fragment_draft_assignments_for_cycle(
    *,
    cycle: InvigilationCycle,
    actor: AbstractBaseUser | None = None,
    raw_names: list[str] | None = None,
    dry_run: bool = False,
    audit: bool = True,
) -> FragmentAssignmentSuppressionResult:
    """Cancel DRAFT assignments for fragment-quarantined raw names."""
    targets = raw_names if raw_names is not None else _draft_fragment_raw_names(cycle)
    result = FragmentAssignmentSuppressionResult()

    for raw_name in targets:
        cleaned = (raw_name or "").strip()
        if not cleaned or not is_fragment_quarantined_name(cleaned):
            continue

        identity_key = invigilator_identity_key(cleaned)
        fragment_result = FragmentRawSuppression(raw_name=cleaned, identity_key=identity_key)
        draft_ids = list(
            InvigilationAssignment.objects.filter(
                cycle=cycle,
                staff_name_raw=cleaned,
                status=InvigilationAssignment.STATUS_DRAFT,
            ).values_list("pk", flat=True)
        )
        fragment_result.assignment_ids = draft_ids
        fragment_result.assignments_cancelled = len(draft_ids)

        if dry_run:
            result.fragments.append(fragment_result)
            result.assignments_cancelled += fragment_result.assignments_cancelled
            continue

        remarks = _fragment_remarks(cleaned)
        for match in InvigilationStaffNameMatch.objects.filter(cycle=cycle):
            if invigilator_identity_key(match.raw_name) != identity_key:
                continue
            if match.status == InvigilationStaffNameMatch.STATUS_CONFIRMED:
                continue
            changed_fields: list[str] = []
            if match.status != InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED:
                match.status = InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED
                changed_fields.append("status")
            if match.staff_profile_id is not None:
                match.staff_profile = None
                changed_fields.append("staff_profile")
            if match.remarks != remarks:
                match.remarks = remarks
                changed_fields.append("remarks")
            if changed_fields:
                match.save(update_fields=changed_fields)
                fragment_result.match_rows_updated += 1

        cancelled = InvigilationAssignment.objects.filter(
            cycle=cycle,
            staff_name_raw=cleaned,
            status=InvigilationAssignment.STATUS_DRAFT,
        ).update(
            status=InvigilationAssignment.STATUS_CANCELLED,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
        )
        fragment_result.assignments_cancelled = cancelled
        result.assignments_cancelled += cancelled
        result.match_rows_updated += fragment_result.match_rows_updated
        result.fragments.append(fragment_result)

        if actor and audit and cancelled:
            log_invigilation(
                actor,
                "INVIGILATION_FRAGMENT_ASSIGNMENT_SUPPRESSED",
                "InvigilationCycle",
                cycle.pk,
                after={
                    "raw_name": cleaned,
                    "identity_key": identity_key,
                    "assignment_ids": draft_ids,
                    "assignments_cancelled": cancelled,
                    "match_rows_updated": fragment_result.match_rows_updated,
                    "match_status": InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
                },
            )

    return result
