"""
Certificates & Recognition: visibility and scoping (uses StaffProfile + effective role).
Unit matching follows the same normalization idea as apps.dashboard.audit_scope.
"""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import QuerySet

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


def _request_visible_to_hou(user: AbstractBaseUser, req: CertificateRequest) -> bool:
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return False
    unit = (profile.unit or "").strip()
    return _units_equivalent(_normalize_unit(unit), _normalize_unit(req.unit_snapshot or ""))


def _request_visible_to_hod(user: AbstractBaseUser, req: CertificateRequest) -> bool:
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return False
    dept = (profile.department or "").strip().lower()
    snap = (req.department_snapshot or "").strip().lower()
    return bool(dept and snap and dept == snap)


def visible_request_ids_for_org_scoped_roles(user: AbstractBaseUser) -> list[int]:
    """PKs of requests a HoU/HoD may see (org match)."""
    if not has_staff_profile(user):
        return []

    role_keys: list[str] = []
    if user_effective_role_in(user, "HOU"):
        role_keys.append("HOU")
    if user_effective_role_in(user, "HOD"):
        role_keys.append("HOD")
    if not role_keys:
        return []

    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return []

    hou_target = _normalize_unit((profile.unit or "").strip())
    hod_target_norm = (profile.department or "").strip().lower()

    out: list[int] = []
    for pk, unit_snap, dept_snap in CertificateRequest.objects.values_list(
        "pk", "unit_snapshot", "department_snapshot"
    ).iterator():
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
    """Approve or return when status is SUBMITTED_TO_HOU (same-unit HoU, or superuser override)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if req.status != CertificateRequest.Status.SUBMITTED_TO_HOU:
        return False
    if user.is_superuser:
        return True
    if not user_effective_role_in(user, "HOU"):
        return False
    return _request_visible_to_hou(user, req)


def user_can_hod_review_certificate(user: AbstractBaseUser | None, req: CertificateRequest) -> bool:
    """Approve or return when status is HOU_APPROVED_PENDING_HOD (same-dept HoD, or superuser)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if req.status != CertificateRequest.Status.HOU_APPROVED_PENDING_HOD:
        return False
    if user.is_superuser:
        return True
    if not user_effective_role_in(user, "HOD"):
        return False
    return _request_visible_to_hod(user, req)


def certificates_dashboard_attention_count(user: AbstractBaseUser | None) -> int:
    """
    Badge count for dashboard tile: HR sees open work on own requests;
    HoU sees same-unit SUBMITTED_TO_HOU; HoD sees same-dept pending-HoD count (Phase 1 may be 0).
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

    if user_effective_role_in(user, "HOU"):
        try:
            profile = user.staff_profile
        except StaffProfile.DoesNotExist:
            profile = None
        if profile:
            hou_target = _normalize_unit((profile.unit or "").strip())
            for rid, us, st in CertificateRequest.objects.values_list(
                "pk", "unit_snapshot", "status"
            ).iterator():
                if st != CertificateRequest.Status.SUBMITTED_TO_HOU:
                    continue
                if _units_equivalent(hou_target, _normalize_unit(us or "")):
                    n += 1

    if user_effective_role_in(user, "HOD"):
        try:
            profile = user.staff_profile
        except StaffProfile.DoesNotExist:
            profile = None
        if profile:
            hod_raw = (profile.department or "").strip()
            if hod_raw:
                n += CertificateRequest.objects.filter(
                    status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
                    department_snapshot__iexact=hod_raw,
                ).count()

    return n


def hod_pending_dashboard_items(user: AbstractBaseUser | None):
    """HoD queue: HOU_APPROVED_PENDING_HOD same department."""
    if not user or not getattr(user, "is_authenticated", False):
        return []
    if user.is_superuser:
        return []
    if not user_effective_role_in(user, "HOD"):
        return []
    if not has_staff_profile(user):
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
    (timestamp, payload dict) for dashboard My Tasks merge — SUBMITTED_TO_HOU same unit as HoU only.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return []
    if user.is_superuser:
        return []
    if not user_effective_role_in(user, "HOU"):
        return []
    if not has_staff_profile(user):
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
    Generate or download a preview DOCX: HoU (same unit, SUBMITTED_TO_HOU),
    HoD (same department, HOU_APPROVED_PENDING_HOD), or superuser.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not user_can_view_certificate_request(user, req):
        return False
    if user.is_superuser:
        return True
    if req.status == CertificateRequest.Status.SUBMITTED_TO_HOU:
        return user_effective_role_in(user, "HOU") and _request_visible_to_hou(user, req)
    if req.status == CertificateRequest.Status.HOU_APPROVED_PENDING_HOD:
        return user_effective_role_in(user, "HOD") and _request_visible_to_hod(user, req)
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
