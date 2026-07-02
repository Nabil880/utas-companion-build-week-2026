from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.exams_invigilation.contact_settings import (
    archive_exam_contact_setting,
    create_or_update_exam_contact_setting,
    get_manageable_contact_scope_for_user,
    user_may_access_contact_settings_management,
    user_may_manage_contact_setting,
    visible_contact_settings_for_user,
)
from apps.exams_invigilation.contact_settings_forms import ExamInvigilationContactSettingForm
from apps.exams_invigilation import permissions as perm
from apps.exams_invigilation.models import ExamInvigilationContactSetting


def _guard_module(user):
    if not perm.user_may_access_module(user):
        raise PermissionDenied("You do not have access to Exams & Invigilation Duties.")


def _guard_manage_contacts(user):
    _guard_module(user)
    if not user_may_access_contact_settings_management(user):
        raise PermissionDenied("You do not have permission to manage exam contact settings.")


def _get_setting_or_403(user, pk: int) -> ExamInvigilationContactSetting:
    setting = get_object_or_404(ExamInvigilationContactSetting, pk=pk)
    if not user_may_manage_contact_setting(user, setting):
        raise PermissionDenied("You do not have permission to manage this exam contact setting.")
    return setting


def _locked_scope_for_user(user):
    if user.is_superuser:
        return None
    return get_manageable_contact_scope_for_user(user)


@login_required
def exam_contact_settings_list(request):
    _guard_manage_contacts(request.user)
    status_filter = (request.GET.get("status") or "").strip().lower()
    settings = visible_contact_settings_for_user(request.user)
    if status_filter == "active":
        settings = settings.filter(is_active=True)
    elif status_filter == "archived":
        settings = settings.filter(is_active=False)
    return render(
        request,
        "exams_invigilation/contact_settings/list.html",
        {
            "contact_settings": settings,
            "status_filter": status_filter,
            "can_add": True,
        },
    )


@login_required
def exam_contact_settings_create(request):
    _guard_manage_contacts(request.user)
    locked_scope = _locked_scope_for_user(request.user)

    if request.method == "POST":
        form = ExamInvigilationContactSettingForm(request.POST, locked_scope=locked_scope)
        if form.is_valid():
            branch, unit = form.resolved_branch_unit()
            try:
                create_or_update_exam_contact_setting(
                    user=request.user,
                    branch=branch,
                    unit=unit,
                    department=form.cleaned_data["department"],
                    contact_type=form.cleaned_data["contact_type"],
                    display_label=form.cleaned_data["display_label"],
                    phone_number=form.cleaned_data["phone_number"],
                    alternate_phone_number=form.cleaned_data.get("alternate_phone_number", ""),
                    notes=form.cleaned_data.get("notes", ""),
                )
            except PermissionError as exc:
                raise PermissionDenied(str(exc)) from exc
            except IntegrityError:
                messages.error(
                    request,
                    "An active contact setting already exists for this branch, unit, department, and contact type. "
                    "Archive the existing setting before adding a new one.",
                )
            else:
                messages.success(request, "Exam contact setting saved.")
                return redirect("exams_invigilation:exam_contact_settings_list")
    else:
        initial = {}
        if locked_scope is not None:
            initial = {
                "department": locked_scope.department,
            }
        form = ExamInvigilationContactSettingForm(initial=initial, locked_scope=locked_scope)

    return render(
        request,
        "exams_invigilation/contact_settings/form.html",
        {
            "form": form,
            "heading": "Add exam contact setting",
            "submit_label": "Save contact setting",
            "locked_scope": locked_scope,
        },
    )


@login_required
def exam_contact_settings_edit(request, pk):
    _guard_manage_contacts(request.user)
    setting = _get_setting_or_403(request.user, pk)
    locked_scope = _locked_scope_for_user(request.user)

    if request.method == "POST":
        form = ExamInvigilationContactSettingForm(
            request.POST,
            locked_scope=locked_scope,
            for_edit=True,
        )
        if form.is_valid():
            branch, unit = form.resolved_branch_unit()
            is_active = form.cleaned_data.get("is_active", False)
            if setting.is_active and not is_active:
                try:
                    archive_exam_contact_setting(setting, request.user)
                except PermissionError as exc:
                    raise PermissionDenied(str(exc)) from exc
                messages.success(request, "Exam contact setting archived.")
                return redirect("exams_invigilation:exam_contact_settings_list")

            try:
                create_or_update_exam_contact_setting(
                    user=request.user,
                    branch=branch,
                    unit=unit,
                    department=form.cleaned_data["department"],
                    contact_type=form.cleaned_data["contact_type"],
                    display_label=form.cleaned_data["display_label"],
                    phone_number=form.cleaned_data["phone_number"],
                    alternate_phone_number=form.cleaned_data.get("alternate_phone_number", ""),
                    notes=form.cleaned_data.get("notes", ""),
                    setting_id=setting.pk,
                )
            except PermissionError as exc:
                raise PermissionDenied(str(exc)) from exc
            except IntegrityError:
                messages.error(
                    request,
                    "An active contact setting already exists for this branch, unit, department, and contact type.",
                )
            else:
                messages.success(request, "Exam contact setting updated.")
                return redirect("exams_invigilation:exam_contact_settings_list")
    else:
        initial = {
            "branch": setting.branch,
            "unit": setting.unit,
            "department": setting.department,
            "contact_type": setting.contact_type,
            "display_label": setting.display_label,
            "phone_number": setting.phone_number,
            "alternate_phone_number": setting.alternate_phone_number,
            "notes": setting.notes,
            "is_active": setting.is_active,
        }
        form = ExamInvigilationContactSettingForm(
            initial=initial,
            locked_scope=locked_scope,
            for_edit=True,
        )

    return render(
        request,
        "exams_invigilation/contact_settings/form.html",
        {
            "form": form,
            "heading": "Edit exam contact setting",
            "submit_label": "Save changes",
            "locked_scope": locked_scope,
            "setting": setting,
        },
    )


@login_required
@require_POST
def exam_contact_settings_archive(request, pk):
    _guard_manage_contacts(request.user)
    setting = _get_setting_or_403(request.user, pk)
    if not setting.is_active:
        messages.info(request, "This exam contact setting is already archived.")
        return redirect("exams_invigilation:exam_contact_settings_list")
    try:
        archive_exam_contact_setting(setting, request.user)
    except PermissionError as exc:
        raise PermissionDenied(str(exc)) from exc
    messages.success(request, f"Archived “{setting.display_label}”.")
    return redirect("exams_invigilation:exam_contact_settings_list")
