"""COURSE-WORKSPACE-H2C-A-C — Student E-learning Verification views (cf13/14/15)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.accounts.role_policy import has_staff_profile
from apps.course_workspace.course_file_audit_services import resolve_audited_staff_profile
from apps.course_workspace.elearning_verification_constants import (
    QUESTION_TEXT,
)
from apps.course_workspace.elearning_verification_services import (
    ElearningVerificationError,
    close_elearning_verification,
    get_or_create_elearning_verification,
    get_verification,
    get_verification_by_token,
    is_elearning_verification_open_for_week10,
    open_elearning_verification,
    submit_student_elearning_response,
    summarize_elearning_verification,
    user_can_manage_elearning_verification,
    user_can_manage_offering_verification,
    user_can_view_elearning_verification,
)
from apps.course_workspace.models import CourseElearningVerification, CourseOffering
from apps.course_workspace.scoping import user_is_assigned_to_offering
from apps.course_workspace.services import user_can_view_course_offering


def _resolve_profile(user, offering):
    if has_staff_profile(user) and user_is_assigned_to_offering(user, offering):
        return user.staff_profile
    return resolve_audited_staff_profile(offering)


@login_required
@require_http_methods(["GET"])
def elearning_verification_detail(request, offering_id):
    offering = get_object_or_404(
        CourseOffering.objects.select_related("course", "term"), pk=offering_id
    )
    if not user_can_view_course_offering(request.user, offering):
        messages.error(request, "You do not have access to this course.")
        return redirect("course_workspace:semester_qa_compliance")

    profile = _resolve_profile(request.user, offering)
    verification = get_verification(offering, profile)
    if verification is None and user_can_manage_offering_verification(
        request.user, offering, profile
    ):
        try:
            verification, _ = get_or_create_elearning_verification(
                request.user, offering, profile
            )
        except ElearningVerificationError as exc:
            messages.error(request, str(exc))

    if verification is None or not user_can_view_elearning_verification(
        request.user, verification
    ):
        messages.error(request, "You do not have access to this verification.")
        return redirect("course_workspace:semester_qa_compliance")

    week10 = is_elearning_verification_open_for_week10(offering)
    summary = summarize_elearning_verification(verification)
    student_path = reverse(
        "course_workspace:elearning_verification_student_form",
        args=[verification.token],
    )
    share_url = request.build_absolute_uri(student_path)
    questions = [
        {"key": "q1", "text": QUESTION_TEXT["q1"], "item": "7"},
        {"key": "q2", "text": QUESTION_TEXT["q2"], "item": "7.1"},
        {"key": "q3", "text": QUESTION_TEXT["q3"], "item": "7.2"},
    ]
    from apps.course_workspace.role_display import (
        get_course_display_code_for_role,
        primary_role_for_staff_on_offering,
    )

    role_key = primary_role_for_staff_on_offering(offering, verification.staff_profile)
    course_display_code = get_course_display_code_for_role(
        offering.course.code if offering.course_id else "",
        role_key,
    )
    return render(
        request,
        "course_workspace/elearning_verification_detail.html",
        {
            "offering": offering,
            "course_display_code": course_display_code,
            "verification": verification,
            "summary": summary,
            "week10": week10,
            "share_url": share_url,
            "questions": questions,
            "can_manage": user_can_manage_elearning_verification(
                request.user, verification
            ),
        },
    )


@login_required
@require_http_methods(["POST"])
def elearning_verification_open(request, offering_id):
    offering = get_object_or_404(CourseOffering, pk=offering_id)
    profile = _resolve_profile(request.user, offering)
    verification = get_verification(offering, profile)
    if verification is None:
        messages.error(request, "No verification to open.")
        return redirect("course_workspace:elearning_verification_detail", offering.pk)
    try:
        open_elearning_verification(request.user, verification)
        messages.success(request, "Student verification is open for responses.")
    except ElearningVerificationError as exc:
        messages.error(request, str(exc))
    return redirect("course_workspace:elearning_verification_detail", offering.pk)


@login_required
@require_http_methods(["POST"])
def elearning_verification_close(request, offering_id):
    offering = get_object_or_404(CourseOffering, pk=offering_id)
    profile = _resolve_profile(request.user, offering)
    verification = get_verification(offering, profile)
    if verification is None:
        messages.error(request, "No verification to close.")
        return redirect("course_workspace:elearning_verification_detail", offering.pk)
    try:
        close_elearning_verification(request.user, verification)
        messages.success(request, "Student verification closed.")
    except ElearningVerificationError as exc:
        messages.error(request, str(exc))
    return redirect("course_workspace:elearning_verification_detail", offering.pk)


# --- Public student-facing (no login) -----------------------------------


def _invalid_link_response(request):
    return render(
        request,
        "course_workspace/elearning_verification_student_form.html",
        {"invalid_link": True},
        status=404,
    )


@require_http_methods(["GET", "POST"])
def elearning_verification_student_form(request, token):
    verification = get_verification_by_token(token)
    if verification is None:
        return _invalid_link_response(request)

    week10 = is_elearning_verification_open_for_week10(verification.course_offering)
    is_closed = verification.status == CourseElearningVerification.Status.CLOSED
    can_submit = week10.is_open and not is_closed

    context = {
        "verification": verification,
        "offering": verification.course_offering,
        "questions": [
            {"key": "q1", "text": QUESTION_TEXT["q1"]},
            {"key": "q2", "text": QUESTION_TEXT["q2"]},
            {"key": "q3", "text": QUESTION_TEXT["q3"]},
        ],
        "week10": week10,
        "can_submit": can_submit,
        "form_action": reverse(
            "course_workspace:elearning_verification_student_form", args=[token]
        ),
    }

    if request.method == "POST":
        if not can_submit:
            context["error"] = (
                "This verification is not open for responses yet."
                if not week10.is_open
                else "This verification is closed."
            )
            return render(
                request,
                "course_workspace/elearning_verification_student_form.html",
                context,
            )

        def _yesno(name):
            v = request.POST.get(name)
            if v == "yes":
                return True
            if v == "no":
                return False
            return None

        answers = {"q1": _yesno("q1"), "q2": _yesno("q2"), "q3": _yesno("q3")}
        try:
            submit_student_elearning_response(
                token,
                request.POST.get("student_id", ""),
                request.POST.get("section_number", ""),
                answers,
                comment=request.POST.get("comment", ""),
            )
            return redirect(
                "course_workspace:elearning_verification_student_thanks", token=token
            )
        except ElearningVerificationError as exc:
            context["error"] = str(exc)
            context["prev"] = request.POST

    return render(
        request,
        "course_workspace/elearning_verification_student_form.html",
        context,
    )


@require_http_methods(["GET"])
def elearning_verification_student_thanks(request, token):
    verification = get_verification_by_token(token)
    if verification is None:
        return _invalid_link_response(request)
    return render(
        request,
        "course_workspace/elearning_verification_student_thanks.html",
        {"offering": verification.course_offering},
    )
