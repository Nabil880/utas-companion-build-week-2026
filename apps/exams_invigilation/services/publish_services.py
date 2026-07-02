from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.services.fragment_assignment_services import (
    suppress_fragment_draft_assignments_for_cycle,
)
from apps.exams_invigilation.models import InvigilationAssignment, InvigilationCycle, PdfExtractionRun


@transaction.atomic
def publish_cycle(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    staff_warning_count: int = 0,
) -> tuple[bool, str]:
    if cycle.status in {
        InvigilationCycle.STATUS_PUBLISHED,
        InvigilationCycle.STATUS_LOCKED,
        InvigilationCycle.STATUS_ARCHIVED,
    }:
        return False, "This cycle is already published or closed."

    latest: PdfExtractionRun | None = cycle.extraction_runs.order_by("-run_number").first()
    if not latest or latest.status != PdfExtractionRun.STATUS_COMPLETED:
        return False, "Run extraction and review the schedule before publishing."
    if latest.blocking_issue_count > 0:
        return False, "Resolve all blocking extraction issues before publishing."
    if not cycle.extraction_confirmed_at:
        return False, "Confirm the extraction review before publishing."

    suppress_fragment_draft_assignments_for_cycle(cycle=cycle, actor=user, audit=True)

    activated = InvigilationAssignment.objects.filter(
        cycle=cycle,
        status=InvigilationAssignment.STATUS_DRAFT,
    ).update(status=InvigilationAssignment.STATUS_ACTIVE)

    if activated == 0:
        return False, "No invigilation assignments are available to publish."

    cycle.status = InvigilationCycle.STATUS_PUBLISHED
    cycle.published_by = user
    cycle.published_at = timezone.now()
    cycle.save(update_fields=["status", "published_by", "published_at", "updated_at"])

    log_invigilation(
        user,
        "INVIGILATION_CYCLE_PUBLISHED_WITH_STAFF_WARNINGS" if staff_warning_count else "INVIGILATION_CYCLE_PUBLISHED",
        "InvigilationCycle",
        cycle.pk,
        after={
            "active_assignments": activated,
            "extraction_run_id": latest.pk,
            "unmatched_staff_assignments": staff_warning_count,
        },
    )
    return True, ""
