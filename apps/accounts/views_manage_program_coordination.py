"""HoU Manage Program Coordination page (SPEC-LEAD RESET-B1)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render

from apps.accounts.models import Role
from apps.accounts.program_coordination import (
    build_coordination_warnings,
    filter_staff_rows,
    get_staff_profile_for_management_edit,
    required_role_keys_present,
    resolve_manage_program_coordination_scope,
    specialization_choices_for_scope,
    staff_profiles_for_management_scope,
    unit_choices_for_branch,
    update_staff_program_coordination_profile,
    user_may_access_manage_program_coordination_page,
)
from apps.accounts.utas_branches import UtasBranch


@login_required
def manage_program_coordination_view(request):
    if not user_may_access_manage_program_coordination_page(request.user):
        raise PermissionDenied("You do not have access to Manage Program Coordination.")

    scope = resolve_manage_program_coordination_scope(request.user, request)
    if scope is None:
        raise PermissionDenied("You do not have access to Manage Program Coordination.")

    branch = scope.get("branch") or ""
    unit = scope.get("unit") or ""
    scope_mode = scope.get("mode") or ""

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "select_scope":
            selected_branch = (request.POST.get("branch") or "").strip()
            selected_unit = (request.POST.get("unit") or "").strip()
            return redirect(
                f"{request.path}?branch={selected_branch}&unit={selected_unit}"
            )

        if action == "update_staff":
            post_scope = resolve_manage_program_coordination_scope(request.user, request)
            if post_scope is None or post_scope.get("mode") == "SELECT":
                raise PermissionDenied("Select a branch and unit before saving.")

            save_branch = post_scope["branch"]
            save_unit = post_scope["unit"]
            try:
                staff_user_id = int(request.POST.get("staff_user_id") or "0")
            except (TypeError, ValueError):
                messages.error(request, "Invalid staff member.")
                return redirect(_redirect_url(request, save_branch, save_unit, scope_mode))

            role_raw = (request.POST.get("role_id") or "").strip()
            specialization = (request.POST.get("specialization") or "").strip()

            try:
                profile = get_staff_profile_for_management_edit(
                    request.user,
                    staff_user_id,
                    save_branch,
                    save_unit,
                )
                role = None
                if role_raw:
                    role = Role.objects.filter(pk=int(role_raw)).first()
                    if role is None:
                        raise ValidationError("Select a valid role.")
                update_staff_program_coordination_profile(
                    actor=request.user,
                    staff_profile=profile,
                    role=role,
                    specialization=specialization,
                    branch=save_branch,
                    unit=save_unit,
                )
            except ValidationError as exc:
                if hasattr(exc, "message_dict"):
                    for msg in exc.message_dict.values():
                        messages.error(request, msg[0] if isinstance(msg, list) else msg)
                else:
                    messages.error(request, exc.messages[0])
            except PermissionDenied as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f"Updated {profile.name}.")
            return redirect(_redirect_url(request, save_branch, save_unit, scope_mode))

    staff_rows = []
    specialization_choices: list[str] = []
    role_choices = Role.objects.order_by("name")
    warnings = []
    role_keys_present = required_role_keys_present()

    filter_q = (request.GET.get("q") or "").strip()
    filter_spec = (request.GET.get("specialization") or "").strip()
    filter_role = (request.GET.get("role") or "").strip()

    if branch and unit and scope_mode in {"HOU", "SELECTED"}:
        all_profiles = staff_profiles_for_management_scope(branch, unit)
        staff_rows = filter_staff_rows(
            all_profiles,
            query=filter_q,
            specialization=filter_spec,
            role_key=filter_role,
        )
        specialization_choices = specialization_choices_for_scope(branch, unit)
        warnings = build_coordination_warnings(branch, unit)

    unit_choices = unit_choices_for_branch(branch) if branch else []
    return render(
        request,
        "accounts/manage_program_coordination.html",
        {
            "scope_mode": scope_mode,
            "branch": branch,
            "unit": unit,
            "staff_rows": staff_rows,
            "specialization_choices": specialization_choices,
            "role_choices": role_choices,
            "warnings": warnings,
            "role_keys_present": role_keys_present,
            "filter_q": filter_q,
            "filter_spec": filter_spec,
            "filter_role": filter_role,
            "staff_branch_choices": UtasBranch.choices,
            "unit_choices": unit_choices,
        },
    )


def _redirect_url(request, branch: str, unit: str, scope_mode: str) -> str:
    base = request.path
    params = []
    if scope_mode == "SELECTED" and branch and unit:
        params.append(f"branch={branch}")
        params.append(f"unit={unit}")
    for key in ("q", "specialization", "role"):
        value = (request.GET.get(key) or request.POST.get(key) or "").strip()
        if value:
            from urllib.parse import quote

            params.append(f"{key}={quote(value)}")
    if params:
        return f"{base}?{'&'.join(params)}"
    return base
