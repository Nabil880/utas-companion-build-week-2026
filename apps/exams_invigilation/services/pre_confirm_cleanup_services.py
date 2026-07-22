"""Pre-confirm extraction cleanup for invigilation cycles (INVIG-1U)."""

from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.accounts.committee_reconciliation import _profiles_for_name
from apps.accounts.models import StaffProfile
from apps.accounts.staff_org import CANONICAL_ENGINEERING_DEPT
from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
)
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from apps.exams_invigilation.staff_profile_reconciliation import (
    TeamsStaffEntry,
    _create_user_and_profile,
    _default_lecturer_role,
    _find_profile_by_email,
)

DEMO_CLEANUP_RAW_NAME = "Mr. Demo Korian Vela Alphara"
DEMO_CLEANUP_CANONICAL_EMAIL = "demo.cleanup@example.com"
DEMO_CLEANUP_DISPLAY_NAME = "Demo Korian Vela Alphara"
DEMO_CLEANUP_UNIT = "Mechanical & Chemical Engineering"
DEMO_CLEANUP_BRANCH = "Muscat"
DEMO_CLEANUP_DESIGNATION = "Lecturer"
DEMO_CLEANUP_EXTENSION = "6000"
DEMO_CLEANUP_ALIAS_NOTES = "Teams-verified mapping provided by Head during first-cycle calibration."

DEMO_FRAGMENT_RAW_NAME = "DemoFragment"
DEMO_FRAGMENT_FRAGMENT_REMARK = "FRAGMENT_QUARANTINED: single-token surname fragment"


@dataclass
class DemoCleanupResolutionResult:
    profile_id: int | None = None
    profile_created: bool = False
    match_confirmed: bool = False
    assignments_updated: int = 0
    alias_created: bool = False
    alias_updated: bool = False
    old_conflicted_alias_id: int | None = None
    old_conflicted_profile_id: int | None = None
    old_conflicted_profile_name: str = ""


@dataclass
class FragmentSuppressionResult:
    raw_name: str = ""
    match_status: str = ""
    assignments_cancelled: int = 0
    assignment_ids: list[int] = field(default_factory=list)


@dataclass
class PreConfirmCleanupReport:
    cycle_id: int
    cycle_title: str = ""
    demo_cleanup: DemoCleanupResolutionResult = field(default_factory=DemoCleanupResolutionResult)
    demo_fragment: FragmentSuppressionResult = field(default_factory=FragmentSuppressionResult)


def _find_demo_cleanup_profile() -> StaffProfile | None:
    profile = _find_profile_by_email(DEMO_CLEANUP_CANONICAL_EMAIL)
    if profile:
        return profile
    by_name = _profiles_for_name(DEMO_CLEANUP_DISPLAY_NAME, DEMO_CLEANUP_CANONICAL_EMAIL)
    if len(by_name) == 1:
        return by_name[0]
    return None


def _conflicted_demo_cleanup_alias(cycle: InvigilationCycle) -> InvigilationStaffNameAlias | None:
    identity_key = invigilator_identity_key(DEMO_CLEANUP_RAW_NAME)
    return (
        InvigilationStaffNameAlias.objects.filter(
            normalized_name=identity_key,
            unit=cycle.unit or "",
            branch=cycle.branch or "",
            status=InvigilationStaffNameAlias.STATUS_CONFLICTED,
        )
        .select_related("staff_profile")
        .first()
    )


def _create_demo_cleanup_profile() -> StaffProfile:
    entry = TeamsStaffEntry(
        full_name=DEMO_CLEANUP_DISPLAY_NAME,
        email=DEMO_CLEANUP_CANONICAL_EMAIL,
        chat_id=DEMO_CLEANUP_CANONICAL_EMAIL,
        job_title=DEMO_CLEANUP_DESIGNATION,
        department_path="Engineering Department / Mechanical",
        department=CANONICAL_ENGINEERING_DEPT,
        unit=DEMO_CLEANUP_UNIT,
        branch=DEMO_CLEANUP_BRANCH,
        work_phone=DEMO_CLEANUP_EXTENSION,
        source_block=0,
    )
    _, profile = _create_user_and_profile(entry)
    return profile


@transaction.atomic
def resolve_demo_cleanup_teams_verified_profile(
    *,
    cycle: InvigilationCycle,
    actor: AbstractBaseUser | None,
    dry_run: bool = True,
) -> DemoCleanupResolutionResult:
    """Link the fictional source label to its Teams-verified demo profile."""
    from apps.exams_invigilation.services import staff_alias_services

    result = DemoCleanupResolutionResult()
    conflicted = _conflicted_demo_cleanup_alias(cycle)
    if conflicted:
        result.old_conflicted_alias_id = conflicted.pk
        result.old_conflicted_profile_id = conflicted.staff_profile_id
        result.old_conflicted_profile_name = conflicted.staff_profile.name if conflicted.staff_profile else ""

    draft_assignment_ids = list(
        InvigilationAssignment.objects.filter(
            cycle=cycle,
            staff_name_raw=DEMO_CLEANUP_RAW_NAME,
            status=InvigilationAssignment.STATUS_DRAFT,
        ).values_list("pk", flat=True)
    )
    result.assignments_updated = len(draft_assignment_ids)

    profile = _find_demo_cleanup_profile()
    if not profile:
        if dry_run:
            return result
        profile = _create_demo_cleanup_profile()
        result.profile_created = True

    result.profile_id = profile.pk

    if dry_run:
        existing_active = InvigilationStaffNameAlias.objects.filter(
            normalized_name=invigilator_identity_key(DEMO_CLEANUP_RAW_NAME),
            unit=cycle.unit or "",
            branch=cycle.branch or "",
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
            staff_profile=profile,
        ).exists()
        result.alias_created = not existing_active
        result.alias_updated = existing_active
        result.match_confirmed = True
        return result

    identity_key = invigilator_identity_key(DEMO_CLEANUP_RAW_NAME)
    match = InvigilationStaffNameMatch.objects.filter(
        cycle=cycle,
        normalized_name=identity_key,
    ).first()
    if not match:
        match = InvigilationStaffNameMatch.objects.filter(
            cycle=cycle,
            raw_name=DEMO_CLEANUP_RAW_NAME,
        ).first()
    if match:
        match.raw_name = DEMO_CLEANUP_RAW_NAME
        match.staff_profile = profile
        match.status = InvigilationStaffNameMatch.STATUS_CONFIRMED
        match.confirmed_by = actor
        match.confirmed_at = timezone.now()
        match.remarks = DEMO_CLEANUP_ALIAS_NOTES
        match.save()
        result.match_confirmed = True

    updated = InvigilationAssignment.objects.filter(
        cycle=cycle,
        staff_name_raw=DEMO_CLEANUP_RAW_NAME,
    ).update(
        staff_profile=profile,
        match_status=InvigilationAssignment.MATCH_CONFIRMED,
    )
    result.assignments_updated = updated

    before_alias = InvigilationStaffNameAlias.objects.filter(
        normalized_name=identity_key,
        unit=cycle.unit or "",
        branch=cycle.branch or "",
        status=InvigilationStaffNameAlias.STATUS_ACTIVE,
    ).first()
    alias = staff_alias_services.create_or_update_alias(
        user=actor,
        cycle=cycle,
        raw_name=DEMO_CLEANUP_RAW_NAME,
        staff_profile=profile,
        source=InvigilationStaffNameAlias.SOURCE_IMPORTED,
        notes=DEMO_CLEANUP_ALIAS_NOTES,
    )
    result.alias_created = not before_alias
    result.alias_updated = bool(before_alias)

    if actor:
        log_invigilation(
            actor,
            "INVIGILATION_DEMO_CLEANUP_TEAMS_VERIFIED_PROFILE_RESOLVED",
            "InvigilationCycle",
            cycle.pk,
            after={
                "raw_name": DEMO_CLEANUP_RAW_NAME,
                "teams_display_name": DEMO_CLEANUP_DISPLAY_NAME,
                "teams_email": DEMO_CLEANUP_CANONICAL_EMAIL,
                "profile_id": profile.pk,
                "profile_name": profile.name,
                "profile_created": result.profile_created,
                "assignments_updated": result.assignments_updated,
                "alias_id": alias.pk,
                "alias_created": result.alias_created,
                "alias_updated": result.alias_updated,
                "old_conflicted_alias_id": result.old_conflicted_alias_id,
                "old_conflicted_profile_id": result.old_conflicted_profile_id,
                "old_conflicted_profile_name": result.old_conflicted_profile_name,
            },
        )

    return result


@transaction.atomic
def suppress_fragment_assignments(
    *,
    cycle: InvigilationCycle,
    actor: AbstractBaseUser | None,
    raw_name: str = DEMO_FRAGMENT_RAW_NAME,
    dry_run: bool = True,
) -> FragmentSuppressionResult:
    """Cancel fragment DRAFT assignments so they cannot activate on publish."""
    from apps.exams_invigilation.services.fragment_assignment_services import (
        suppress_fragment_draft_assignments_for_cycle,
    )

    suppression = suppress_fragment_draft_assignments_for_cycle(
        cycle=cycle,
        actor=actor,
        raw_names=[raw_name],
        dry_run=dry_run,
        audit=not dry_run,
    )
    fragment = suppression.fragments[0] if suppression.fragments else None
    result = FragmentSuppressionResult(raw_name=raw_name)
    if fragment:
        result.assignment_ids = fragment.assignment_ids
        result.assignments_cancelled = fragment.assignments_cancelled
        result.match_status = InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED
    elif dry_run:
        draft_ids = list(
            InvigilationAssignment.objects.filter(
                cycle=cycle,
                staff_name_raw=raw_name,
                status=InvigilationAssignment.STATUS_DRAFT,
            ).values_list("pk", flat=True)
        )
        result.assignment_ids = draft_ids
        result.assignments_cancelled = len(draft_ids)
        result.match_status = InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED
    return result


@transaction.atomic
def run_pre_confirm_cleanup(
    *,
    cycle: InvigilationCycle,
    actor: AbstractBaseUser | None,
    dry_run: bool = True,
) -> PreConfirmCleanupReport:
    report = PreConfirmCleanupReport(
        cycle_id=cycle.pk,
        cycle_title=cycle.display_title,
    )
    report.demo_cleanup = resolve_demo_cleanup_teams_verified_profile(
        cycle=cycle,
        actor=actor,
        dry_run=dry_run,
    )
    report.demo_fragment = suppress_fragment_assignments(
        cycle=cycle,
        actor=actor,
        dry_run=dry_run,
    )
    return report
