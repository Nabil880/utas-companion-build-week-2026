"""
Certificates & Recognition: visibility and scoping (StaffProfile branch + unit/dept snapshots).

Branch boundary uses CertificateRequest.branch_snapshot only — not inferred from
unit_snapshot, department_snapshot, or requester profile at review time.
"""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import QuerySet

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import StaffProfile
from apps.accounts.role_policy import (
    has_staff_profile,
    user_may_access_certificates_module,
    user_may_create_certificate_request,
)
from apps.accounts.role_resolution import user_effective_role_in
from apps.dashboard.audit_scope import _normalize_unit

from .models import CertificateRequest


def _units_equivalent(norm_a: str, norm_b: str) -> bool:
    if not norm_a or not norm_b:
        return False
    return norm_a == norm_b or norm_a in norm_b or norm_b in norm_a


def get_user_branch(user: AbstractBaseUser | None) -> str:
    """Recognized UtasBranch value from the user's staff profile, or ""."""
    if not user or not getattr(user, "is_authenticated", False):
        return ""
    if getattr(user, "is_superuser", False):
        return ""
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return ""
    return normalize_branch_value(profile.branch)


def request_branch_matches_user(user: AbstractBaseUser, req: CertificateRequest) -> bool:
    """True when request.branch_snapshot matches the user's StaffProfile.branch."""
    req_branch = normalize_branch_value(req.branch_snapshot)
    if not req_branch:
        return False
    user_branch = get_user_branch(user)
    if not user_branch:
        return False
    return branches_equivalent(req_branch, user_branch)


def _request_visible_to_hou(user: AbstractBaseUser, req: CertificateRequest) -> bool:
    if not request_branch_matches_user(user, req):
        return False
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return False
    unit = (profile.unit or "").strip()
    return _units_equivalent(_normalize_unit(unit), _normalize_unit(req.unit_snapshot or ""))


def _request_visible_to_hod(user: AbstractBaseUser, req: CertificateRequest) -> bool:
    if not request_branch_matches_user(user, req):
        return False
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return False
    dept = (profile.department or "").strip().lower()
    snap = (req.department_snapshot or "").strip().lower()
    return bool(dept and snap and dept == snap)


def user_is_request_hou_reviewer(user: AbstractBaseUser, req: CertificateRequest) -> bool:
    """HoU may review when status and branch+unit scope match."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if req.status != CertificateRequest.Status.SUBMITTED_TO_HOU:
        return False
    if not user_effective_role_in(user, "HOU"):
        return False
    return _request_visible_to_hou(user, req)


def user_is_request_hod_reviewer(user: AbstractBaseUser, req: CertificateRequest) -> bool:
    """HoD may review when status and branch+department scope match."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if req.status != CertificateRequest.Status.HOU_APPROVED_PENDING_HOD:
        return False
    if not user_effective_role_in(user, "HOD"):
        return False
    return _request_visible_to_hod(user, req)


def visible_request_ids_for_org_scoped_roles(user: AbstractBaseUser) -> list[int]:
    """PKs of requests a HoU/HoD may see (branch + org match)."""
    if not has_staff_profile(user):
        return []

    role_keys: list[str] = []
    if user_effective_role_in(user, "HOU"):
        role_keys.append("HOU")
    if user_effective_role_in(user, "HOD"):
        role_keys.append("HOD")
    if not role_keys:
        return []

    user_branch = get_user_branch(user)
    if not user_branch:
        return []

    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return []

    hou_target = _normalize_unit((profile.unit or "").strip())
    hod_target_norm = (profile.department or "").strip().lower()

    out: list[int] = []
    for pk, branch_snap, unit_snap, dept_snap in CertificateRequest.objects.values_list(
        "pk", "branch_snapshot", "unit_snapshot", "department_snapshot"
    ).iterator():
        if not normalize_branch_value(branch_snap):
            continue
        if not branches_equivalent(branch_snap, user_branch):
            continue
        ok = False
        if "HOU" in role_keys and hou_target:
            ok = ok or _units_equivalent(hou_target, _normalize_unit(unit_snap or ""))
        if "HOD" in role_keys and hod_target_norm:
            ok = ok or (hod_target_norm == (dept_snap or "").strip().lower())
        if ok:
            out.append(pk)
    return out


def queryset_visible_to_user(user: AbstractBaseUser | None) -> QuerySet[CertificateRequest]:
    """List view queryset (ordered, no slice)."""
    qs = CertificateRequest.objects.all()
    if not user or not getattr(user, "is_authenticated", False):
        return qs.none()
    if user.is_superuser:
        return qs.order_by("-created_at")
    if not user_may_access_certificates_module(user):
        return qs.none()
    if user_effective_role_in(user, "HR") and not (
        user_effective_role_in(user, "HOU") or user_effective_role_in(user, "HOD")
    ):
        return qs.filter(created_by=user).order_by("-created_at")
    ids_hr = []
    if user_effective_role_in(user, "HR"):
        ids_hr = list(
            CertificateRequest.objects.filter(created_by=user).values_list("pk", flat=True)
        )
    ids_org = visible_request_ids_for_org_scoped_roles(user)
    merged = set(ids_hr) | set(ids_org)
    if not merged:
        return qs.none()
    return qs.filter(pk__in=merged).order_by("-created_at")


def user_can_view_certificate_request(user: AbstractBaseUser | None, req: CertificateRequest) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not user_may_access_certificates_module(user):
        return False
    if req.created_by_id == user.id:
        return True
    if user_effective_role_in(user, "HOU") and _request_visible_to_hou(user, req):
        return True
    if user_effective_role_in(user, "HOD") and _request_visible_to_hod(user, req):
        return True
    return False


def user_can_edit_certificate_request(user: AbstractBaseUser | None, req: CertificateRequest) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    allowed_status = {
        CertificateRequest.Status.DRAFT,
        CertificateRequest.Status.RETURNED_BY_HOU,
        CertificateRequest.Status.RETURNED_BY_HOD,
    }
    if req.status not in allowed_status:
        return False
    if user.is_superuser:
        return True
    if not user_may_create_certificate_request(user):
        return False
    return req.created_by_id == user.id


def user_can_submit_certificate_request(user: AbstractBaseUser | None, req: CertificateRequest) -> bool:
    return user_can_edit_certificate_request(user, req)


def user_can_hou_review_certificate(user: AbstractBaseUser | None, req: CertificateRequest) -> bool:
    """Approve or return when status is SUBMITTED_TO_HOU (same branch+unit HoU, or superuser)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if req.status != CertificateRequest.Status.SUBMITTED_TO_HOU:
        return False
    if user.is_superuser:
        return True
    return user_is_request_hou_reviewer(user, req)


def user_can_hod_review_certificate(user: AbstractBaseUser | None, req: CertificateRequest) -> bool:
    """Approve or return when status is HOU_APPROVED_PENDING_HOD (same branch+dept HoD, or superuser)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if req.status != CertificateRequest.Status.HOU_APPROVED_PENDING_HOD:
        return False
    if user.is_superuser:
        return True
    return user_is_request_hod_reviewer(user, req)


def certificates_dashboard_attention_count(user: AbstractBaseUser | None) -> int:
    """
    Badge count for dashboard tile: HR sees open work on own requests;
    HoU sees same-branch+unit SUBMITTED_TO_HOU; HoD sees same-branch+dept pending-HoD.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return 0
    if not user_may_access_certificates_module(user):
        return 0
    if user.is_superuser:
        return CertificateRequest.objects.filter(
            status__in=[
                CertificateRequest.Status.SUBMITTED_TO_HOU,
                CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
            ]
        ).count()

    n = 0
    if user_effective_role_in(user, "HR"):
        n += CertificateRequest.objects.filter(
            created_by=user,
            status__in=[
                CertificateRequest.Status.DRAFT,
                CertificateRequest.Status.RETURNED_BY_HOU,
                CertificateRequest.Status.RETURNED_BY_HOD,
            ],
        ).count()

    user_branch = get_user_branch(user)

    if user_effective_role_in(user, "HOU") and user_branch:
        try:
            profile = user.staff_profile
        except StaffProfile.DoesNotExist:
            profile = None
        if profile:
            hou_target = _normalize_unit((profile.unit or "").strip())
            for _rid, branch_snap, us, st in CertificateRequest.objects.values_list(
                "pk", "branch_snapshot", "unit_snapshot", "status"
            ).iterator():
                if st != CertificateRequest.Status.SUBMITTED_TO_HOU:
                    continue
                if not normalize_branch_value(branch_snap):
                    continue
                if not branches_equivalent(branch_snap, user_branch):
                    continue
                if _units_equivalent(hou_target, _normalize_unit(us or "")):
                    n += 1

    if user_effective_role_in(user, "HOD") and user_branch:
        try:
            profile = user.staff_profile
        except StaffProfile.DoesNotExist:
            profile = None
        if profile:
            hod_raw = (profile.department or "").strip()
            if hod_raw:
                for _rid, branch_snap, dept_snap, st in CertificateRequest.objects.values_list(
                    "pk", "branch_snapshot", "department_snapshot", "status"
                ).iterator():
                    if st != CertificateRequest.Status.HOU_APPROVED_PENDING_HOD:
                        continue
                    if not normalize_branch_value(branch_snap):
                        continue
                    if not branches_equivalent(branch_snap, user_branch):
                        continue
                    if hod_raw.lower() == (dept_snap or "").strip().lower():
                        n += 1

    return n


def hod_pending_dashboard_items(user: AbstractBaseUser | None):
    """HoD queue: HOU_APPROVED_PENDING_HOD same branch and department."""
    if not user or not getattr(user, "is_authenticated", False):
        return []
    if user.is_superuser:
        return []
    if not user_effective_role_in(user, "HOD"):
        return []
    if not has_staff_profile(user):
        return []
    user_branch = get_user_branch(user)
    if not user_branch:
        return []
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return []
    hod_raw = (profile.department or "").strip()
    if not hod_raw:
        return []

    rows = []
    for req in CertificateRequest.objects.filter(
        status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
        department_snapshot__iexact=hod_raw,
    ).select_related("created_by").order_by("-updated_at")[:50]:
        if not normalize_branch_value(req.branch_snapshot):
            continue
        if not branches_equivalent(req.branch_snapshot, user_branch):
            continue
        ts = req.updated_at
        rows.append(
            (
                ts,
                {
                    "type": "certificate_hod_inbox",
                    "certificate_request": req,
                },
            )
        )
    return rows


def requester_returned_dashboard_items(user: AbstractBaseUser | None):
    """HR/requester: returned requests needing revision and resubmit."""
    if not user or not getattr(user, "is_authenticated", False):
        return []
    if not user_may_create_certificate_request(user):
        return []
    rows = []
    for req in CertificateRequest.objects.filter(
        created_by=user,
        status__in=[
            CertificateRequest.Status.RETURNED_BY_HOU,
            CertificateRequest.Status.RETURNED_BY_HOD,
        ],
    ).select_related("created_by").order_by("-updated_at")[:50]:
        ts = req.updated_at
        rows.append(
            (
                ts,
                {
                    "type": "certificate_requester_returned",
                    "certificate_request": req,
                },
            )
        )
    return rows


def superuser_certificate_dashboard_items(user: AbstractBaseUser | None):
    """Superuser: pending HoU and HoD-stage reviews (override paths)."""
    if not user or not getattr(user, "is_authenticated", False) or not user.is_superuser:
        return []
    rows = []
    for req in CertificateRequest.objects.filter(
        status__in=[
            CertificateRequest.Status.SUBMITTED_TO_HOU,
            CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
        ]
    ).select_related("created_by").order_by("-updated_at")[:50]:
        rows.append(
            (
                req.updated_at,
                {
                    "type": "certificate_superuser_review",
                    "certificate_request": req,
                },
            )
        )
    return rows


def hou_submitted_dashboard_items(user: AbstractBaseUser | None):
    """
    (timestamp, payload dict) for dashboard My Tasks merge — SUBMITTED_TO_HOU same
    branch and unit as HoU only.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return []
    if user.is_superuser:
        return []
    if not user_effective_role_in(user, "HOU"):
        return []
    if not has_staff_profile(user):
        return []
    user_branch = get_user_branch(user)
    if not user_branch:
        return []
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return []
    hou_target = _normalize_unit((profile.unit or "").strip())
    if not hou_target:
        return []

    rows = []
    for req in CertificateRequest.objects.filter(
        status=CertificateRequest.Status.SUBMITTED_TO_HOU
    ).select_related("created_by").order_by("-updated_at")[:50]:
        if not normalize_branch_value(req.branch_snapshot):
            continue
        if not branches_equivalent(req.branch_snapshot, user_branch):
            continue
        if not _units_equivalent(hou_target, _normalize_unit(req.unit_snapshot or "")):
            continue
        ts = req.updated_at
        rows.append(
            (
                ts,
                {
                    "type": "certificate_hou_inbox",
                    "certificate_request": req,
                },
            )
        )
    return rows


def user_can_certificate_preview_docx(user: AbstractBaseUser | None, req: CertificateRequest) -> bool:
    """
    Generate or download a preview DOCX: HoU (same branch+unit, SUBMITTED_TO_HOU),
    HoD (same branch+department, HOU_APPROVED_PENDING_HOD), or superuser.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not user_can_view_certificate_request(user, req):
        return False
    if user.is_superuser:
        return True
    if req.status == CertificateRequest.Status.SUBMITTED_TO_HOU:
        return user_is_request_hou_reviewer(user, req)
    if req.status == CertificateRequest.Status.HOU_APPROVED_PENDING_HOD:
        return user_is_request_hod_reviewer(user, req)
    return False


def user_can_certificate_final_docx(user: AbstractBaseUser | None, req: CertificateRequest) -> bool:
    """Generate or download final DOCX when status is COMPLETED (scoped viewer rules)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if req.status != CertificateRequest.Status.COMPLETED:
        return False
    if not user_can_view_certificate_request(user, req):
        return False
    if user.is_superuser:
        return True
    if req.created_by_id == user.id:
        return True
    if user_effective_role_in(user, "HOU") and _request_visible_to_hou(user, req):
        return True
    if user_effective_role_in(user, "HOD") and _request_visible_to_hod(user, req):
        return True
    return False
