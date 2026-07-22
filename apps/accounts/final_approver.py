"""
Shared final approver helpers (SPEC-SELF-APPROVAL-H1A).

Supports alternate final approver selection when the HoU is the workflow
submitter/coordinator. Integration with workflow modules begins in SELF-H1B+.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import ValidationError
from django.db.models import Case, QuerySet, When

from apps.accounts.approval_candidates import extract_record_scope
from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import StaffProfile
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import get_effective_role_key, user_effective_role_in
from apps.catalog.leadership_course_scope import leadership_unit_label_matches

User = get_user_model()

TARGET_FINAL_APPROVER_LABEL = "Final Approver"

_ROLE_SENIORITY: dict[str, int] = {
    "HOU": 0,
    "HOD": 1,
    "ADMIN": 2,
    "SYSTEM_ADMIN": 2,
    "PROGRAM_COORDINATOR": 3,
    "DEPUTY_PC": 4,
    "LECTURER": 5,
}
_DEFAULT_ROLE_SENIORITY = 99


def _profile_branch(profile: StaffProfile) -> str:
    return normalize_branch_value(getattr(profile, "branch", None) or "")


def _user_display_sort_key(user: AbstractBaseUser) -> str:
    return (user.get_full_name() or user.username or user.email or "").strip().lower()


def _role_seniority_rank(user: AbstractBaseUser) -> int:
    role_key = (get_effective_role_key(user) or "").upper()
    return _ROLE_SENIORITY.get(role_key, _DEFAULT_ROLE_SENIORITY)


def _active_staff_users() -> QuerySet:
    return (
        User.objects.filter(is_active=True, staff_profile__isnull=False)
        .select_related("staff_profile", "staff_profile__role")
    )


def _profile_matches_record_branch_unit(profile: StaffProfile, branch: str, unit: str) -> bool:
    branch_norm = normalize_branch_value(branch)
    unit_strip = (unit or "").strip()
    if not branch_norm or not unit_strip:
        return False
    if not branches_equivalent(_profile_branch(profile), branch_norm):
        return False
    return leadership_unit_label_matches(unit_strip, profile.unit)


def get_workflow_submitter(record) -> AbstractBaseUser | None:
    """
    Resolve the workflow initiator/submitter for ``record``.

    ``FinalResultsOffering`` uses the course coordinator helper when available.
    """
    if record is None:
        return None

    if type(record).__name__ == "FinalResultsOffering":
        from apps.final_results.section_access import get_course_coordinator_for_offering

        return get_course_coordinator_for_offering(record)

    for attr in ("owner", "created_by", "submitted_by", "user"):
        user = getattr(record, attr, None)
        if user is not None:
            return user
    return None


def submitter_is_hou_for_record(
    submitter: AbstractBaseUser | None,
    record,
) -> bool:
    """True when ``submitter`` is an effective HoU aligned to the record branch + unit."""
    if not submitter or not getattr(submitter, "is_authenticated", False):
        return False
    if not user_effective_role_in(submitter, "HOU"):
        return False
    if not has_staff_profile(submitter):
        return False

    scope = extract_record_scope(record)
    if not scope.scope_ok:
        return False

    profile = submitter.staff_profile
    unit_strip = (scope.unit or "").strip()
    if not unit_strip:
        return False
    if not branches_equivalent(_profile_branch(profile), scope.branch):
        return False
    return leadership_unit_label_matches(unit_strip, profile.unit)


def record_requires_alternate_final_approver(
    record,
    submitter: AbstractBaseUser | None,
) -> bool:
    """v1: alternate final approver required when the submitter is HoU for the record scope."""
    return submitter_is_hou_for_record(submitter, record)


def final_approver_candidates_for_record(
    record,
    submitter: AbstractBaseUser | None,
    *,
    exclude_user_ids: frozenset[int] | set[int] | None = None,
    exclude_pc_user_id: int | None = None,
) -> QuerySet:
    """
    Active staff in the record branch + unit eligible to be the final approver.

    Excludes the submitter, optional extra IDs, and the assigned PC when provided.
    """
    scope = extract_record_scope(record)
    if not scope.scope_ok:
        return User.objects.none()

    unit_strip = (scope.unit or "").strip()
    if not unit_strip:
        return User.objects.none()

    excluded: set[int] = set(exclude_user_ids or ())
    if submitter is not None and getattr(submitter, "pk", None):
        excluded.add(submitter.pk)
    if exclude_pc_user_id:
        excluded.add(exclude_pc_user_id)

    matched: list[AbstractBaseUser] = []
    for user in _active_staff_users():
        profile = getattr(user, "staff_profile", None)
        if profile is None:
            continue
        if user.pk in excluded:
            continue
        if _profile_matches_record_branch_unit(profile, scope.branch, unit_strip):
            matched.append(user)

    if not matched:
        return User.objects.none()

    matched.sort(
        key=lambda user: (
            _role_seniority_rank(user),
            _user_display_sort_key(user),
            user.pk,
        )
    )
    ordered_ids = [user.pk for user in matched]
    preserving = Case(*[When(pk=pk, then=pos) for pos, pk in enumerate(ordered_ids)])
    return (
        User.objects.filter(pk__in=ordered_ids, is_active=True)
        .select_related("staff_profile", "staff_profile__role")
        .order_by(preserving)
    )


def validate_final_approver_selection(
    record,
    submitter: AbstractBaseUser | None,
    approver_user_id: int,
    *,
    pc_user_id: int | None = None,
) -> AbstractBaseUser:
    """
    Validate and return the selected final approver ``User``.

    Raises ``ValidationError`` with operational wording when invalid.
    """
    try:
        approver = User.objects.select_related("staff_profile").get(pk=approver_user_id)
    except User.DoesNotExist as exc:
        raise ValidationError("Select a valid final approver.") from exc

    if not approver.is_active:
        raise ValidationError("Selected final approver must be an active staff member.")

    if not has_staff_profile(approver):
        raise ValidationError("Selected final approver must have a staff profile.")

    if submitter is not None and approver.pk == submitter.pk:
        raise ValidationError(
            f"You cannot select yourself as {TARGET_FINAL_APPROVER_LABEL}. "
            "Choose another staff member from your branch and unit."
        )

    if pc_user_id and approver.pk == pc_user_id:
        raise ValidationError(
            f"The {TARGET_FINAL_APPROVER_LABEL} must be different from the Program Coordinator "
            "assigned to review this workflow."
        )

    scope = extract_record_scope(record)
    if not scope.scope_ok:
        raise ValidationError("Cannot assign a final approver until branch and unit scope are known.")

    unit_strip = (scope.unit or "").strip()
    if not unit_strip:
        raise ValidationError("Cannot assign a final approver until the unit scope is known.")

    profile = approver.staff_profile
    if not branches_equivalent(_profile_branch(profile), scope.branch):
        raise ValidationError(
            f"Selected {TARGET_FINAL_APPROVER_LABEL} must belong to the same branch as this workflow."
        )
    if not leadership_unit_label_matches(unit_strip, profile.unit):
        raise ValidationError(
            f"Selected {TARGET_FINAL_APPROVER_LABEL} must belong to the same unit as this workflow."
        )

    candidates = final_approver_candidates_for_record(
        record,
        submitter,
        exclude_pc_user_id=pc_user_id,
    )
    if not candidates.filter(pk=approver.pk).exists():
        raise ValidationError(f"Select a valid {TARGET_FINAL_APPROVER_LABEL} from the allowed list.")

    return approver
