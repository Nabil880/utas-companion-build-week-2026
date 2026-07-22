"""COURSE-WORKSPACE-H2C-B1 — Course Review & Reports views."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.course_workspace.qa_review_permissions import can_access_course_review_reports
from apps.course_workspace.qa_review_services import (
    CourseReviewError,
    build_course_review_reports_page,
    build_results_to_verify_page,
    build_verification_detail_context,
    queue_course_review_verification,
    remove_course_review_verification,
    save_attendance_verification,
    save_full_evidence_verification,
)


def _deny():
    return HttpResponseForbidden(
        "You do not have permission to access Course Review & Reports."
    )


@login_required
@require_http_methods(["GET"])
def course_review_reports(request):
    if not can_access_course_review_reports(request.user):
        return _deny()
    page = build_course_review_reports_page(request.user)
    return render(
        request,
        "course_workspace/course_review_reports.html",
        {"page": page},
    )


@login_required
@require_http_methods(["GET"])
def course_review_reports_verify_queue(request):
    if not can_access_course_review_reports(request.user):
        return _deny()
    page = build_results_to_verify_page(request.user)
    return render(
        request,
        "course_workspace/course_review_verify_queue.html",
        {"page": page},
    )


@login_required
@require_POST
def course_review_reports_add_to_verify(request):
    if not can_access_course_review_reports(request.user):
        return _deny()
    try:
        offering_id = int(request.POST.get("course_offering_id") or 0)
        staff_id = int(request.POST.get("staff_profile_id") or 0)
    except (TypeError, ValueError):
        messages.error(request, "Invalid verification queue request.")
        return redirect("course_workspace:course_review_reports")
    try:
        _entry, created = queue_course_review_verification(
            request.user,
            course_offering_id=offering_id,
            staff_profile_id=staff_id,
        )
    except CourseReviewError as exc:
        messages.error(request, str(exc))
        return redirect("course_workspace:course_review_reports")
    if created:
        messages.success(request, "Result queued for verification.")
    else:
        messages.info(request, "This result is already queued for verification.")
    return redirect("course_workspace:course_review_reports_verify_queue")


@login_required
@require_POST
def course_review_reports_remove_from_verify(request):
    if not can_access_course_review_reports(request.user):
        return _deny()
    try:
        entry_id = int(request.POST.get("entry_id") or 0)
    except (TypeError, ValueError):
        messages.error(request, "Invalid verification entry.")
        return redirect("course_workspace:course_review_reports_verify_queue")
    try:
        remove_course_review_verification(request.user, entry_id=entry_id)
    except CourseReviewError as exc:
        messages.error(request, str(exc))
        return redirect("course_workspace:course_review_reports_verify_queue")
    messages.success(request, "Removed from verification list.")
    return redirect("course_workspace:course_review_reports_verify_queue")


@login_required
@require_http_methods(["GET", "POST"])
def course_review_reports_verification_detail(request, entry_id: int):
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            if action == "confirm":
                # Backward-compatible H2C-B2 attendance-only confirmation.
                save_attendance_verification(
                    request.user,
                    entry_id=entry_id,
                    data=request.POST,
                    confirm=True,
                )
            else:
                save_full_evidence_verification(
                    request.user,
                    entry_id=entry_id,
                    data=request.POST,
                    confirm_final=action == "confirm_final",
                )
        except CourseReviewError as exc:
            messages.error(request, str(exc))
        else:
            if action == "confirm":
                messages.success(request, "Attendance QA verification confirmed.")
            elif action == "confirm_final":
                messages.success(request, "Final QA result confirmed.")
            else:
                messages.success(request, "Evidence QA review draft saved.")
            return redirect(
                "course_workspace:course_review_reports_verification_detail",
                entry_id=entry_id,
            )
    try:
        ctx = build_verification_detail_context(request.user, entry_id)
    except CourseReviewError:
        return _deny()
    return render(
        request,
        "course_workspace/course_review_verification_detail.html",
        ctx,
    )
