"""
Views for official UTAS advising forms (W3A).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.role_policy import user_may_use_advising
from apps.advising.access import actions_for_user, can_view_student, students_for_user
from apps.advising.advisory_form_docx import (
    AdvisoryFormDocxError,
    generate_advisory_form_docx,
    is_advisory_form_docx_eligible,
)
from apps.advising.advisory_audit_docx import artifact_file_bytes
from apps.advising.advisory_form_forms import AdvisoryOfficialForm, initial_from_payload, visible_field_groups
from apps.advising.advisory_form_registry import FORM_DEFINITIONS, form_key_for_action, get_form_definition, official_form_start_links
from apps.advising.advisory_form_services import (
    can_edit_official_form,
    create_draft_form_action,
    get_official_form_actions,
    record_advisor_form_signature,
    save_draft_form_action,
    signature_file_from_advisory_form_request,
)
from apps.advising.models import AdvisingAction


def _guard(user):
    if not user_may_use_advising(user):
        raise PermissionDenied("You do not have permission to use advising.")


@login_required
def advising_official_form_start(request, pk, form_key):
    _guard(request.user)
    student = get_object_or_404(students_for_user(request.user), pk=pk)
    if form_key not in FORM_DEFINITIONS:
        raise PermissionDenied("Unknown form type.")
    if not can_view_student(request.user, student):
        raise PermissionDenied("You do not have access to this advisee.")
    action = create_draft_form_action(student=student, actor=request.user, form_key=form_key)
    return redirect("advising_official_form_edit", pk=student.pk, form_key=form_key, action_id=action.pk)


@login_required
def advising_official_form_edit(request, pk, form_key, action_id):
    _guard(request.user)
    student = get_object_or_404(students_for_user(request.user), pk=pk)
    if form_key not in FORM_DEFINITIONS:
        raise PermissionDenied("Unknown form type.")
    definition = get_form_definition(form_key)
    action = get_object_or_404(
        AdvisingAction.objects.select_related("student", "advisor_signature_artifact"),
        pk=action_id,
        student=student,
        action_type=definition["action_type"],
    )
    if not can_view_student(request.user, student):
        raise PermissionDenied("You do not have access to this advisee.")

    readonly = action.is_payload_frozen or action.status == AdvisingAction.STATUS_ADVISOR_SIGNED
    can_edit = can_edit_official_form(user=request.user, action=action)

    if request.method == "POST":
        if readonly or not can_edit:
            raise PermissionDenied("This official form is read-only.")
        submit_action = request.POST.get("submit_action", "save")
        form = AdvisoryOfficialForm(request.POST, form_key=form_key)
        if submit_action == "sign":
            sig_file = signature_file_from_advisory_form_request(request)
            if not sig_file:
                messages.error(request, "Draw your signature or upload an image file.")
            elif form.is_valid():
                try:
                    record_advisor_form_signature(
                        action=action,
                        actor=request.user,
                        form_key=form_key,
                        cleaned_data=form.cleaned_data,
                        signature_file=sig_file,
                    )
                    messages.success(request, f"{definition['label']} signed and saved.")
                    return redirect("advising_action_detail", action_id=action.pk)
                except ValidationError as exc:
                    messages.error(request, str(exc))
        elif form.is_valid():
            save_draft_form_action(
                action=action,
                actor=request.user,
                form_key=form_key,
                cleaned_data=form.cleaned_data,
            )
            messages.success(request, "Draft saved.")
            return redirect("advising_official_form_edit", pk=student.pk, form_key=form_key, action_id=action.pk)
    else:
        form = AdvisoryOfficialForm(
            initial=initial_from_payload(action.structured_payload_json),
            form_key=form_key,
            readonly=readonly,
        )

    return render(
        request,
        "advising/official_form_edit.html",
        {
            "student": student,
            "action": action,
            "form": form,
            "form_key": form_key,
            "form_definition": definition,
            "field_groups": visible_field_groups(form_key),
            "readonly": readonly,
            "can_edit": can_edit,
        },
    )


@login_required
def advising_official_form_docx_download(request, action_id):
    _guard(request.user)
    action = get_object_or_404(
        actions_for_user(request.user).select_related(
            "student",
            "advisor_signature_artifact",
        ),
        pk=action_id,
    )
    if not is_advisory_form_docx_eligible(action):
        raise PermissionDenied("Official form DOCX is available after advisor signing.")

    try:
        document = generate_advisory_form_docx(action=action, actor=request.user)
    except AdvisoryFormDocxError as exc:
        messages.error(request, exc.user_message)
        return redirect("advising_action_detail", action_id=action.pk)

    content = artifact_file_bytes(document.artifact)
    if not content:
        messages.error(request, "Generated document file is missing.")
        return redirect("advising_action_detail", action_id=action.pk)

    filename = document.artifact.original_name or "official_form.docx"
    response = HttpResponse(
        content,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def official_forms_workspace_context(*, student) -> dict:
    actions = list(get_official_form_actions(student=student))
    return {
        "official_form_links": official_form_start_links(),
        "official_form_actions": [
            {"action": action, "form_key": form_key_for_action(action) or ""}
            for action in actions
        ],
    }
