"""Views for Course Workspace (My Courses + PC assignment + H1F archive)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.accounts.models import StaffProfile
from apps.catalog.models import Course
from apps.course_workspace.archive_services import (
    ARCHIVED_SCOPE_MESSAGE,
    PENDING_ARCHIVE_MESSAGE,
    approve_archive_request,
    create_archive_request,
    get_archive_status_for_scope,
    list_active_offerings_for_archive_scope,
    list_archive_requests_for_reviewer,
    resolve_pc_archive_scope,
    return_archive_request,
    term_scope_is_archived,
    user_can_list_archive_reviews,
    user_can_request_archive,
    user_can_review_archive,
)
from apps.course_workspace.display import split_my_courses_current_and_archives
from apps.course_workspace.qa_compliance_display import (
    build_semester_qa_compliance_page,
    user_has_current_term_assignments,
)
from apps.course_workspace.qa_review_permissions import (
    user_can_see_course_review_reports_button,
)
from apps.course_workspace.models import (
    CourseOffering,
    CourseStaffAssignment,
    CourseTermArchiveRequest,
)
from apps.course_workspace.scoping import resolve_workspace_manage_scope
from apps.course_workspace.services import (
    CURRENT_TERM_NOT_CONFIGURED,
    change_course_coordinator,
    create_or_get_course_offering,
    deactivate_course_staff_assignment,
    list_assignable_courses_for_user,
    list_assignable_staff_for_user,
    list_managed_active_coordinator_assignments,
    resolve_current_term_result,
    user_can_assign_course_coordinators,
    user_can_manage_course_offering,
)


def _course_choice_dicts(user):
    rows = []
    for course in list_assignable_courses_for_user(user).order_by("code"):
        spec = (course.specialization or "").strip() or "—"
        rows.append(
            {
                "id": str(course.pk),
                "label": f"{course.code} — {course.title} ({spec})",
            }
        )
    return rows


def _staff_choice_dicts(user):
    rows = []
    for profile in list_assignable_staff_for_user(user):
        spec = (profile.specialization or "").strip() or "—"
        rows.append(
            {
                "id": str(profile.pk),
                "label": f"{profile.name} ({spec})",
            }
        )
    return rows


def _my_courses_archive_context(user):
    term, _err = resolve_current_term_result()
    can_request = user_can_request_archive(user)
    archive_request = None
    scope = resolve_workspace_manage_scope(user)
    if can_request and term and scope.scope_type == "UNIT" and scope.branch and scope.unit:
        archive_request = get_archive_status_for_scope(
            term=term, branch=scope.branch, unit=scope.unit
        )
    elif can_request and term and getattr(user, "is_superuser", False):
        try:
            pc_scope = resolve_pc_archive_scope(user, term=term)
            archive_request = get_archive_status_for_scope(
                term=pc_scope.term, branch=pc_scope.branch, unit=pc_scope.unit
            )
        except (PermissionDenied, ValidationError):
            archive_request = None
    return {
        "can_request_archive": can_request and term is not None,
        "current_term": term,
        "archive_request": archive_request,
        "can_review_archives": user_can_list_archive_reviews(user),
        "pending_archive_message": PENDING_ARCHIVE_MESSAGE,
        "archived_scope_message": ARCHIVED_SCOPE_MESSAGE,
    }


@login_required
def my_courses(request):
    """Staff-facing My Courses hub (assignment list + module navigation)."""
    current_sections, archive_sections = split_my_courses_current_and_archives(
        request.user
    )
    ctx = {
        "current_sections": current_sections,
        "archive_sections": archive_sections,
        "term_sections": current_sections + archive_sections,
        "has_assigned_courses": bool(current_sections or archive_sections),
        "can_assign_course_coordinators": user_can_assign_course_coordinators(
            request.user
        ),
        "can_access_course_review_reports": user_can_see_course_review_reports_button(
            request.user
        ),
        "show_semester_qa_compliance": user_has_current_term_assignments(request.user)
        or bool(current_sections),
    }
    ctx.update(_my_courses_archive_context(request.user))
    # Show QA entry whenever a current term is resolved (even with zero courses).
    if ctx.get("current_term") is not None:
        ctx["show_semester_qa_compliance"] = True
    return render(request, "course_workspace/my_courses.html", ctx)


@login_required
def semester_qa_compliance(request):
    """H2A/H2B-C: staff-semester timetable card + course file evidence rows."""
    page = build_semester_qa_compliance_page(request.user)
    return render(
        request,
        "course_workspace/semester_qa_compliance.html",
        {
            "page": page,
            "term": page.term,
            "term_error": page.term_error,
            "course_cards": page.course_cards,
            "timetable_status": page.timetable_status,
            "timetable_helper": page.timetable_helper,
            "timetable_calc_note": page.timetable_calc_note,
            "timetable_card": page.timetable_card,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def assign_coordinators(request):
    """PC / HoU / superuser: assign course coordinators for the current term."""
    if not user_can_assign_course_coordinators(request.user):
        return HttpResponseForbidden("Not allowed.")

    term, term_error = resolve_current_term_result()
    assignment_enabled = term is not None
    scope_archived = False
    scope = resolve_workspace_manage_scope(request.user)
    if (
        term is not None
        and scope.scope_type == "UNIT"
        and scope.branch
        and scope.unit
        and term_scope_is_archived(term=term, branch=scope.branch, unit=scope.unit)
    ):
        assignment_enabled = False
        scope_archived = True
        term_error = ARCHIVED_SCOPE_MESSAGE

    change_offering = None
    change_raw = (request.GET.get("change") or request.POST.get("offering_id") or "").strip()
    if change_raw and assignment_enabled:
        try:
            change_pk = int(change_raw)
        except (TypeError, ValueError):
            change_pk = 0
        if change_pk:
            candidate = (
                CourseOffering.objects.select_related("course", "term")
                .filter(pk=change_pk)
                .first()
            )
            if candidate and user_can_manage_course_offering(request.user, candidate):
                change_offering = candidate

    if request.method == "POST":
        if not assignment_enabled:
            messages.error(request, term_error or CURRENT_TERM_NOT_CONFIGURED)
            return redirect("course_workspace:assign_coordinators")

        action = (request.POST.get("action") or "assign").strip().lower()

        if action == "remove":
            assignment_id = request.POST.get("assignment_id")
            try:
                a_id = int(assignment_id or 0)
            except (TypeError, ValueError):
                a_id = 0
            assignment = (
                CourseStaffAssignment.objects.select_related("offering", "offering__course")
                .filter(
                    pk=a_id,
                    role=CourseStaffAssignment.Role.COORDINATOR,
                    is_active=True,
                )
                .first()
            )
            if not assignment or not user_can_manage_course_offering(
                request.user, assignment.offering
            ):
                return HttpResponseForbidden("Not allowed.")
            try:
                deactivate_course_staff_assignment(actor=request.user, assignment=assignment)
            except (PermissionDenied, ValidationError) as exc:
                messages.error(request, str(exc))
            else:
                messages.success(
                    request,
                    f"Coordinator removed for {assignment.offering.course.code}.",
                )
            return redirect("course_workspace:assign_coordinators")

        staff_profile_id = request.POST.get("staff_profile_id")
        note = (request.POST.get("note") or "").strip()
        try:
            sp_id = int(staff_profile_id or 0)
        except (TypeError, ValueError):
            sp_id = 0
        staff_profile = StaffProfile.objects.filter(pk=sp_id, user__is_active=True).first()
        if not staff_profile:
            messages.error(request, "Select a coordinator.")
            return redirect("course_workspace:assign_coordinators")

        if action == "change" and change_offering is not None:
            try:
                change_course_coordinator(
                    actor=request.user,
                    offering=change_offering,
                    staff_profile=staff_profile,
                    note=note,
                )
            except (PermissionDenied, ValidationError) as exc:
                messages.error(request, str(exc))
                return redirect(
                    f"{request.path}?change={change_offering.pk}"
                )
            messages.success(
                request,
                f"Coordinator updated for {change_offering.course.code}.",
            )
            return redirect("course_workspace:assign_coordinators")

        # Default: assign (create/get offering + set coordinator)
        course_id = request.POST.get("course_id")
        try:
            c_id = int(course_id or 0)
        except (TypeError, ValueError):
            c_id = 0
        course = Course.objects.filter(pk=c_id, active=True).first()
        if not course:
            messages.error(request, "Select a course.")
            return redirect("course_workspace:assign_coordinators")
        if not list_assignable_courses_for_user(request.user).filter(pk=course.pk).exists():
            return HttpResponseForbidden("Not allowed.")
        if not list_assignable_staff_for_user(request.user).filter(pk=staff_profile.pk).exists():
            return HttpResponseForbidden("Not allowed.")

        try:
            offering, _created = create_or_get_course_offering(
                actor=request.user,
                course=course,
                term=term,
                branch=course.branch,
                unit=course.unit,
                department=course.department,
                specialization=course.specialization,
            )
            change_course_coordinator(
                actor=request.user,
                offering=offering,
                staff_profile=staff_profile,
                note=note,
            )
        except (PermissionDenied, ValidationError) as exc:
            messages.error(request, str(exc))
            return redirect("course_workspace:assign_coordinators")

        messages.success(
            request,
            f"Assigned {staff_profile.name} as coordinator for {course.code}.",
        )
        return redirect("course_workspace:assign_coordinators")

    assignments = (
        list(list_managed_active_coordinator_assignments(request.user, term=term))
        if term is not None and assignment_enabled
        else []
    )
    return render(
        request,
        "course_workspace/assign_coordinators.html",
        {
            "term": term,
            "term_error": term_error,
            "assignment_enabled": assignment_enabled,
            "scope_archived": scope_archived,
            "course_choices": _course_choice_dicts(request.user) if assignment_enabled else [],
            "staff_choices": _staff_choice_dicts(request.user) if assignment_enabled else [],
            "assignments": assignments,
            "change_offering": change_offering if assignment_enabled else None,
            "note": "",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def request_archive(request):
    """PC: request HoU approval to archive the current term for the unit."""
    if not user_can_request_archive(request.user):
        return HttpResponseForbidden("Not allowed.")

    try:
        scope = resolve_pc_archive_scope(request.user)
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, str(exc))
        return redirect("course_workspace:my_courses")

    existing = get_archive_status_for_scope(
        term=scope.term, branch=scope.branch, unit=scope.unit
    )
    if existing and existing.status == CourseTermArchiveRequest.Status.APPROVED:
        messages.error(request, ARCHIVED_SCOPE_MESSAGE)
        return redirect("course_workspace:my_courses")
    if existing and existing.status == CourseTermArchiveRequest.Status.REQUESTED:
        messages.info(request, PENDING_ARCHIVE_MESSAGE)
        return redirect("course_workspace:my_courses")

    offerings = list_active_offerings_for_archive_scope(
        term=scope.term, branch=scope.branch, unit=scope.unit
    )

    if request.method == "POST":
        note = (request.POST.get("request_note") or "").strip()
        try:
            create_archive_request(
                request.user,
                term=scope.term,
                branch=scope.branch,
                unit=scope.unit,
                request_note=note,
            )
        except (PermissionDenied, ValidationError) as exc:
            messages.error(request, str(exc))
            return redirect("course_workspace:request_archive")
        messages.success(request, "Archive request submitted for HoU review.")
        return redirect("course_workspace:my_courses")

    return render(
        request,
        "course_workspace/request_archive.html",
        {
            "term": scope.term,
            "branch": scope.branch,
            "unit": scope.unit,
            "offerings": offerings,
            "offering_count": len(offerings),
            "returned_request": existing
            if existing and existing.status == CourseTermArchiveRequest.Status.RETURNED
            else None,
        },
    )


@login_required
def archive_requests(request):
    """HoU / superuser: list semester archive requests."""
    if not user_can_list_archive_reviews(request.user):
        return HttpResponseForbidden("Not allowed.")
    qs = list_archive_requests_for_reviewer(request.user)
    pending = qs.filter(status=CourseTermArchiveRequest.Status.REQUESTED)
    recent = qs.exclude(status=CourseTermArchiveRequest.Status.REQUESTED)[:40]
    return render(
        request,
        "course_workspace/archive_requests.html",
        {
            "pending_requests": pending,
            "recent_requests": recent,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def archive_request_detail(request, pk):
    """HoU / superuser: review one archive request."""
    archive_request = get_object_or_404(
        CourseTermArchiveRequest.objects.select_related(
            "term", "requested_by", "reviewed_by"
        ),
        pk=pk,
    )
    if not user_can_review_archive(request.user, archive_request):
        return HttpResponseForbidden("Not allowed.")

    offerings = list_active_offerings_for_archive_scope(
        term=archive_request.term,
        branch=archive_request.branch,
        unit=archive_request.unit,
    )
    # After approval, show archived offerings for the scope instead.
    if archive_request.status == CourseTermArchiveRequest.Status.APPROVED:
        offerings = list(
            CourseOffering.objects.filter(
                term=archive_request.term,
                branch=archive_request.branch,
                status=CourseOffering.Status.ARCHIVED,
            )
            .select_related("course", "term")
            .order_by("course__code")
        )
        from apps.catalog.leadership_course_scope import leadership_unit_label_matches

        offerings = [
            o
            for o in offerings
            if leadership_unit_label_matches(archive_request.unit, o.unit or "")
        ]

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip().lower()
        remarks = (request.POST.get("review_remarks") or "").strip()
        try:
            if action == "approve":
                approve_archive_request(
                    request.user, archive_request, remarks=remarks
                )
                messages.success(request, "Semester archive approved.")
            elif action == "return":
                return_archive_request(
                    request.user, archive_request, remarks=remarks
                )
                messages.success(request, "Archive request returned for revision.")
            else:
                messages.error(request, "Unknown action.")
                return redirect("course_workspace:archive_request_detail", pk=pk)
        except (PermissionDenied, ValidationError) as exc:
            messages.error(request, str(exc))
            return redirect("course_workspace:archive_request_detail", pk=pk)
        return redirect("course_workspace:archive_requests")

    return render(
        request,
        "course_workspace/archive_request_detail.html",
        {
            "archive_request": archive_request,
            "offerings": offerings,
            "offering_count": len(offerings),
            "can_act": archive_request.status
            == CourseTermArchiveRequest.Status.REQUESTED,
        },
    )
