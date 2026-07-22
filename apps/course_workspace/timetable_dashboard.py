"""Dashboard My Tasks signals for Staff Semester Timetable reviews."""

from __future__ import annotations

from apps.accounts.display import get_staff_display_name
from apps.course_workspace.models import StaffSemesterTimetable
from apps.course_workspace.timetable_constants import STATUS_SUBMITTED


def staff_timetable_review_dashboard_items(user):
    """
    Submitted staff timetables awaiting this user's review (domain signal; no workflow Task).

    Visibility is assignee-scoped via ``submitted_to`` — unrelated or cross-branch PCs
    who are not the assigned reviewer do not see the item.
    """
    rows = []
    if not user or not getattr(user, "is_authenticated", False):
        return rows

    qs = (
        StaffSemesterTimetable.objects.filter(
            status=STATUS_SUBMITTED,
            submitted_to_id=user.pk,
        )
        .select_related("staff_profile", "staff_profile__user", "term", "submitted_to")
        .order_by("-submitted_at", "-updated_at")[:50]
    )
    for tt in qs:
        submitter_user = None
        if tt.staff_profile_id:
            submitter_user = getattr(tt.staff_profile, "user", None)
        submitter_name = get_staff_display_name(submitter_user)
        if not submitter_name and tt.staff_profile_id:
            submitter_name = (tt.staff_profile.name or "").strip()
        ts = tt.submitted_at or tt.updated_at
        rows.append(
            (
                ts,
                {
                    "type": "staff_timetable_review",
                    "timetable": tt,
                    "submitter_name": submitter_name,
                },
            )
        )
    return rows
