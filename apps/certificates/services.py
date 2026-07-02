from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.workflows.audit_log import create_audit_log

from .certificate_catalog import validate_recipients_for_submit, validate_request_fields_for_submit
from .models import CertificateActionLog, CertificateRequest
from .reviewer_saved_signature import (
    attach_hod_signature_for_approval,
    attach_hou_signature_for_approval,
)


class CertificateTransitionError(Exception):
    """Invalid status transition or missing required data for a certificate request."""


def _audit_workflow(actor, action: str, entity_id: int, *, before=None, after=None):
    create_audit_log(
        actor,
        action,
        "CertificateRequest",
        entity_id,
        before=before,
        after=after,
    )


def org_snapshot_from_user(user):
    """Return (unit_snapshot, department_snapshot) from StaffProfile or blanks."""
    if not getattr(user, "is_authenticated", False):
        return "", ""
    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return "", ""
    return (profile.unit or "").strip(), (profile.department or "").strip()


def log_certificate_action(request: CertificateRequest, actor, action: str, **kwargs):
    CertificateActionLog.objects.create(
        request=request,
        actor=actor,
        action=action,
        from_status=kwargs.get("from_status", ""),
        to_status=kwargs.get("to_status", ""),
        remarks=kwargs.get("remarks", ""),
    )


def submit_request_to_hou(request: CertificateRequest, user) -> None:
    """HR/requester: DRAFT, RETURNED_BY_HOU, or RETURNED_BY_HOD → SUBMITTED_TO_HOU."""
    allowed = {
        CertificateRequest.Status.DRAFT,
        CertificateRequest.Status.RETURNED_BY_HOU,
        CertificateRequest.Status.RETURNED_BY_HOD,
    }
    if request.status not in allowed:
        raise CertificateTransitionError(
            "This request cannot be submitted to the Head of Unit in its current status."
        )
    prev = request.status
    request.status = CertificateRequest.Status.SUBMITTED_TO_HOU
    request.current_assignee = None
    request.save(update_fields=["status", "current_assignee", "updated_at"])
    log_certificate_action(
        request,
        user,
        "SUBMITTED_TO_HOU",
        from_status=prev,
        to_status=CertificateRequest.Status.SUBMITTED_TO_HOU,
    )
    _audit_workflow(
        user,
        "CERTIFICATE_REQUEST_SUBMITTED",
        request.pk,
        before={"status": prev},
        after={"status": request.status, "reference_number": request.reference_number},
    )


def hou_approve(request: CertificateRequest, user, *, superuser_override: bool = False) -> None:
    """HoU: SUBMITTED_TO_HOU → HOU_APPROVED_PENDING_HOD."""
    if request.status != CertificateRequest.Status.SUBMITTED_TO_HOU:
        raise CertificateTransitionError("Head of Unit approval is not available for this status.")
    sig_err = attach_hou_signature_for_approval(user, request)
    if sig_err:
        raise CertificateTransitionError(sig_err)
    prev = request.status
    now = timezone.now()
    request.status = CertificateRequest.Status.HOU_APPROVED_PENDING_HOD
    request.hou_reviewer = user
    request.hou_approved_at = now
    request.current_assignee = None
    request.save(
        update_fields=[
            "status",
            "hou_reviewer",
            "hou_approved_at",
            "hou_signature_image",
            "current_assignee",
            "updated_at",
        ]
    )
    log_certificate_action(
        request,
        user,
        "HOU_APPROVED",
        from_status=prev,
        to_status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
    )
    after = {
        "status": request.status,
        "hou_approved_at": request.hou_approved_at.isoformat() if request.hou_approved_at else None,
    }
    if superuser_override:
        after["superuser_review_override"] = True
    _audit_workflow(
        user,
        "CERTIFICATE_REQUEST_HOU_APPROVED",
        request.pk,
        before={"status": prev},
        after=after,
    )


def hou_return(request: CertificateRequest, user, remarks: str, *, superuser_override: bool = False) -> None:
    """HoU: SUBMITTED_TO_HOU → RETURNED_BY_HOU (remarks required)."""
    if request.status != CertificateRequest.Status.SUBMITTED_TO_HOU:
        raise CertificateTransitionError("Head of Unit return is not available for this status.")
    text = (remarks or "").strip()
    if not text:
        raise CertificateTransitionError("Remarks are required when returning a request.")
    prev = request.status
    request.status = CertificateRequest.Status.RETURNED_BY_HOU
    request.current_assignee = None
    request.save(update_fields=["status", "current_assignee", "updated_at"])
    log_certificate_action(
        request,
        user,
        "RETURNED_BY_HOU",
        from_status=prev,
        to_status=CertificateRequest.Status.RETURNED_BY_HOU,
        remarks=text,
    )
    after = {"status": request.status, "remarks": text}
    if superuser_override:
        after["superuser_review_override"] = True
    _audit_workflow(
        user,
        "CERTIFICATE_REQUEST_RETURNED_BY_HOU",
        request.pk,
        before={"status": prev},
        after=after,
    )


def hod_approve(request: CertificateRequest, user, *, superuser_override: bool = False) -> None:
    """HoD: HOU_APPROVED_PENDING_HOD → COMPLETED."""
    if request.status != CertificateRequest.Status.HOU_APPROVED_PENDING_HOD:
        raise CertificateTransitionError(
            "Head of Department approval is not available for this status."
        )
    sig_err = attach_hod_signature_for_approval(user, request)
    if sig_err:
        raise CertificateTransitionError(sig_err)
    prev = request.status
    now = timezone.now()
    request.status = CertificateRequest.Status.COMPLETED
    request.hod_reviewer = user
    request.hod_approved_at = now
    request.completed_at = now
    request.current_assignee = None
    request.save(
        update_fields=[
            "status",
            "hod_reviewer",
            "hod_approved_at",
            "hod_signature_image",
            "completed_at",
            "current_assignee",
            "updated_at",
        ]
    )
    log_certificate_action(
        request,
        user,
        "HOD_APPROVED_COMPLETED",
        from_status=prev,
        to_status=CertificateRequest.Status.COMPLETED,
    )
    after = {
        "status": request.status,
        "hod_approved_at": request.hod_approved_at.isoformat() if request.hod_approved_at else None,
        "completed_at": request.completed_at.isoformat() if request.completed_at else None,
    }
    if superuser_override:
        after["superuser_review_override"] = True
    _audit_workflow(
        user,
        "CERTIFICATE_REQUEST_HOD_APPROVED",
        request.pk,
        before={"status": prev},
        after=after,
    )


def hod_return(request: CertificateRequest, user, remarks: str, *, superuser_override: bool = False) -> None:
    """HoD: HOU_APPROVED_PENDING_HOD → RETURNED_BY_HOD (remarks required)."""
    if request.status != CertificateRequest.Status.HOU_APPROVED_PENDING_HOD:
        raise CertificateTransitionError(
            "Head of Department return is not available for this status."
        )
    text = (remarks or "").strip()
    if not text:
        raise CertificateTransitionError("Remarks are required when returning a request.")
    prev = request.status
    request.status = CertificateRequest.Status.RETURNED_BY_HOD
    request.current_assignee = None
    request.save(update_fields=["status", "current_assignee", "updated_at"])
    log_certificate_action(
        request,
        user,
        "RETURNED_BY_HOD",
        from_status=prev,
        to_status=CertificateRequest.Status.RETURNED_BY_HOD,
        remarks=text,
    )
    after = {"status": request.status, "remarks": text}
    if superuser_override:
        after["superuser_review_override"] = True
    _audit_workflow(
        user,
        "CERTIFICATE_REQUEST_RETURNED_BY_HOD",
        request.pk,
        before={"status": prev},
        after=after,
    )


def validate_ready_to_submit(req: CertificateRequest) -> tuple[bool, list[str]]:
    errors = []
    if not req.certificate_type:
        errors.append("Certificate type is required.")
    if not req.category:
        errors.append("Category is required.")
    if errors:
        return False, errors
    errors.extend(validate_request_fields_for_submit(req))
    errors.extend(validate_recipients_for_submit(req))
    return (len(errors) == 0, errors)
