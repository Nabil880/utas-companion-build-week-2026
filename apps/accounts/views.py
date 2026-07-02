from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import render, redirect
from django.contrib import messages

from apps.auth_security.email_otp import (
    EmailOTPSendError,
    LOGIN_NO_EMAIL_MESSAGE,
    create_and_send_email_otp,
    email_otp_login_blocks_user_without_email,
    email_otp_login_required_for_user,
    stash_pending_email_otp_login,
)
from apps.auth_security.mfa_policy import (
    mfa_login_step_up_required,
    mfa_policy_mandates_enrollment,
    record_mfa_setup_required_event,
    set_mfa_setup_required_session,
)
from apps.auth_security.mfa_services import (
    record_mfa_event,
    stash_pending_mfa_login,
)
from apps.auth_security.models import AuthEmailOTPChallenge
from apps.auth_security.models import AuthSecurityEvent
from apps.auth_security.services import (
    GENERIC_LOGIN_FAILURE,
    check_login_allowed,
    record_login_failure,
    record_login_success,
)

from .models import Committee, CommitteeDefinition, CommitteeMembership, StaffProfile
from .role_policy import user_may_manage_committees
from .committee_definitions import (
    create_or_reuse_committee_from_definition,
    definitions_for_manager_scope,
)
from .committee_branch_scope import branches_equivalent, normalize_branch_value
from .utas_branches import branch_from_config_value
from .role_resolution import get_effective_role_key
from .utas_branches import UtasBranch

def login_view(request):
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        allowed, block_message = check_login_allowed(request, username)
        if not allowed:
            messages.error(request, block_message)
            return render(request, "accounts/login.html")
        user = authenticate(request, username=username, password=password)
        if user:
            if mfa_login_step_up_required(user):
                stash_pending_mfa_login(
                    request.session,
                    user,
                    backend="django.contrib.auth.backends.ModelBackend",
                )
                record_mfa_event(
                    AuthSecurityEvent.EVENT_MFA_VERIFICATION_REQUIRED,
                    request=request,
                    user=user,
                )
                return redirect("mfa_verify_login")
            if mfa_policy_mandates_enrollment(user):
                login(request, user, backend="django.contrib.auth.backends.ModelBackend")
                set_mfa_setup_required_session(request.session)
                record_mfa_setup_required_event(request=request, user=user)
                messages.warning(
                    request,
                    "Multi-factor authentication is required for your account before you can continue.",
                )
                return redirect("account_security")
            if email_otp_login_blocks_user_without_email(user):
                messages.error(request, LOGIN_NO_EMAIL_MESSAGE)
                return render(request, "accounts/login.html")
            if email_otp_login_required_for_user(user):
                try:
                    challenge = create_and_send_email_otp(
                        user,
                        AuthEmailOTPChallenge.PURPOSE_LOGIN_STEP_UP,
                        request=request,
                    )
                    stash_pending_email_otp_login(
                        request.session,
                        user,
                        challenge,
                        backend="django.contrib.auth.backends.ModelBackend",
                    )
                    return redirect("email_otp_verify_login")
                except EmailOTPSendError as exc:
                    messages.error(request, str(exc))
                    return render(request, "accounts/login.html")
            return _complete_login_after_auth(request, user, username=username)
        record_login_failure(request, username)
        messages.error(request, GENERIC_LOGIN_FAILURE)
    return render(request, "accounts/login.html")


def _complete_login_after_auth(request, user, *, username: str = ""):
    """Finish login after password (and MFA when required) succeed."""
    record_login_success(request, username or user.username, user)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    if not user.has_usable_password():
        return redirect("set_password")
    next_url = request.GET.get("next") or request.POST.get("next")
    if next_url:
        return redirect(next_url)
    return redirect("dashboard_home")


@login_required
def set_password_view(request):
    if request.user.has_usable_password():
        return redirect("dashboard_home")
    if request.method == "POST":
        new = request.POST.get("new_password", "").strip()
        confirm = request.POST.get("confirm_password", "").strip()
        if not new or len(new) < 8:
            messages.error(request, "Password must be at least 8 characters.")
            return render(request, "accounts/set_password.html")
        if new != confirm:
            messages.error(request, "Passwords do not match.")
            return render(request, "accounts/set_password.html")
        try:
            validate_password(new, user=request.user)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return render(request, "accounts/set_password.html")
        request.user.set_password(new)
        request.user.save()
        # With multiple auth backends, login() requires the backend that will validate future logins
        login(request, request.user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, "Password set. You can now use it to log in.")
        return redirect("dashboard_home")
    return render(request, "accounts/set_password.html")


@login_required
def logout_view(request):
    logout(request)
    return redirect("login")


def _committee_manager_scope(user):
    if user.is_superuser:
        return {"mode": "ALL"}
    profile = StaffProfile.objects.select_related("role").filter(user=user).first()
    if not profile:
        return None
    role_key = get_effective_role_key(user)
    if role_key == "HOU":
        return {
            "mode": "UNIT",
            "branch": (profile.branch or "").strip(),
            "unit": (profile.unit or "").strip(),
        }
    if role_key == "HOD":
        return {
            "mode": "DEPARTMENT",
            "branch": (profile.branch or "").strip(),
            "department": (profile.department or "").strip(),
        }
    return None


def _scope_filter_for_manager(scope):
    if not scope or scope.get("mode") == "ALL":
        return {}
    branch = (scope.get("branch") or "").strip()
    if scope["mode"] == "UNIT":
        filt = {
            "scope_level": "UNIT",
            "unit": scope.get("unit", ""),
        }
        if branch:
            filt["branch__iexact"] = branch
        else:
            filt["branch"] = ""
        return filt
    if scope["mode"] == "DEPARTMENT":
        filt = {
            "scope_level": "DEPARTMENT",
            "department": scope.get("department", ""),
        }
        if branch:
            filt["branch__iexact"] = branch
        else:
            filt["branch"] = ""
        return filt
    return {}


def _manageable_committees_for_user(user, scope):
    qs = Committee.objects.filter(active=True).select_related("definition").prefetch_related(
        "memberships__staff_profile__user"
    )
    if scope and scope.get("mode") != "ALL":
        qs = qs.filter(**_scope_filter_for_manager(scope))
    return qs.order_by("name", "branch", "unit", "department")


def _eligible_staff_profiles_for_scope(scope):
    qs = StaffProfile.objects.select_related("user").order_by("name")
    if not scope or scope.get("mode") == "ALL":
        return qs
    branch = (scope.get("branch") or "").strip()
    if scope["mode"] == "UNIT":
        filt = {"unit": scope.get("unit", "")}
        if branch:
            filt["branch__iexact"] = branch
        else:
            filt["branch"] = ""
        return qs.filter(**filt)
    if scope["mode"] == "DEPARTMENT":
        filt = {"department": scope.get("department", "")}
        if branch:
            filt["branch__iexact"] = branch
        else:
            filt["branch"] = ""
        return qs.filter(**filt)
    return qs.none()


def _committee_org_dropdown_context():
    """
    Distinct branch / unit / department from staff profiles for committee scope dropdowns.
    Branch list merges UtasBranch choices so the dropdown is never empty on a fresh DB.
    """
    rows = StaffProfile.objects.values_list("branch", "unit", "department")
    branches = set()
    units_by_branch = {}
    depts_by_branch = {}
    all_units = set()
    all_departments = set()
    for branch, unit, department in rows:
        if branch:
            branches.add(branch)
        if unit:
            all_units.add(unit)
        if department:
            all_departments.add(department)
        if branch and unit:
            units_by_branch.setdefault(branch, set()).add(unit)
        if branch and department:
            depts_by_branch.setdefault(branch, set()).add(department)

    canonical_branches = {c.value for c in UtasBranch}
    branches |= canonical_branches

    def sort_str(xs):
        return sorted(xs, key=lambda x: (x or "").lower())

    return {
        "staff_branch_choices": sort_str(branches),
        "staff_unit_choices": sort_str(all_units),
        "staff_department_choices": sort_str(all_departments),
        "units_by_branch": {b: sort_str(vs) for b, vs in units_by_branch.items()},
        "departments_by_branch": {b: sort_str(vs) for b, vs in depts_by_branch.items()},
    }


def _normalize_committee_scope_fields(scope_level, branch, unit, department):
    """Clear fields that do not apply to the chosen scope level (full-access managers)."""
    unit = (unit or "").strip()
    department = (department or "").strip()
    branch = (branch or "").strip()
    if scope_level == "UNIT":
        return branch, unit, ""
    if scope_level == "DEPARTMENT":
        return branch, "", department
    if scope_level == "BRANCH":
        return branch, "", ""
    if scope_level == "COLLEGE":
        return branch, "", department
    return branch, unit, department


def _validate_committee_org_post(scope_level, branch, unit, department, org_ctx):
    """
    Ensure posted branch/unit/department match staff profile data and pair rules
    (superuser / full-access form only; org_ctx from _committee_org_dropdown_context).
    """
    allowed_branches = set(org_ctx["staff_branch_choices"])
    allowed_units = set(org_ctx["staff_unit_choices"])
    allowed_depts = set(org_ctx["staff_department_choices"])
    canonical_branch = branch_from_config_value(branch) or branch
    if branch and branch not in allowed_branches and canonical_branch not in allowed_branches:
        return "Invalid branch selection."
    if unit and unit not in allowed_units:
        return "Invalid unit selection."
    if department and department not in allowed_depts:
        return "Invalid department selection."

    def profiles_for_branch_unit():
        for profile in StaffProfile.objects.filter(unit=unit):
            profile_branch = branch_from_config_value(profile.branch) or profile.branch
            if (profile_branch or "").casefold() == (canonical_branch or "").casefold():
                return True
        return False

    def profiles_for_branch_department():
        for profile in StaffProfile.objects.filter(department=department):
            profile_branch = branch_from_config_value(profile.branch) or profile.branch
            if (profile_branch or "").casefold() == (canonical_branch or "").casefold():
                return True
        return False

    if scope_level == "UNIT":
        if not branch or not unit:
            return "Select branch and unit for a unit-scoped committee."
        if not profiles_for_branch_unit():
            return "No staff profile matches the selected branch and unit."
    elif scope_level == "DEPARTMENT":
        if not branch or not department:
            return "Select branch and department for a department-scoped committee."
        if not profiles_for_branch_department():
            return "No staff profile matches the selected branch and department."
    elif scope_level == "BRANCH":
        if not branch:
            return "Select a branch for a branch-scoped committee."
    elif scope_level == "COLLEGE":
        if not department:
            return "Select a department for a college-scoped committee."
        if branch:
            if not profiles_for_branch_department():
                return "No staff profile matches the selected branch and department."
        else:
            if not StaffProfile.objects.filter(department=department).exists():
                return "No staff profile matches the selected department."

    return None


def _user_may_manage_committee(user, committee, scope):
    if user.is_superuser:
        return True
    if not committee or not scope:
        return False
    if scope.get("mode") == "UNIT":
        return (
            committee.scope_level == "UNIT"
            and branches_equivalent(committee.branch, scope.get("branch", ""))
            and (committee.unit or "") == scope.get("unit", "")
        )
    if scope.get("mode") == "DEPARTMENT":
        return (
            committee.scope_level == "DEPARTMENT"
            and branches_equivalent(committee.branch, scope.get("branch", ""))
            and (committee.department or "") == scope.get("department", "")
        )
    return False


@login_required
def committee_management_view(request):
    if not user_may_manage_committees(request.user):
        raise PermissionDenied("You do not have access to committee management.")
    scope = _committee_manager_scope(request.user)
    if not scope:
        raise PermissionDenied("You do not have access to committee management.")

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        committee_id = (request.POST.get("committee_id") or "").strip()
        committee = Committee.objects.filter(pk=committee_id).first() if committee_id else None

        if action == "create_committee":
            creation_mode = (request.POST.get("creation_mode") or "definition").strip().lower()
            definition_id = (request.POST.get("committee_definition_id") or "").strip()
            name = (request.POST.get("committee_name") or "").strip()
            scope_level = (request.POST.get("scope_level") or "").strip().upper()
            branch = (request.POST.get("branch") or "").strip()
            unit = (request.POST.get("unit") or "").strip()
            department = (request.POST.get("department") or "").strip()

            if scope.get("mode") == "ALL":
                if creation_mode == "custom":
                    if not name:
                        messages.error(request, "Enter a custom committee name.")
                        return redirect("committee_management")
                    if scope_level not in {"UNIT", "DEPARTMENT", "COLLEGE", "BRANCH"}:
                        messages.error(request, "Select a valid committee scope.")
                        return redirect("committee_management")
                    branch, unit, department = _normalize_committee_scope_fields(
                        scope_level, branch, unit, department
                    )
                    org_ctx = _committee_org_dropdown_context()
                    val = _validate_committee_org_post(scope_level, branch, unit, department, org_ctx)
                    if val:
                        messages.error(request, val)
                        return redirect("committee_management")
                    canonical_branch = normalize_branch_value(branch)
                    _, created = Committee.objects.get_or_create(
                        name=name,
                        scope_level=scope_level,
                        branch=canonical_branch,
                        unit=unit,
                        department=department,
                        defaults={"active": True, "created_by": request.user},
                    )
                    if created:
                        messages.success(request, f"{name} was added.")
                    else:
                        messages.info(request, f"{name} already exists in that scope.")
                    return redirect("committee_management")

                if not definition_id:
                    messages.error(request, "Select a committee from the catalog.")
                    return redirect("committee_management")
                if scope_level not in {"UNIT", "DEPARTMENT", "COLLEGE", "BRANCH"}:
                    messages.error(request, "Select a valid committee scope.")
                    return redirect("committee_management")
                branch, unit, department = _normalize_committee_scope_fields(
                    scope_level, branch, unit, department
                )
                org_ctx = _committee_org_dropdown_context()
                val = _validate_committee_org_post(scope_level, branch, unit, department, org_ctx)
                if val:
                    messages.error(request, val)
                    return redirect("committee_management")
            elif scope.get("mode") == "UNIT":
                scope_level = "UNIT"
                branch = scope.get("branch", "")
                unit = scope.get("unit", "")
                department = ""
                if not definition_id:
                    messages.error(request, "Select a committee from the catalog.")
                    return redirect("committee_management")
            elif scope.get("mode") == "DEPARTMENT":
                scope_level = "DEPARTMENT"
                branch = scope.get("branch", "")
                department = scope.get("department", "")
                unit = ""
                if not definition_id:
                    messages.error(request, "Select a committee from the catalog.")
                    return redirect("committee_management")
            else:
                messages.error(request, "Unknown manager scope.")
                return redirect("committee_management")

            definition = CommitteeDefinition.objects.filter(pk=definition_id, active=True).first()
            if not definition:
                messages.error(request, "Select a valid committee from the catalog.")
                return redirect("committee_management")

            allowed_definitions = {str(item.pk) for item in definitions_for_manager_scope(scope)}
            if scope.get("mode") != "ALL" and definition_id not in allowed_definitions:
                messages.error(request, "That committee is not available for your scope.")
                return redirect("committee_management")

            canonical_branch = normalize_branch_value(branch)
            committee, created, linked_legacy = create_or_reuse_committee_from_definition(
                definition=definition,
                scope_level=scope_level,
                branch=canonical_branch,
                unit=unit,
                department=department,
                created_by=request.user,
            )
            if created:
                messages.success(request, f"{committee.name} was added from the catalog.")
            elif linked_legacy:
                messages.success(
                    request,
                    f"Existing committee “{committee.name}” was linked to the catalog entry.",
                )
            else:
                messages.info(request, f"{committee.name} already exists in your scope.")
            return redirect("committee_management")

        if action == "assign" and committee:
            if not _user_may_manage_committee(request.user, committee, scope):
                raise PermissionDenied("You may not manage that committee.")
            staff_profile_id = (request.POST.get("staff_profile_id") or "").strip()
            membership_role = (request.POST.get("membership_role") or "MEMBER").strip().upper()
            profile = StaffProfile.objects.filter(pk=staff_profile_id).first() if staff_profile_id else None
            if not profile:
                messages.error(request, "Select a staff member.")
            elif membership_role not in {"MEMBER", "HEAD"}:
                messages.error(request, "Select a valid committee role.")
            else:
                CommitteeMembership.objects.update_or_create(
                    committee=committee,
                    staff_profile=profile,
                    defaults={"role": membership_role},
                )
                messages.success(request, f"{profile.name} was assigned to {committee.name}.")
            return redirect("committee_management")

        if action == "remove":
            membership_id = (request.POST.get("membership_id") or "").strip()
            membership = CommitteeMembership.objects.select_related("committee", "staff_profile").filter(pk=membership_id).first()
            if membership:
                if not _user_may_manage_committee(request.user, membership.committee, scope):
                    raise PermissionDenied("You may not manage that committee.")
                committee_name = membership.committee.name
                staff_name = membership.staff_profile.name
                membership.delete()
                messages.success(request, f"{staff_name} was removed from {committee_name}.")
            return redirect("committee_management")

        if action == "delete_committee" and committee:
            if not _user_may_manage_committee(request.user, committee, scope):
                raise PermissionDenied("You may not manage that committee.")
            committee_name = str(committee.name)
            committee.delete()
            messages.success(request, f"{committee_name} was removed.")
            return redirect("committee_management")

        messages.error(request, "Unknown committee action.")
        return redirect("committee_management")

    committees = _manageable_committees_for_user(request.user, scope)
    staff_profiles = _eligible_staff_profiles_for_scope(scope)
    org_ctx = _committee_org_dropdown_context()
    return render(
        request,
        "accounts/committee_management.html",
        {
            "committees": committees,
            "staff_profiles": staff_profiles,
            "membership_roles": CommitteeMembership.ROLE_CHOICES,
            "committee_scope_choices": Committee.SCOPE_LEVEL_CHOICES,
            "manager_scope": scope,
            "staff_branch_choices": org_ctx["staff_branch_choices"],
            "committee_definitions": definitions_for_manager_scope(scope),
            "committee_org": {
                "unitsByBranch": org_ctx["units_by_branch"],
                "deptsByBranch": org_ctx["departments_by_branch"],
                "allDepartments": org_ctx["staff_department_choices"],
            },
        },
    )
