"""COURSE-WORKSPACE-H2C-A-B — Course Delivery Follow-up views (cf03)."""

from __future__ import annotations

from datetime import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.accounts.role_policy import has_staff_profile
from apps.course_workspace.course_delivery_followup_services import (
    FollowupError,
    MISSING_PRACTICAL_TOPICS_MESSAGE,
    build_cdp_topic_choices,
    create_or_get_followup,
    derive_sections_for_staff,
    get_followup_for_staff,
    get_schedule,
    period_due_date,
    save_followup_entries,
    set_week1_start_date,
    submit_followup,
    topic_source_for_staff_on_offering,
    user_can_edit_followup,
    user_can_set_week1,
    user_can_view_followup,
)
from apps.course_workspace.models import (
    CourseDeliveryFollowup,
    CourseOffering,
)
from apps.course_workspace.qa_compliance_display import find_approved_cdp_for_offering
from apps.course_workspace.role_display import (
    get_course_display_code_for_role,
    primary_role_for_staff_on_offering,
)
from apps.course_workspace.scoping import user_is_assigned_to_offering
from apps.course_workspace.services import user_can_view_course_offering


@login_required
@require_http_methods(["GET", "POST"])
def course_delivery_followup_setup(request, offering_id):
    """PC / HoU / superuser sets the Week 1 start date for a course offering."""
    offering = get_object_or_404(
        CourseOffering.objects.select_related("course", "term"), pk=offering_id
    )
    if not user_can_set_week1(request.user, offering):
        messages.error(request, "You cannot set the follow-up start date for this course.")
        return redirect("course_workspace:semester_qa_compliance")

    schedule = get_schedule(offering)
    if request.method == "POST":
        raw = (request.POST.get("week1_start_date") or "").strip()
        parsed = None
        if raw:
            try:
                parsed = datetime.strptime(raw, "%Y-%m-%d").date()
            except ValueError:
                parsed = None
        if parsed is None:
            messages.error(request, "Enter a valid Week 1 start date (YYYY-MM-DD).")
        else:
            try:
                set_week1_start_date(request.user, offering, parsed)
                messages.success(request, "Week 1 start date saved.")
                return redirect("course_workspace:semester_qa_compliance")
            except FollowupError as exc:
                messages.error(request, str(exc))

    return render(
        request,
        "course_workspace/followup_week1_setup.html",
        {
            "offering": offering,
            "schedule": schedule,
        },
    )


def _entries_by_section(followup: CourseDeliveryFollowup):
    sections = list(followup.sections.all())
    entries = list(followup.entries.select_related("section").all())
    grouped = []
    for section in sections:
        rows = [e for e in entries if e.section_id == section.pk]
        rows.sort(key=lambda e: e.period_no)
        grouped.append({"section": section, "entries": rows})
    return grouped


@login_required
@require_http_methods(["GET", "POST"])
def course_delivery_followup(request, offering_id):
    """Assigned staff record actual topic delivery against the approved CDP plan."""
    offering = get_object_or_404(
        CourseOffering.objects.select_related("course", "term"), pk=offering_id
    )
    if not user_can_view_course_offering(request.user, offering):
        messages.error(request, "You do not have access to this course.")
        return redirect("course_workspace:semester_qa_compliance")

    profile = request.user.staff_profile if has_staff_profile(request.user) else None
    is_assigned = user_is_assigned_to_offering(request.user, offering)

    approved_cdp = find_approved_cdp_for_offering(offering)
    sections, section_source = (
        derive_sections_for_staff(offering, profile) if profile else ([], "")
    )

    # Blockers that prevent initializing a follow-up record.
    if approved_cdp is None:
        return render(
            request,
            "course_workspace/followup_detail.html",
            {
                "offering": offering,
                "blocker": "Requires approved CDP.",
                "blocker_detail": (
                    "A follow-up cannot start until this course has an approved CDP."
                ),
            },
        )
    if is_assigned and not sections:
        return render(
            request,
            "course_workspace/followup_detail.html",
            {
                "offering": offering,
                "blocker": "Handled sections are not available yet.",
                "blocker_detail": "Complete the Staff Timetable first.",
            },
        )

    followup = get_followup_for_staff(offering, profile) if profile else None
    if followup is None and is_assigned:
        try:
            followup, _created = create_or_get_followup(request.user, offering, profile)
        except FollowupError as exc:
            return render(
                request,
                "course_workspace/followup_detail.html",
                {"offering": offering, "blocker": str(exc), "blocker_detail": ""},
            )

    if followup is None or not user_can_view_followup(request.user, followup):
        messages.error(request, "You do not have access to this follow-up.")
        return redirect("course_workspace:semester_qa_compliance")

    can_edit = user_can_edit_followup(request.user, followup)

    if request.method == "POST":
        if not can_edit:
            messages.error(request, "You cannot edit this follow-up.")
            return redirect("course_workspace:course_delivery_followup", offering.pk)
        action = request.POST.get("action")
        updates: dict[int, dict] = {}
        for entry in followup.entries.all():
            keys = request.POST.getlist(f"topic_{entry.pk}")
            delay = request.POST.get(f"delay_{entry.pk}", "")
            updates[entry.pk] = {"topic_keys": keys, "delay_reason": delay}
        try:
            save_followup_entries(request.user, followup, updates)
            if action == "submit":
                submit_followup(request.user, followup)
                messages.success(request, "Course Delivery Follow-up submitted.")
            else:
                messages.success(request, "Follow-up progress saved.")
            return redirect("course_workspace:course_delivery_followup", offering.pk)
        except FollowupError as exc:
            messages.error(request, str(exc))

    schedule = get_schedule(offering)
    topic_source = topic_source_for_staff_on_offering(offering, profile)
    topic_choices = build_cdp_topic_choices(approved_cdp, source=topic_source)
    practical_topics_missing = (
        topic_source == "practical" and not topic_choices
    )
    role_key = primary_role_for_staff_on_offering(offering, profile)
    course_display_code = get_course_display_code_for_role(
        offering.course.code if offering.course_id else "",
        role_key,
    )
    grouped = _entries_by_section(followup)
    if schedule is not None:
        for group in grouped:
            for entry in group["entries"]:
                entry.due_date = period_due_date(schedule.week1_start_date, entry.week_no)

    return render(
        request,
        "course_workspace/followup_detail.html",
        {
            "offering": offering,
            "course_display_code": course_display_code,
            "followup": followup,
            "grouped_sections": grouped,
            "topic_choices": topic_choices,
            "topic_source": topic_source,
            "practical_topics_missing": practical_topics_missing,
            "practical_topics_message": MISSING_PRACTICAL_TOPICS_MESSAGE,
            "section_source": section_source,
            "schedule": schedule,
            "can_edit": can_edit,
            "is_submitted": followup.status
            in (
                CourseDeliveryFollowup.Status.SUBMITTED,
                CourseDeliveryFollowup.Status.COMPLETED,
            ),
        },
    )
