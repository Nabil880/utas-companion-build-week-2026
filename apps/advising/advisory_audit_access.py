from __future__ import annotations

from apps.accounts.models import StaffProfile, UserRole
from apps.accounts.role_resolution import get_effective_role_key
from apps.accounts.staff_org import resolve_unit_for_org_chart

from .projection_services import projection_request_scope_for_user

EXCLUDED_ADVISOR_ROLE_KEYS = frozenset({"HOU", "HOD", "VC", "AVC"})


def collect_user_role_keys(user) -> set[str]:
    keys: set[str] = set()
    if not user or not getattr(user, "is_authenticated", False):
        return keys
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        profile = None
    if profile is not None and profile.role_id:
        keys.add(profile.role.key)
    for ur in UserRole.objects.filter(user=user).select_related("role"):
        if ur.role_id:
            keys.add(ur.role.key)
    return keys


def user_is_excluded_advisor_candidate(user) -> bool:
    return bool(collect_user_role_keys(user) & EXCLUDED_ADVISOR_ROLE_KEYS)


def advisory_audit_scope_for_user(user) -> dict[str, str]:
    """
    Unit scope for advisory audit listing (mirrors registrar projection scope labels).
    Superusers without a unit see all units (empty target_unit filter).
    """
    scope = projection_request_scope_for_user(user)
    profile = StaffProfile.objects.filter(user=user).only("unit").first()
    unit = resolve_unit_for_org_chart((profile.unit or "").strip()) if profile else ""

    if user and getattr(user, "is_superuser", False) and not unit:
        return {
            **scope,
            "scope_level": "UNIT",
            "target_unit": "",
            "label": "All units",
        }

    if scope.get("scope_level") != "UNIT" or not scope.get("target_unit"):
        return {
            "role": get_effective_role_key(user) or "",
            "scope_level": "UNIT",
            "target_unit": unit,
            "target_department": "",
            "label": unit or "Unit scope",
        }

    resolved_target = resolve_unit_for_org_chart((scope.get("target_unit") or "").strip())
    return {
        **scope,
        "target_unit": resolved_target or unit,
        "label": resolved_target or scope.get("label") or unit or "Unit scope",
    }
