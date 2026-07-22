"""COURSE-WORKSPACE-H2C-A-B — Dashboard My Tasks signals for Course Delivery Follow-up.

Two dynamic (no persisted Task) signals:

- PC / HoU: set the Week 1 start date when it is missing.
- Assigned staff: update the follow-up when a due period has passed and entries
  are not yet submitted.

These are calculated on demand; no background jobs and no page-view audit.
"""

from __future__ import annotations

from django.utils import timezone

from apps.accounts.role_policy import has_staff_profile
from apps.course_workspace.course_delivery_followup_services import (
    derive_sections_for_staff,
    followup_is_complete,
    get_followup_for_staff,
    get_schedule,
    period_due_date,
    user_can_set_week1,
)
from apps.course_workspace.models import CourseOffering
from apps.course_workspace.qa_compliance_display import find_approved_cdp_for_offering
from apps.course_workspace.scoping import (
    filter_offerings_for_manage_scope,
    resolve_workspace_manage_scope,
)


def _current_term():
    from apps.course_workspace.services import resolve_current_term_result

    term, _err = resolve_current_term_result()
    return term


def followup_week1_setup_dashboard_items(user):
    """Offerings in the user's manage scope missing a Week 1 follow-up start date."""
    rows = []
    if not user or not getattr(user, "is_authenticated", False):
        return rows
    scope = resolve_workspace_manage_scope(user)
    if scope.scope_type == "NONE":
        return rows
    term = _current_term()
    if term is None:
        return rows
    base = CourseOffering.objects.filter(
        term=term, status=CourseOffering.Status.ACTIVE
    ).select_related("course", "term")
    offerings = filter_offerings_for_manage_scope(base, scope).select_related(
        "course", "term"
    )
    for offering in offerings[:50]:
        if not user_can_set_week1(user, offering):
            continue
        if get_schedule(offering) is not None:
            continue
        if find_approved_cdp_for_offering(offering) is None:
            continue
        rows.append(
            (
                offering.created_at,
                {
                    "type": "course_delivery_followup_week1",
                    "offering": offering,
                },
            )
        )
    return rows


def followup_staff_due_dashboard_items(user):
    """Assigned staff follow-ups with a due, not-yet-submitted period."""
    rows = []
    if not user or not getattr(user, "is_authenticated", False):
        return rows
    if not has_staff_profile(user):
        return rows
    term = _current_term()
    if term is None:
        return rows
    profile = user.staff_profile
    today = timezone.localdate()

    offerings = (
        CourseOffering.objects.filter(
            term=term,
            status=CourseOffering.Status.ACTIVE,
            staff_assignments__staff_profile=profile,
            staff_assignments__is_active=True,
        )
        .select_related("course", "term")
        .distinct()
    )
    for offering in offerings[:50]:
        schedule = get_schedule(offering)
        if schedule is None:
            continue
        followup = get_followup_for_staff(offering, profile)
        if followup_is_complete(followup):
            continue
        if find_approved_cdp_for_offering(offering) is None:
            continue
        sections, _label = derive_sections_for_staff(offering, profile)
        if not sections:
            continue
        # Any due period whose entries are not submitted → actionable.
        due = False
        if followup is None:
            # No record yet but a period is already due.
            from apps.course_workspace.course_delivery_followup_constants import (
                FOLLOWUP_PERIODS,
            )

            due = any(
                period_due_date(schedule.week1_start_date, p.week_no) <= today
                for p in FOLLOWUP_PERIODS
            )
        else:
            for entry in followup.entries.all():
                if entry.status == "SUBMITTED":
                    continue
                if period_due_date(schedule.week1_start_date, entry.week_no) <= today:
                    due = True
                    break
        if not due:
            continue
        rows.append(
            (
                schedule.set_at or schedule.updated_at,
                {
                    "type": "course_delivery_followup_due",
                    "offering": offering,
                },
            )
        )
    return rows
