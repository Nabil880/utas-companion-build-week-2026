"""
Section contribution sync and coordinator review helpers (Phase CGA-2B).
"""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import User
from django.utils import timezone

from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry, FinalResultsSectionContribution
from apps.final_results.section_access import (
    get_cdp_section_lecturer_assignments,
    get_user_cga_allowed_sections,
    normalize_section_label,
    offering_requires_section_contributions,
    user_may_manage_offering,
)


@dataclass(frozen=True)
class SyncSectionContributionsResult:
    created: int = 0
    existing: int = 0
    lecturer_mismatches: int = 0


@dataclass(frozen=True)
class SectionSubmitReadinessResult:
    ready: bool
    blockers: list[str]
    required_count: int
    confirmed_count: int


def _section_contribution_submit_blocker(contribution: FinalResultsSectionContribution) -> str:
    section = contribution.section_label
    status = contribution.status
    if status == FinalResultsSectionContribution.STATUS_DRAFT:
        return f"Section {section} is awaiting lecturer submission."
    if status == FinalResultsSectionContribution.STATUS_SUBMITTED:
        return f"Section {section} has been submitted and is awaiting coordinator confirmation."
    if status == FinalResultsSectionContribution.STATUS_RETURNED:
        return f"Section {section} was returned to lecturer."
    return f"Section {section} is not confirmed."


def offering_sections_ready_for_coordinator_submit(offering: FinalResultsOffering) -> SectionSubmitReadinessResult:
    """
    True when every required section contribution is CONFIRMED_BY_COORDINATOR.
    When section workflow is not required, returns ready with no blockers.
    """
    if not offering_requires_section_contributions(offering):
        return SectionSubmitReadinessResult(
            ready=True,
            blockers=[],
            required_count=0,
            confirmed_count=0,
        )

    sync_section_contributions(offering)
    contributions = list(get_section_contributions_for_offering(offering))
    required_count = len(contributions)
    if required_count == 0:
        return SectionSubmitReadinessResult(
            ready=False,
            blockers=["Section confirmation required before submission."],
            required_count=0,
            confirmed_count=0,
        )

    blockers: list[str] = []
    confirmed_count = 0
    for contribution in contributions:
        if contribution.status == FinalResultsSectionContribution.STATUS_CONFIRMED:
            confirmed_count += 1
        else:
            blockers.append(_section_contribution_submit_blocker(contribution))

    return SectionSubmitReadinessResult(
        ready=not blockers,
        blockers=blockers,
        required_count=required_count,
        confirmed_count=confirmed_count,
    )


def user_may_submit_offering_for_approval(user, offering: FinalResultsOffering) -> bool:
    """
    Authority to submit the consolidated CGA package for approval.

    Course coordinator (or superuser). Section lecturers and non-coordinator creators
    on source-CDP offerings cannot submit.
    """
    from apps.final_results.section_access import user_is_course_coordinator
    from apps.final_results.services import approval_package_locked

    if not user or not getattr(user, "is_authenticated", False):
        return False
    if approval_package_locked(offering):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return user_is_course_coordinator(user, offering)


def user_may_submit_offering_to_ac(user, offering: FinalResultsOffering) -> bool:
    """Compatibility alias for coordinator approval submission."""
    return user_may_submit_offering_for_approval(user, offering)


def sync_section_contributions(offering: FinalResultsOffering) -> SyncSectionContributionsResult:
    """
    Ensure contribution rows exist for CDP-assigned non-coordinator section lecturers.

    Preserves existing status, notes, and timestamps. Lecturer on existing rows is kept when
    it differs from the current CDP assignment (increment lecturer_mismatches).
    """
    if not offering_requires_section_contributions(offering):
        return SyncSectionContributionsResult()

    cdp = offering.source_cdp
    if cdp is None:
        from apps.cdp_builder.models import CDPDocument

        cdp = CDPDocument.objects.filter(pk=offering.source_cdp_id).first()
    if not cdp:
        return SyncSectionContributionsResult()

    assignments = get_cdp_section_lecturer_assignments(cdp)
    if not assignments:
        return SyncSectionContributionsResult()

    created = 0
    existing = 0
    lecturer_mismatches = 0

    for section_label, lecturer in assignments.items():
        contribution, was_created = FinalResultsSectionContribution.objects.get_or_create(
            offering=offering,
            section_label=section_label,
            defaults={
                "lecturer": lecturer,
                "status": FinalResultsSectionContribution.STATUS_DRAFT,
            },
        )
        if was_created:
            created += 1
            continue
        existing += 1
        if contribution.lecturer_id != lecturer.id:
            lecturer_mismatches += 1

    return SyncSectionContributionsResult(
        created=created,
        existing=existing,
        lecturer_mismatches=lecturer_mismatches,
    )


def get_section_contributions_for_offering(offering: FinalResultsOffering):
    return (
        FinalResultsSectionContribution.objects.filter(offering=offering)
        .select_related("lecturer", "reviewed_by")
        .order_by("section_label", "id")
    )


def get_section_contribution(offering: FinalResultsOffering, section) -> FinalResultsSectionContribution | None:
    label = normalize_section_label(section)
    if not label:
        return None
    return FinalResultsSectionContribution.objects.filter(offering=offering, section_label=label).first()


def get_section_contribution_for_user_section(
    user,
    offering: FinalResultsOffering,
    section,
) -> FinalResultsSectionContribution | None:
    contribution = get_section_contribution(offering, section)
    if not contribution or not user or contribution.lecturer_id != user.id:
        return None
    return contribution


def section_contribution_editable_by_lecturer(contribution: FinalResultsSectionContribution) -> bool:
    return contribution.status in {
        FinalResultsSectionContribution.STATUS_DRAFT,
        FinalResultsSectionContribution.STATUS_RETURNED,
    }


def _section_contribution_blocks_lecturer_marks(
    user,
    offering: FinalResultsOffering,
    section_label: str,
) -> bool:
    """True when a section lecturer's contribution status prevents mark edits."""
    allowed = get_user_cga_allowed_sections(user, offering)
    if allowed is None:
        return False
    if section_label not in allowed:
        return False
    contribution = get_section_contribution(offering, section_label)
    if not contribution or contribution.lecturer_id != user.id:
        return False
    return not section_contribution_editable_by_lecturer(contribution)


def user_may_edit_marks_for_roster_entry(
    user,
    offering: FinalResultsOffering,
    roster_entry: FinalResultsRosterEntry,
    *,
    via_lab_task: bool = False,
) -> bool:
    """
    Marks edit permission including section contribution locks.

    Lab task assignees receive offering-wide edit access (via_lab_task=True).
    """
    from apps.final_results.section_access import user_may_enter_marks_for_roster_entry

    if via_lab_task:
        return True
    if not user_may_enter_marks_for_roster_entry(user, offering, roster_entry):
        return False
    section = normalize_section_label(roster_entry.section_number)
    if not section:
        return get_user_cga_allowed_sections(user, offering) is None
    if _section_contribution_blocks_lecturer_marks(user, offering, section):
        return False
    return True


def user_may_access_marks_entry(user, offering: FinalResultsOffering, task=None) -> bool:
    """Gate for theory/lab marks entry pages."""
    from apps.final_results.services import user_may_edit_lab_marks_via_task, user_may_mutate_offering

    if user_may_mutate_offering(user, offering):
        return True
    if user_may_manage_offering(user, offering):
        return True
    if task is not None and user_may_edit_lab_marks_via_task(user, offering, task):
        return True
    allowed = get_user_cga_allowed_sections(user, offering)
    return bool(allowed)


def user_may_submit_section_to_coordinator(user, offering: FinalResultsOffering, section) -> bool:
    from apps.final_results.services import approval_package_locked

    if approval_package_locked(offering):
        return False
    contribution = get_section_contribution_for_user_section(user, offering, section)
    if not contribution:
        return False
    return section_contribution_editable_by_lecturer(contribution)


def user_may_review_section_contribution(user, offering: FinalResultsOffering, section) -> bool:
    from apps.final_results.services import approval_package_locked

    if approval_package_locked(offering):
        return False
    if not user_may_manage_offering(user, offering):
        return False
    return get_section_contribution(offering, section) is not None


def offering_section_status_summary(offering: FinalResultsOffering) -> dict:
    contributions = list(get_section_contributions_for_offering(offering))
    counts = {
        FinalResultsSectionContribution.STATUS_DRAFT: 0,
        FinalResultsSectionContribution.STATUS_SUBMITTED: 0,
        FinalResultsSectionContribution.STATUS_RETURNED: 0,
        FinalResultsSectionContribution.STATUS_CONFIRMED: 0,
    }
    for row in contributions:
        counts[row.status] = counts.get(row.status, 0) + 1
    return {
        "total": len(contributions),
        "draft": counts[FinalResultsSectionContribution.STATUS_DRAFT],
        "submitted": counts[FinalResultsSectionContribution.STATUS_SUBMITTED],
        "returned": counts[FinalResultsSectionContribution.STATUS_RETURNED],
        "confirmed": counts[FinalResultsSectionContribution.STATUS_CONFIRMED],
        "contributions": contributions,
    }


def submit_section_to_coordinator(*, contribution: FinalResultsSectionContribution) -> FinalResultsSectionContribution:
    if not section_contribution_editable_by_lecturer(contribution):
        raise ValueError("This section cannot be submitted in its current status.")
    contribution.status = FinalResultsSectionContribution.STATUS_SUBMITTED
    contribution.submitted_at = timezone.now()
    contribution.save(update_fields=["status", "submitted_at", "updated_at"])
    return contribution


def confirm_section_contribution(
    *,
    contribution: FinalResultsSectionContribution,
    reviewer: User,
    note: str = "",
) -> FinalResultsSectionContribution:
    if contribution.status == FinalResultsSectionContribution.STATUS_CONFIRMED:
        raise ValueError("This section is already confirmed.")
    contribution.status = FinalResultsSectionContribution.STATUS_CONFIRMED
    contribution.reviewed_by = reviewer
    contribution.reviewed_at = timezone.now()
    if note.strip():
        contribution.coordinator_notes = note.strip()
    contribution.save(
        update_fields=["status", "reviewed_by", "reviewed_at", "coordinator_notes", "updated_at"]
    )
    return contribution


def return_section_contribution(
    *,
    contribution: FinalResultsSectionContribution,
    reviewer: User,
    note: str,
) -> FinalResultsSectionContribution:
    if not (note or "").strip():
        raise ValueError("Return note is required.")
    contribution.status = FinalResultsSectionContribution.STATUS_RETURNED
    contribution.reviewed_by = reviewer
    contribution.reviewed_at = timezone.now()
    contribution.coordinator_notes = note.strip()
    contribution.save(
        update_fields=["status", "reviewed_by", "reviewed_at", "coordinator_notes", "updated_at"]
    )
    return contribution
