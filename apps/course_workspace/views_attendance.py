"""COURSE-WORKSPACE-H2C-A-D — Attendance staff self-assessment save view (cf04–cf08)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_http_methods

from apps.accounts.role_policy import has_staff_profile
from apps.course_workspace.attendance_self_assessment_services import (
    AttendanceSelfAssessmentError,
    get_or_create_attendance_self_assessment,
    update_attendance_self_assessment,
)
from apps.course_workspace.course_file_audit_constants import ATTENDANCE_ITEM_FIELDS
from apps.course_workspace.course_file_audit_services import resolve_audited_staff_profile
from apps.course_workspace.models import CourseOffering
from apps.course_workspace.scoping import user_is_assigned_to_offering
from apps.course_workspace.services import user_can_view_course_offering


@login_required
@require_http_methods(["POST"])
def attendance_self_assessment_save(request, offering_id):
    offering = get_object_or_404(
        CourseOffering.objects.select_related("course", "term"), pk=offering_id
    )
    if not user_can_view_course_offering(request.user, offering):
        messages.error(request, "You do not have access to this course.")
        return redirect("course_workspace:semester_qa_compliance")

    # Assigned staff self-assess for themselves; managers fall back to coordinator.
    if has_staff_profile(request.user) and user_is_assigned_to_offering(
        request.user, offering
    ):
        profile = request.user.staff_profile
    else:
        profile = resolve_audited_staff_profile(offering)
        if profile is None and has_staff_profile(request.user):
            profile = request.user.staff_profile

    try:
        assessment, _ = get_or_create_attendance_self_assessment(
            request.user, offering, profile
        )
        values = {
            field: request.POST.get(field, "")
            for field in ATTENDANCE_ITEM_FIELDS.values()
        }
        if "remarks" in request.POST:
            values["remarks"] = request.POST.get("remarks", "")
        update_attendance_self_assessment(request.user, assessment, values)
        messages.success(request, "Attendance self-assessment saved.")
    except AttendanceSelfAssessmentError as exc:
        messages.error(request, str(exc))
    return redirect("course_workspace:semester_qa_compliance")
