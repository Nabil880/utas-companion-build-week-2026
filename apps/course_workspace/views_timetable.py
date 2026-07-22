"""Staff Timetable create/edit/submit/review views (COURSE-WORKSPACE-H2B-C)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.accounts.display import get_staff_display_name
from apps.accounts.role_policy import has_staff_profile
from apps.course_workspace.display import (
    _roles_for_user_on_offering,
    list_assigned_offerings_for_user,
)
from apps.course_workspace.forms import (
    StaffTimetableGridBlockForm,
    StaffTimetableMetaForm,
    StaffTimetableReviewForm,
)
from apps.course_workspace.models import (
    StaffSemesterTimetable,
    StaffTimetableCourseLine,
    StaffTimetableGridBlock,
)
from apps.course_workspace.services import resolve_current_term_result
from apps.course_workspace.role_display import (
    ROLE_INSTRUCTOR,
    get_course_display_code_for_roles,
    primary_role_key,
)
from apps.course_workspace.timetable_constants import (
    BLOCK_TYPE_COURSE_SECTION,
    BLOCK_TYPE_CUSTOM,
    COURSE_HOURS_HELP_PRACTICAL,
    COURSE_HOURS_HELP_THEORY,
    DOCX_NOT_APPROVED_MESSAGE,
    DOCX_UNDER_REVISION_MESSAGE,
    EDITABLE_STATUSES,
    HOURS_COLUMN_PRACTICAL,
    HOURS_COLUMN_THEORY,
    NO_DEPUTY_PC_MESSAGE,
    PRACTICAL_HOURS_NOT_CONFIGURED,
    REVISION_HELPER_MESSAGE,
    REVISION_IN_PROGRESS_HELPER,
    STATUS_APPROVED,
    STATUS_REVISION_DRAFT,
    STATUS_SUBMITTED,
    WEEKDAY_CHOICES,
)
from apps.course_workspace.timetable_helpers import (
    SectionParseError,
    build_weekly_workload_rows,
    build_weekly_workload_summary,
    calculate_course_lines_contact_total,
    calculate_total_contact_hours,
    course_contact_hours,
    role_key_for_timetable_offering,
)
from apps.course_workspace.timetable_docx import (
    assess_docx_generation_eligibility,
    generate_and_store_staff_timetable_docx,
    is_staff_timetable_docx_stale,
    staff_timetable_docx_status_helper,
    staff_timetable_missing_signatures_warning,
)
from apps.course_workspace.timetable_grid_display import (
    build_timetable_grid_display,
    grid_time_choices,
)
from apps.course_workspace.timetable_signatures import signature_file_from_request
from apps.course_workspace.timetable_services import (
    add_or_update_timetable_course_line,
    add_timetable_custom_grid_block,
    add_timetable_grid_block,
    approve_staff_timetable,
    create_or_get_staff_timetable,
    is_grid_placement_complete,
    list_staff_timetables_for_reviewer,
    remove_timetable_course_line,
    remove_timetable_grid_block,
    return_staff_timetable,
    start_staff_timetable_revision,
    submit_staff_timetable,
    update_staff_timetable_meta,
    user_can_edit_staff_timetable,
    user_can_review_staff_timetable,
    user_can_start_staff_timetable_revision,
    user_can_view_staff_timetable,
)


def _validation_message(exc: Exception) -> str:
    if hasattr(exc, "messages"):
        try:
            return "; ".join(str(m) for m in exc.messages)
        except Exception:
            pass
    return str(exc)


def _assigned_course_rows(user, timetable: StaffSemesterTimetable):
    """Build edit/detail rows for current-term assigned offerings."""
    offerings = [
        o
        for o in list_assigned_offerings_for_user(user)
        if o.term_id == timetable.term_id
    ]
    offerings.sort(key=lambda o: o.course.code)
    lines_by_offering = {
        line.course_offering_id: line
        for line in timetable.course_lines.select_related("course_offering__course")
    }
    rows = []
    for offering in offerings:
        assignments = _roles_for_user_on_offering(user, offering)
        role_keys = tuple(a.role for a in assignments)
        role = primary_role_key(role_keys)
        contact = course_contact_hours(offering.course, role_key=role)
        line = lines_by_offering.get(offering.pk)
        practical_raw = getattr(offering.course, "hours_practical", None)
        rows.append(
            {
                "offering": offering,
                "display_code": get_course_display_code_for_roles(
                    offering.course.code, role_keys
                ),
                "roles": tuple(a.get_role_display() for a in assignments),
                "role_key": role,
                "is_instructor": role == ROLE_INSTRUCTOR,
                "contact_hours": contact,
                "theory_hours": course_contact_hours(offering.course, role_key=None),
                "practical_hours": practical_raw,
                "hours_column_label": (
                    HOURS_COLUMN_PRACTICAL
                    if role == ROLE_INSTRUCTOR
                    else HOURS_COLUMN_THEORY
                ),
                "practical_hours_missing": (
                    role == ROLE_INSTRUCTOR and not practical_raw
                ),
                "line": line,
                "sections_raw": line.sections_raw if line else "",
                "course_hours": line.course_hours if line else None,
            }
        )
    return rows


def _timetable_hours_help(course_rows) -> str:
    if any(r.get("is_instructor") for r in course_rows):
        # Mixed roles: prefer practical help when any instructor row exists;
        # typically one staff has one primary role across courses.
        if all(r.get("is_instructor") for r in course_rows if r.get("role_key")):
            return COURSE_HOURS_HELP_PRACTICAL
    if course_rows and all(r.get("is_instructor") for r in course_rows):
        return COURSE_HOURS_HELP_PRACTICAL
    # If timetable owner is instructor on all shown rows
    instructor_rows = [r for r in course_rows if r.get("is_instructor")]
    if instructor_rows and len(instructor_rows) == len(course_rows):
        return COURSE_HOURS_HELP_PRACTICAL
    return COURSE_HOURS_HELP_THEORY


def _primary_hours_column_label(course_rows) -> str:
    if course_rows and all(r.get("is_instructor") for r in course_rows):
        return HOURS_COLUMN_PRACTICAL
    if course_rows and any(r.get("is_instructor") for r in course_rows) and all(
        r.get("is_instructor") for r in course_rows if r.get("role_key")
    ):
        return HOURS_COLUMN_PRACTICAL
    # Staff timetable is per person — use first row's role if consistent.
    if course_rows:
        if all(
            (r.get("role_key") == ROLE_INSTRUCTOR) for r in course_rows if r.get("role_key")
        ) and any(r.get("is_instructor") for r in course_rows):
            return HOURS_COLUMN_PRACTICAL
    return HOURS_COLUMN_THEORY


def _timetable_detail_context(user, timetable: StaffSemesterTimetable, *, editable: bool):
    rows = _assigned_course_rows(user, timetable)
    # Reviewers viewing another staff member's timetable: show saved lines only
    if timetable.staff_profile_id != getattr(
        getattr(user, "staff_profile", None), "pk", None
    ):
        line_rows = []
        for line in timetable.course_lines.select_related("course_offering__course"):
            offering = line.course_offering
            role = role_key_for_timetable_offering(timetable, offering)
            contact = course_contact_hours(offering.course, role_key=role)
            line_rows.append(
                {
                    "offering": offering,
                    "display_code": get_course_display_code_for_roles(
                        offering.course.code, [role] if role else []
                    ),
                    "roles": (),
                    "role_key": role,
                    "is_instructor": role == ROLE_INSTRUCTOR,
                    "contact_hours": line.catalog_contact_hours,
                    "theory_hours": course_contact_hours(offering.course, role_key=None),
                    "practical_hours": offering.course.hours_practical,
                    "hours_column_label": (
                        HOURS_COLUMN_PRACTICAL
                        if role == ROLE_INSTRUCTOR
                        else HOURS_COLUMN_THEORY
                    ),
                    "practical_hours_missing": (
                        role == ROLE_INSTRUCTOR and not offering.course.hours_practical
                    ),
                    "line": line,
                    "sections_raw": line.sections_raw,
                    "course_hours": line.course_hours,
                }
            )
        rows = line_rows
    grid_complete = is_grid_placement_complete(timetable)
    docx_eligibility = assess_docx_generation_eligibility(user, timetable)
    can_edit = user_can_edit_staff_timetable(user, timetable)
    can_revise = user_can_start_staff_timetable_revision(user, timetable)
    is_approved = timetable.status == STATUS_APPROVED
    is_under_revision = timetable.status == STATUS_REVISION_DRAFT
    has_docx = bool(timetable.generated_docx)
    if is_approved:
        docx_message = DOCX_NOT_APPROVED_MESSAGE
    elif is_under_revision or has_docx:
        docx_message = DOCX_UNDER_REVISION_MESSAGE
    else:
        docx_message = DOCX_NOT_APPROVED_MESSAGE
    docx_stale = is_approved and is_staff_timetable_docx_stale(timetable)
    hours_column = _primary_hours_column_label(rows)
    return {
        "timetable": timetable,
        "course_rows": rows,
        "hours_column_label": hours_column,
        "course_hours_help": (
            COURSE_HOURS_HELP_PRACTICAL
            if hours_column == HOURS_COLUMN_PRACTICAL
            else COURSE_HOURS_HELP_THEORY
        ),
        "practical_hours_not_configured_label": PRACTICAL_HOURS_NOT_CONFIGURED,
        "total_contact_hours": calculate_course_lines_contact_total(timetable),
        "weekly_workload_rows": build_weekly_workload_rows(timetable),
        "weekly_workload_hours_total": build_weekly_workload_summary(
            timetable
        ).weekly_workload_hours_total,
        "can_edit": can_edit,
        "can_submit": (
            can_edit
            and timetable.course_lines.exists()
            and grid_complete
        ),
        "can_revise": can_revise,
        "is_editable_status": timetable.status in EDITABLE_STATUSES,
        "is_under_revision": is_under_revision,
        "revision_helper": REVISION_HELPER_MESSAGE if can_revise else "",
        "revision_in_progress_helper": (
            REVISION_IN_PROGRESS_HELPER if is_under_revision else ""
        ),
        "grid_display": build_timetable_grid_display(timetable),
        "grid_complete": grid_complete,
        "can_generate_docx": docx_eligibility.ok,
        "docx_generate_error": "" if docx_eligibility.ok else docx_eligibility.error,
        "docx_warnings": list(docx_eligibility.warnings),
        "has_generated_docx": has_docx,
        "docx_is_stale": docx_stale,
        "show_official_docx_action": is_approved,
        "official_docx_helper": staff_timetable_docx_status_helper(timetable),
        "pre_signature_warning": staff_timetable_missing_signatures_warning(timetable),
        "docx_not_approved_message": docx_message,
        "is_approved": is_approved,
        "submitted_to_display_name": (
            get_staff_display_name(timetable.submitted_to)
            if timetable.submitted_to_id
            else ""
        ),
    }


def _section_choices_for_timetable(timetable: StaffSemesterTimetable):
    choices = []
    for line in timetable.course_lines.select_related("course_offering__course"):
        role = role_key_for_timetable_offering(timetable, line.course_offering)
        code = get_course_display_code_for_roles(
            line.course_offering.course.code, [role] if role else []
        )
        for sec in line.sections_normalized or []:
            value = f"{line.pk}:{int(sec)}"
            label = f"{code} — section {int(sec)}"
            choices.append((value, label))
    return choices



@login_required
@require_http_methods(["GET", "POST"])
def staff_timetable_create(request):
    """Create or open the current-term staff timetable, then go to edit."""
    if not has_staff_profile(request.user) and not request.user.is_superuser:
        return HttpResponseForbidden("A staff profile is required.")
    result = create_or_get_staff_timetable(request.user)
    if not result.ok or result.timetable is None:
        messages.error(request, result.error or "Could not create staff timetable.")
        return redirect("course_workspace:semester_qa_compliance")
    if result.created:
        messages.success(request, "Staff timetable created.")
    return redirect("course_workspace:staff_timetable_edit", pk=result.timetable.pk)


@login_required
@require_http_methods(["GET", "POST"])
def staff_timetable_edit(request, pk: int):
    timetable = get_object_or_404(
        StaffSemesterTimetable.objects.select_related(
            "term", "staff_profile", "submitted_to", "reviewed_by"
        ),
        pk=pk,
    )
    if not user_can_view_staff_timetable(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")
    if not user_can_edit_staff_timetable(request.user, timetable):
        messages.info(request, "This timetable is read-only.")
        return redirect("course_workspace:staff_timetable_detail", pk=pk)

    # Owner edit only (superuser may edit when service allows)
    if (
        has_staff_profile(request.user)
        and timetable.staff_profile_id != request.user.staff_profile.pk
        and not request.user.is_superuser
    ):
        return HttpResponseForbidden("Not allowed.")

    initial = {
        "sunday_time_in_out": timetable.sunday_time_in_out,
        "monday_time_in_out": timetable.monday_time_in_out,
        "tuesday_time_in_out": timetable.tuesday_time_in_out,
        "wednesday_time_in_out": timetable.wednesday_time_in_out,
        "thursday_time_in_out": timetable.thursday_time_in_out,
    }
    course_rows = _assigned_course_rows(request.user, timetable)

    if request.method == "POST":
        action = (request.POST.get("action") or "save").strip()
        form = StaffTimetableMetaForm(request.POST)
        section_errors: dict[int, str] = {}
        if form.is_valid():
            try:
                update_staff_timetable_meta(
                    request.user,
                    timetable,
                    project_hours=timetable.project_hours,
                    committee_hours=timetable.committee_hours,
                    sunday_time_in_out=form.cleaned_data["sunday_time_in_out"],
                    monday_time_in_out=form.cleaned_data["monday_time_in_out"],
                    tuesday_time_in_out=form.cleaned_data["tuesday_time_in_out"],
                    wednesday_time_in_out=form.cleaned_data["wednesday_time_in_out"],
                    thursday_time_in_out=form.cleaned_data["thursday_time_in_out"],
                )
                for row in course_rows:
                    offering = row["offering"]
                    raw = (request.POST.get(f"sections_{offering.pk}") or "").strip()
                    existing = row["line"]
                    if not raw:
                        if existing is not None:
                            remove_timetable_course_line(request.user, existing)
                        continue
                    try:
                        add_or_update_timetable_course_line(
                            request.user, timetable, offering, raw
                        )
                    except (SectionParseError, ValidationError, PermissionDenied) as exc:
                        section_errors[offering.pk] = _validation_message(exc)
                if section_errors:
                    messages.error(
                        request,
                        "Some section values could not be saved. Correct the highlighted courses.",
                    )
                else:
                    timetable.refresh_from_db()
                    if action == "submit":
                        messages.error(
                            request,
                            "Use Sign and submit to submit the timetable for approval.",
                        )
                    else:
                        messages.success(request, "Staff timetable saved.")
                        return redirect(
                            "course_workspace:staff_timetable_edit", pk=timetable.pk
                        )
            except (ValidationError, PermissionDenied) as exc:
                messages.error(request, _validation_message(exc))
        else:
            messages.error(request, "Please correct the form errors.")
    else:
        form = StaffTimetableMetaForm(initial=initial)
        section_errors = {}

    timetable.refresh_from_db()
    course_rows = _assigned_course_rows(request.user, timetable)
    # Preserve posted section values on error
    if request.method == "POST":
        for row in course_rows:
            key = f"sections_{row['offering'].pk}"
            if key in request.POST:
                row["sections_raw"] = request.POST.get(key, "")

    ctx = _timetable_detail_context(request.user, timetable, editable=True)
    ctx.update(
        {
            "form": form,
            "course_rows": course_rows,
            "section_errors": section_errors,
            "page_mode": "edit",
        }
    )
    return render(request, "course_workspace/staff_timetable_edit.html", ctx)


@login_required
@require_http_methods(["GET"])
def staff_timetable_detail(request, pk: int):
    timetable = get_object_or_404(
        StaffSemesterTimetable.objects.select_related(
            "term", "staff_profile", "submitted_to", "reviewed_by"
        ).prefetch_related("course_lines__course_offering__course"),
        pk=pk,
    )
    if not user_can_view_staff_timetable(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")
    ctx = _timetable_detail_context(request.user, timetable, editable=False)
    ctx["page_mode"] = "detail"
    ctx["can_review"] = (
        timetable.status == STATUS_SUBMITTED
        and user_can_review_staff_timetable(request.user, timetable)
    )
    return render(request, "course_workspace/staff_timetable_detail.html", ctx)


@login_required
@require_http_methods(["GET", "POST"])
def staff_timetable_revise(request, pk: int):
    timetable = get_object_or_404(
        StaffSemesterTimetable.objects.select_related(
            "term", "staff_profile", "submitted_to", "reviewed_by"
        ),
        pk=pk,
    )
    if not user_can_view_staff_timetable(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")
    if not user_can_start_staff_timetable_revision(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")

    if request.method == "POST":
        try:
            start_staff_timetable_revision(request.user, timetable)
            messages.success(
                request,
                "Timetable revision started. Update the timetable and submit "
                "for approval again.",
            )
            return redirect("course_workspace:staff_timetable_edit", pk=timetable.pk)
        except (ValidationError, PermissionDenied) as exc:
            messages.error(request, _validation_message(exc))
            return redirect("course_workspace:staff_timetable_detail", pk=timetable.pk)

    return render(
        request,
        "course_workspace/staff_timetable_revise_confirm.html",
        {
            "timetable": timetable,
            "revision_helper": REVISION_HELPER_MESSAGE,
            "has_generated_docx": bool(timetable.generated_docx),
        },
    )


@login_required
@require_http_methods(["POST"])
def staff_timetable_submit(request, pk: int):
    timetable = get_object_or_404(StaffSemesterTimetable, pk=pk)
    if not user_can_edit_staff_timetable(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")
    try:
        signature_file = signature_file_from_request(request)
        submit_staff_timetable(
            request.user, timetable, signature_file=signature_file
        )
        timetable.refresh_from_db()
        reviewer = ""
        if timetable.submitted_to_id:
            reviewer = get_staff_display_name(timetable.submitted_to)
        msg = "Staff timetable submitted for approval."
        if reviewer:
            msg += f" Pending review by {reviewer}."
        messages.success(request, msg)
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, _validation_message(exc))
        return redirect("course_workspace:staff_timetable_edit", pk=pk)
    return redirect("course_workspace:staff_timetable_detail", pk=pk)


@login_required
@require_http_methods(["POST"])
def staff_timetable_official_docx(request, pk: int):
    """
    Single staff-facing Official timetable DOCX action (H2B-E-C).

    - Not APPROVED: block (no generate).
    - APPROVED, missing file: generate, audit, download.
    - APPROVED, current file: download only (no new audit).
    - APPROVED, stale file (generated_at < reviewed_at): regenerate, audit, download.
    """
    timetable = get_object_or_404(
        StaffSemesterTimetable.objects.select_related("term", "staff_profile"),
        pk=pk,
    )
    if not user_can_view_staff_timetable(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")
    if timetable.status != STATUS_APPROVED:
        messages.error(request, DOCX_NOT_APPROVED_MESSAGE)
        return redirect("course_workspace:staff_timetable_detail", pk=pk)

    needs_generate = (
        not timetable.generated_docx
        or not timetable.generated_at
        or is_staff_timetable_docx_stale(timetable)
    )
    if needs_generate:
        result = generate_and_store_staff_timetable_docx(request.user, timetable)
        if not result.ok:
            messages.error(request, result.error)
            return redirect("course_workspace:staff_timetable_detail", pk=pk)
        for warning in result.warnings:
            messages.warning(request, warning)
        timetable.refresh_from_db()

    if not timetable.generated_docx:
        messages.error(request, "No official timetable DOCX is available.")
        return redirect("course_workspace:staff_timetable_detail", pk=pk)

    filename = timetable.generated_docx.name.rsplit("/", 1)[-1]
    return FileResponse(
        timetable.generated_docx.open("rb"),
        as_attachment=True,
        filename=filename,
        content_type=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
    )


@login_required
@require_http_methods(["POST"])
def staff_timetable_generate_docx(request, pk: int):
    """Legacy generate endpoint retained for tests/tools; UI uses official_docx."""
    timetable = get_object_or_404(
        StaffSemesterTimetable.objects.select_related("term", "staff_profile"),
        pk=pk,
    )
    if not user_can_view_staff_timetable(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")
    result = generate_and_store_staff_timetable_docx(request.user, timetable)
    if not result.ok:
        messages.error(request, result.error)
        return redirect("course_workspace:staff_timetable_detail", pk=pk)
    for warning in result.warnings:
        messages.warning(request, warning)
    messages.success(request, "Official staff timetable DOCX generated.")
    return redirect("course_workspace:staff_timetable_detail", pk=pk)


@login_required
@require_http_methods(["GET"])
def staff_timetable_download_docx(request, pk: int):
    """Legacy download endpoint (no audit). UI uses official_docx for approved."""
    timetable = get_object_or_404(StaffSemesterTimetable, pk=pk)
    if not user_can_view_staff_timetable(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")
    if not timetable.generated_docx:
        messages.error(request, "No official timetable DOCX has been generated yet.")
        return redirect("course_workspace:staff_timetable_detail", pk=pk)
    # Download is not audited (no page-view / download noise).
    filename = timetable.generated_docx.name.rsplit("/", 1)[-1]
    return FileResponse(
        timetable.generated_docx.open("rb"),
        as_attachment=True,
        filename=filename,
        content_type=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
    )


@login_required
@require_http_methods(["GET"])
def staff_timetable_reviews(request):
    rows = list_staff_timetables_for_reviewer(request.user)
    return render(
        request,
        "course_workspace/staff_timetable_reviews.html",
        {"timetables": rows},
    )


@login_required
@require_http_methods(["GET", "POST"])
def staff_timetable_review_detail(request, pk: int):
    timetable = get_object_or_404(
        StaffSemesterTimetable.objects.select_related(
            "term", "staff_profile", "submitted_to", "reviewed_by"
        ).prefetch_related("course_lines__course_offering__course"),
        pk=pk,
    )
    if not user_can_view_staff_timetable(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")

    can_act = (
        timetable.status == STATUS_SUBMITTED
        and user_can_review_staff_timetable(request.user, timetable)
        and (
            request.user.is_superuser
            or timetable.submitted_to_id == request.user.pk
        )
    )

    if request.method == "POST":
        if not can_act:
            return HttpResponseForbidden("Not allowed.")
        form = StaffTimetableReviewForm(request.POST)
        action = (request.POST.get("action") or "").strip()
        if form.is_valid():
            remarks = form.cleaned_data.get("review_remarks") or ""
            try:
                if action == "approve":
                    signature_file = signature_file_from_request(request)
                    approve_staff_timetable(
                        request.user,
                        timetable,
                        remarks=remarks,
                        signature_file=signature_file,
                    )
                    messages.success(request, "Staff timetable approved.")
                    return redirect("course_workspace:staff_timetable_reviews")
                if action == "return":
                    if not remarks.strip():
                        messages.error(request, "Remarks are required when returning.")
                    else:
                        return_staff_timetable(request.user, timetable, remarks=remarks)
                        messages.success(
                            request, "Staff timetable returned for revision."
                        )
                        return redirect("course_workspace:staff_timetable_reviews")
                else:
                    messages.error(request, "Unknown review action.")
            except (ValidationError, PermissionDenied) as exc:
                messages.error(request, _validation_message(exc))
        else:
            messages.error(request, "Please correct the form errors.")
    else:
        form = StaffTimetableReviewForm()

    line_rows = []
    for line in timetable.course_lines.select_related("course_offering__course"):
        offering = line.course_offering
        role = role_key_for_timetable_offering(timetable, offering)
        line_rows.append(
            {
                "offering": offering,
                "display_code": get_course_display_code_for_roles(
                    offering.course.code, [role] if role else []
                ),
                "sections_raw": line.sections_raw,
                "catalog_contact_hours": line.catalog_contact_hours,
                "course_hours": line.course_hours,
                "hours_column_label": (
                    HOURS_COLUMN_PRACTICAL
                    if role == ROLE_INSTRUCTOR
                    else HOURS_COLUMN_THEORY
                ),
            }
        )
    hours_column = HOURS_COLUMN_THEORY
    if line_rows and all(
        r["hours_column_label"] == HOURS_COLUMN_PRACTICAL for r in line_rows
    ):
        hours_column = HOURS_COLUMN_PRACTICAL

    return render(
        request,
        "course_workspace/staff_timetable_review_detail.html",
        {
            "timetable": timetable,
            "line_rows": line_rows,
            "hours_column_label": hours_column,
            "total_contact_hours": calculate_course_lines_contact_total(timetable),
            "weekly_workload_rows": build_weekly_workload_rows(timetable),
            "weekly_workload_hours_total": build_weekly_workload_summary(
                timetable
            ).weekly_workload_hours_total,
            "form": form,
            "can_act": can_act,
            "no_deputy_hint": NO_DEPUTY_PC_MESSAGE,
            "grid_display": build_timetable_grid_display(timetable),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def staff_timetable_grid(request, pk: int):
    """Grid placement page — edit when DRAFT/RETURNED; otherwise read-only."""
    timetable = get_object_or_404(
        StaffSemesterTimetable.objects.select_related(
            "term", "staff_profile", "submitted_to"
        ).prefetch_related(
            "course_lines__course_offering__course",
            "course_lines__grid_blocks",
            "grid_blocks",
        ),
        pk=pk,
    )
    if not user_can_view_staff_timetable(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")

    can_edit = user_can_edit_staff_timetable(request.user, timetable)
    # Prefer owner/superuser edit only (reviewers view via detail/review)
    if (
        can_edit
        and has_staff_profile(request.user)
        and timetable.staff_profile_id != request.user.staff_profile.pk
        and not request.user.is_superuser
    ):
        can_edit = False

    section_choices = _section_choices_for_timetable(timetable)
    time_choices = grid_time_choices()
    form = StaffTimetableGridBlockForm(
        section_choices=section_choices,
        day_choices=WEEKDAY_CHOICES,
        time_choices=time_choices,
    )

    if request.method == "POST":
        if not can_edit:
            return HttpResponseForbidden("Not allowed.")
        form = StaffTimetableGridBlockForm(
            request.POST,
            section_choices=section_choices,
            day_choices=WEEKDAY_CHOICES,
            time_choices=time_choices,
        )
        if form.is_valid():
            block_type = form.cleaned_data["block_type"]
            try:
                if block_type == BLOCK_TYPE_CUSTOM:
                    add_timetable_custom_grid_block(
                        request.user,
                        timetable,
                        day=form.cleaned_data["day"],
                        start_minutes=form.cleaned_data["start_minutes"],
                        end_minutes=form.cleaned_data["end_minutes"],
                        custom_label=form.cleaned_data["custom_label"],
                        location=form.cleaned_data.get("location") or "",
                    )
                else:
                    raw = form.cleaned_data["section_choice"]
                    try:
                        line_id_s, sec_s = str(raw).split(":", 1)
                        line_id = int(line_id_s)
                        section_number = int(sec_s)
                    except (TypeError, ValueError):
                        messages.error(request, "Invalid course section selection.")
                        return redirect("course_workspace:staff_timetable_grid", pk=pk)

                    line = timetable.course_lines.filter(pk=line_id).first()
                    if line is None:
                        messages.error(
                            request, "Course line not found on this timetable."
                        )
                        return redirect("course_workspace:staff_timetable_grid", pk=pk)

                    add_timetable_grid_block(
                        request.user,
                        timetable,
                        line,
                        day=form.cleaned_data["day"],
                        start_minutes=form.cleaned_data["start_minutes"],
                        end_minutes=form.cleaned_data["end_minutes"],
                        section_number=section_number,
                        location=form.cleaned_data.get("location") or "",
                    )
                messages.success(request, "Grid block added.")
                return redirect("course_workspace:staff_timetable_grid", pk=pk)
            except (ValidationError, PermissionDenied) as exc:
                # Keep user on the form with a clear error; avoid flash-message
                # confusion after a successful add from a duplicate submit.
                form.add_error(None, _validation_message(exc))
        # Form field errors are shown inline; no extra generic flash.

    return render(
        request,
        "course_workspace/staff_timetable_grid.html",
        {
            "timetable": timetable,
            "can_edit": can_edit,
            "form": form,
            "grid_display": build_timetable_grid_display(timetable),
            "grid_complete": is_grid_placement_complete(timetable),
            "block_type_course": BLOCK_TYPE_COURSE_SECTION,
            "block_type_custom": BLOCK_TYPE_CUSTOM,
        },
    )


@login_required
@require_http_methods(["POST"])
def staff_timetable_grid_delete(request, pk: int, block_id: int):
    timetable = get_object_or_404(StaffSemesterTimetable, pk=pk)
    if not user_can_edit_staff_timetable(request.user, timetable):
        return HttpResponseForbidden("Not allowed.")
    block = get_object_or_404(
        StaffTimetableGridBlock, pk=block_id, timetable=timetable
    )
    try:
        remove_timetable_grid_block(request.user, block)
        messages.success(request, "Grid block removed.")
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, _validation_message(exc))
    return redirect("course_workspace:staff_timetable_grid", pk=pk)
