from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import StaffProfile
from apps.exams_invigilation import permissions as perm
from apps.exams_invigilation.models import ExamInvigilationContactSetting
from apps.final_year_projects.org import units_equivalent
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log


@dataclass(frozen=True)
class ContactSettingScope:
    branch: str
    unit: str
    department: str = ""


def _profile(user: AbstractBaseUser | None) -> StaffProfile | None:
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return getattr(user, "staff_profile", None)


def _normalize_department(department: str | None) -> str:
    return (department or "").strip()


def _scope_matches_user(user: AbstractBaseUser, branch: str, unit: str) -> bool:
    if user.is_superuser:
        return True
    profile = _profile(user)
    if not profile or not perm.user_is_assessment_committee_head(user):
        return False
    profile_branch = normalize_branch_value(profile.branch)
    setting_branch = normalize_branch_value(branch)
    if not profile_branch or not setting_branch:
        return False
    if not branches_equivalent(profile_branch, setting_branch):
        return False
    return units_equivalent(profile.unit, unit)


def get_manageable_contact_scope_for_user(user: AbstractBaseUser) -> ContactSettingScope | None:
    """Return branch/unit scope for AC Head; superuser has no single scope (manage all)."""
    if not user or not getattr(user, "is_authenticated", False):
        return None
    if user.is_superuser:
        return None
    profile = _profile(user)
    if not profile or not perm.user_is_assessment_committee_head(user):
        return None
    branch = normalize_branch_value(profile.branch)
    unit = (profile.unit or "").strip()
    if not branch or not unit:
        return None
    return ContactSettingScope(
        branch=branch,
        unit=unit,
        department=_normalize_department(profile.department),
    )


def user_can_manage_exam_contact_settings(
    user: AbstractBaseUser,
    branch: str,
    unit: str,
    department: str | None = None,
) -> bool:
    del department  # stored on setting; not primary AC Head gate in INV-R2A
    if not user or not getattr(user, "is_authenticated", False):
        return False
    return _scope_matches_user(user, branch, unit)


def user_may_access_contact_settings_management(user: AbstractBaseUser) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    return get_manageable_contact_scope_for_user(user) is not None


def visible_contact_settings_for_user(user: AbstractBaseUser):
    qs = ExamInvigilationContactSetting.objects.select_related("created_by", "updated_by").order_by(
        "branch",
        "unit",
        "department",
        "contact_type",
        "-is_active",
        "-updated_at",
    )
    if user.is_superuser:
        return qs
    scope = get_manageable_contact_scope_for_user(user)
    if not scope:
        return qs.none()
    branch = normalize_branch_value(scope.branch) or scope.branch
    unit = (scope.unit or "").strip()
    return qs.filter(branch=branch, unit=unit)


def user_may_manage_contact_setting(user: AbstractBaseUser, setting: ExamInvigilationContactSetting) -> bool:
    return user_can_manage_exam_contact_settings(user, setting.branch, setting.unit, setting.department)


def _audit_scope_for_setting(setting: ExamInvigilationContactSetting) -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=normalize_branch_value(setting.branch),
        unit=(setting.unit or "").strip(),
        department=_normalize_department(setting.department),
    )


def _setting_audit_payload(setting: ExamInvigilationContactSetting) -> dict:
    return {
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


def get_active_exam_contact_setting(
    branch: str,
    unit: str,
    department: str,
    contact_type: str,
) -> ExamInvigilationContactSetting | None:
    return (
        ExamInvigilationContactSetting.objects.filter(
            branch=normalize_branch_value(branch) or branch,
            unit=(unit or "").strip(),
            department=_normalize_department(department),
            contact_type=contact_type,
            is_active=True,
        )
        .order_by("-updated_at", "-id")
        .first()
    )


@transaction.atomic
def create_or_update_exam_contact_setting(
    *,
    user: AbstractBaseUser,
    branch: str,
    unit: str,
    department: str,
    contact_type: str,
    display_label: str,
    phone_number: str,
    alternate_phone_number: str = "",
    notes: str = "",
    setting_id: int | None = None,
) -> ExamInvigilationContactSetting:
    branch = normalize_branch_value(branch) or (branch or "").strip()
    unit = (unit or "").strip()
    department = _normalize_department(department)
    if not user_can_manage_exam_contact_settings(user, branch, unit, department):
        raise PermissionError("You do not have permission to manage exam contact settings for this scope.")

    before_payload = None
    if setting_id:
        setting = ExamInvigilationContactSetting.objects.select_for_update().get(pk=setting_id)
        if not user_can_manage_exam_contact_settings(user, setting.branch, setting.unit, setting.department):
            raise PermissionError("You do not have permission to manage this exam contact setting.")
        before_payload = _setting_audit_payload(setting)
        action = "EXAM_CONTACT_SETTING_UPDATED"
    else:
        setting = ExamInvigilationContactSetting()
        action = "EXAM_CONTACT_SETTING_CREATED"

    setting.branch = branch
    setting.unit = unit
    setting.department = department
    setting.contact_type = contact_type
    setting.display_label = (display_label or "").strip()
    setting.phone_number = (phone_number or "").strip()
    setting.alternate_phone_number = (alternate_phone_number or "").strip()
    setting.notes = (notes or "").strip()
    setting.is_active = True
    setting.updated_by = user
    if not setting.pk:
        setting.created_by = user
    setting.save()

    create_audit_log(
        user,
        action,
        "ExamInvigilationContactSetting",
        setting.pk,
        before=before_payload,
        after=_setting_audit_payload(setting),
        scope=_audit_scope_for_setting(setting),
    )
    return setting


@transaction.atomic
def archive_exam_contact_setting(
    setting: ExamInvigilationContactSetting,
    user: AbstractBaseUser,
) -> ExamInvigilationContactSetting:
    setting = ExamInvigilationContactSetting.objects.select_for_update().get(pk=setting.pk)
    if not user_can_manage_exam_contact_settings(user, setting.branch, setting.unit, setting.department):
        raise PermissionError("You do not have permission to archive this exam contact setting.")
    before_payload = _setting_audit_payload(setting)
    setting.is_active = False
    setting.updated_by = user
    setting.save(update_fields=["is_active", "updated_by", "updated_at"])
    create_audit_log(
        user,
        "EXAM_CONTACT_SETTING_ARCHIVED",
        "ExamInvigilationContactSetting",
        setting.pk,
        before=before_payload,
        after=_setting_audit_payload(setting),
        scope=_audit_scope_for_setting(setting),
    )
    return setting
