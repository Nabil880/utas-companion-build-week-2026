"""HoU-approved Course Workspace term archive (H1F-A)."""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import get_effective_role_key
from apps.accounts.utas_branches import branch_from_config_value
from apps.catalog.leadership_course_scope import leadership_unit_label_matches
from apps.catalog.models import AcademicTermSequence
from apps.course_workspace.models import CourseOffering, CourseTermArchiveRequest
from apps.course_workspace.scoping import (
    resolve_workspace_manage_scope,
)
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log

ARCHIVED_SCOPE_MESSAGE = (
    "This term has been archived for your unit. "
    "Course coordinator assignments can no longer be changed."
)

PENDING_ARCHIVE_MESSAGE = "Archive request pending HoU review."


def _normalize_branch(branch: str) -> str:
    raw = (branch or "").strip()
    return branch_from_config_value(raw) or normalize_branch_value(raw) or raw


def _audit_scope_for_request(req: CourseTermArchiveRequest) -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=normalize_branch_value(req.branch) or (req.branch or ""),
        unit=(req.unit or "").strip(),
        department="",
        course_code="",
        specialization="",
    )


def _request_audit_payload(req: CourseTermArchiveRequest) -> dict:
    return {
        "archive_request_id": req.pk,
        "term_id": req.term_id,
        "term_label": req.term.term_label if req.term_id else "",
        "branch": req.branch,
        "unit": req.unit,
        "status": req.status,
        "request_note": req.request_note,
        "review_remarks": req.review_remarks,
        "requested_by_id": req.requested_by_id,
        "reviewed_by_id": req.reviewed_by_id,
    }


def list_active_offerings_for_archive_scope(
    *,
    term: AcademicTermSequence,
    branch: str,
    unit: str,
) -> list[CourseOffering]:
    """ACTIVE offerings matching term + branch + unit (unit label match)."""
    branch_norm = _normalize_branch(branch)
    unit_val = (unit or "").strip()
    qs = (
        CourseOffering.objects.filter(
            term=term,
            status=CourseOffering.Status.ACTIVE,
        )
        .select_related("course", "term")
        .order_by("course__code")
    )
    if branch_norm:
        qs = qs.filter(branch=branch_norm)
    return [
        o
        for o in qs
        if leadership_unit_label_matches(unit_val, o.unit or "")
    ]


def term_scope_is_archived(
    *,
    term: AcademicTermSequence,
    branch: str,
    unit: str,
) -> bool:
    """True when an APPROVED archive request exists for this scope."""
    branch_norm = _normalize_branch(branch)
    unit_val = (unit or "").strip()
    if not term or not branch_norm or not unit_val:
        return False
    for req in CourseTermArchiveRequest.objects.filter(
        term=term,
        branch=branch_norm,
        status=CourseTermArchiveRequest.Status.APPROVED,
    ):
        if leadership_unit_label_matches(unit_val, req.unit):
            return True
    return False


def get_archive_status_for_scope(
    *,
    term: AcademicTermSequence | None,
    branch: str,
    unit: str,
) -> CourseTermArchiveRequest | None:
    """
    Latest meaningful archive request for the scope (APPROVED > REQUESTED > RETURNED).
    """
    if term is None:
        return None
    branch_norm = _normalize_branch(branch)
    unit_val = (unit or "").strip()
    if not branch_norm or not unit_val:
        return None
    candidates = list(
        CourseTermArchiveRequest.objects.filter(
            term=term,
            branch=branch_norm,
        )
        .exclude(status=CourseTermArchiveRequest.Status.CANCELLED)
        .select_related("term", "requested_by", "reviewed_by")
        .order_by("-requested_at", "-pk")
    )
    matched = [
        r for r in candidates if leadership_unit_label_matches(unit_val, r.unit)
    ]
    if not matched:
        return None
    for status in (
        CourseTermArchiveRequest.Status.APPROVED,
        CourseTermArchiveRequest.Status.REQUESTED,
        CourseTermArchiveRequest.Status.RETURNED,
    ):
        for r in matched:
            if r.status == status:
                return r
    return matched[0]


def user_can_request_archive(
    user: AbstractBaseUser | None,
    *,
    term: AcademicTermSequence | None = None,
    branch: str = "",
    unit: str = "",
) -> bool:
    """PC (unit scope) may request; superuser may request any valid scope."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return bool(term and _normalize_branch(branch) and (unit or "").strip())
    if get_effective_role_key(user) != "PROGRAM_COORDINATOR":
        return False
    scope = resolve_workspace_manage_scope(user)
    if scope.scope_type != "UNIT" or not scope.branch or not scope.unit:
        return False
    if term is None:
        return True
    branch_norm = _normalize_branch(branch) if branch else scope.branch
    unit_val = (unit or "").strip() or scope.unit
    if not branches_equivalent(branch_norm, scope.branch):
        return False
    if not leadership_unit_label_matches(scope.unit, unit_val):
        return False
    return True


def user_can_review_archive(
    user: AbstractBaseUser | None,
    archive_request: CourseTermArchiveRequest | None,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if archive_request is None:
        return False
    if getattr(user, "is_superuser", False):
        return True
    if get_effective_role_key(user) != "HOU":
        return False
    scope = resolve_workspace_manage_scope(user)
    if scope.scope_type != "UNIT" or not scope.branch or not scope.unit:
        return False
    if not branches_equivalent(archive_request.branch, scope.branch):
        return False
    if not leadership_unit_label_matches(scope.unit, archive_request.unit):
        return False
    return True


def user_can_list_archive_reviews(user: AbstractBaseUser | None) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if get_effective_role_key(user) != "HOU":
        return False
    scope = resolve_workspace_manage_scope(user)
    return scope.scope_type == "UNIT" and bool(scope.branch and scope.unit)


def list_archive_requests_for_reviewer(
    user: AbstractBaseUser | None,
) -> QuerySet[CourseTermArchiveRequest]:
    base = CourseTermArchiveRequest.objects.select_related(
        "term", "requested_by", "reviewed_by"
    )
    if not user or not getattr(user, "is_authenticated", False):
        return base.none()
    if getattr(user, "is_superuser", False):
        return base.all()
    if get_effective_role_key(user) != "HOU":
        return base.none()
    scope = resolve_workspace_manage_scope(user)
    if scope.scope_type != "UNIT" or not scope.branch or not scope.unit:
        return base.none()
    # Branch filter in DB; unit match in Python for label flexibility.
    qs = list(base.filter(branch=scope.branch))
    matched_ids = [
        r.pk
        for r in qs
        if leadership_unit_label_matches(scope.unit, r.unit)
    ]
    return base.filter(pk__in=matched_ids)


@dataclass(frozen=True)
class ArchiveRequestScope:
    term: AcademicTermSequence
    branch: str
    unit: str


def resolve_pc_archive_scope(
    user: AbstractBaseUser,
    *,
    term: AcademicTermSequence | None = None,
) -> ArchiveRequestScope:
    """Resolve branch+unit(+term) for a PC archive request."""
    from apps.course_workspace.services import resolve_current_term

    if getattr(user, "is_superuser", False) and has_staff_profile(user):
        profile = user.staff_profile
        branch = _normalize_branch(profile.branch or "")
        unit = (profile.unit or "").strip()
        resolved_term = term or resolve_current_term()
        if not resolved_term or not branch or not unit:
            raise ValidationError(
                "A current term, branch, and unit are required to request archive."
            )
        return ArchiveRequestScope(term=resolved_term, branch=branch, unit=unit)

    if get_effective_role_key(user) != "PROGRAM_COORDINATOR":
        raise PermissionDenied("Only Program Coordinators may request semester archive.")
    scope = resolve_workspace_manage_scope(user)
    if scope.scope_type != "UNIT" or not scope.branch or not scope.unit:
        raise PermissionDenied("Your profile does not have a branch and unit for archive.")
    resolved_term = term
    if resolved_term is None:
        from apps.course_workspace.services import resolve_current_term

        resolved_term = resolve_current_term()
    if resolved_term is None:
        raise ValidationError(
            "No active academic term is configured. "
            "Please contact the system administrator before requesting archive."
        )
    return ArchiveRequestScope(
        term=resolved_term,
        branch=scope.branch,
        unit=scope.unit,
    )


@transaction.atomic
def create_archive_request(
    user: AbstractBaseUser,
    *,
    term: AcademicTermSequence | None = None,
    branch: str = "",
    unit: str = "",
    request_note: str = "",
) -> CourseTermArchiveRequest:
    """
    Create or resubmit (from RETURNED) an archive request for branch + unit + term.
    """
    if getattr(user, "is_superuser", False) and branch and unit and term:
        scope = ArchiveRequestScope(
            term=term,
            branch=_normalize_branch(branch),
            unit=(unit or "").strip(),
        )
    else:
        scope = resolve_pc_archive_scope(user, term=term)
        if branch and not branches_equivalent(branch, scope.branch):
            raise PermissionDenied("You cannot request archive for another branch.")
        if unit and not leadership_unit_label_matches(scope.unit, unit):
            raise PermissionDenied("You cannot request archive for another unit.")

    if not user_can_request_archive(
        user, term=scope.term, branch=scope.branch, unit=scope.unit
    ):
        raise PermissionDenied("You cannot request archive for this scope.")

    if term_scope_is_archived(
        term=scope.term, branch=scope.branch, unit=scope.unit
    ):
        raise ValidationError(ARCHIVED_SCOPE_MESSAGE)

    pending = (
        CourseTermArchiveRequest.objects.select_for_update()
        .filter(
            term=scope.term,
            branch=scope.branch,
            unit=scope.unit,
            status=CourseTermArchiveRequest.Status.REQUESTED,
        )
        .first()
    )
    if pending:
        raise ValidationError(PENDING_ARCHIVE_MESSAGE)

    returned = (
        CourseTermArchiveRequest.objects.select_for_update()
        .filter(
            term=scope.term,
            branch=scope.branch,
            unit=scope.unit,
            status=CourseTermArchiveRequest.Status.RETURNED,
        )
        .order_by("-requested_at")
        .first()
    )
    note = (request_note or "").strip()
    if returned is not None:
        before = _request_audit_payload(returned)
        returned.status = CourseTermArchiveRequest.Status.REQUESTED
        returned.request_note = note or returned.request_note
        returned.reviewed_by = None
        returned.reviewed_at = None
        returned.review_remarks = ""
        returned.requested_by = user
        returned.save(
            update_fields=[
                "status",
                "request_note",
                "reviewed_by",
                "reviewed_at",
                "review_remarks",
                "requested_by",
                "updated_at",
            ]
        )
        create_audit_log(
            user,
            "COURSE_TERM_ARCHIVE_REQUESTED",
            "CourseTermArchiveRequest",
            returned.pk,
            before=before,
            after=_request_audit_payload(returned),
            scope=_audit_scope_for_request(returned),
        )
        return returned

    req = CourseTermArchiveRequest.objects.create(
        term=scope.term,
        branch=scope.branch,
        unit=scope.unit,
        requested_by=user,
        status=CourseTermArchiveRequest.Status.REQUESTED,
        request_note=note,
    )
    create_audit_log(
        user,
        "COURSE_TERM_ARCHIVE_REQUESTED",
        "CourseTermArchiveRequest",
        req.pk,
        before=None,
        after=_request_audit_payload(req),
        scope=_audit_scope_for_request(req),
    )
    return req


@transaction.atomic
def return_archive_request(
    user: AbstractBaseUser,
    archive_request: CourseTermArchiveRequest,
    *,
    remarks: str = "",
) -> CourseTermArchiveRequest:
    if not user_can_review_archive(user, archive_request):
        raise PermissionDenied("You cannot review this archive request.")
    if archive_request.status != CourseTermArchiveRequest.Status.REQUESTED:
        raise ValidationError("Only pending archive requests can be returned.")
    text = (remarks or "").strip()
    if not text:
        raise ValidationError("Remarks are required when returning an archive request.")
    before = _request_audit_payload(archive_request)
    archive_request.status = CourseTermArchiveRequest.Status.RETURNED
    archive_request.reviewed_by = user
    archive_request.reviewed_at = timezone.now()
    archive_request.review_remarks = text
    archive_request.save(
        update_fields=[
            "status",
            "reviewed_by",
            "reviewed_at",
            "review_remarks",
            "updated_at",
        ]
    )
    create_audit_log(
        user,
        "COURSE_TERM_ARCHIVE_RETURNED",
        "CourseTermArchiveRequest",
        archive_request.pk,
        before=before,
        after=_request_audit_payload(archive_request),
        scope=_audit_scope_for_request(archive_request),
    )
    return archive_request


@transaction.atomic
def approve_archive_request(
    user: AbstractBaseUser,
    archive_request: CourseTermArchiveRequest,
    *,
    remarks: str = "",
) -> CourseTermArchiveRequest:
    if not user_can_review_archive(user, archive_request):
        raise PermissionDenied("You cannot review this archive request.")
    if archive_request.status != CourseTermArchiveRequest.Status.REQUESTED:
        raise ValidationError("Only pending archive requests can be approved.")

    before = _request_audit_payload(archive_request)
    now = timezone.now()
    note_parts = []
    if (archive_request.request_note or "").strip():
        note_parts.append(archive_request.request_note.strip())
    if (remarks or "").strip():
        note_parts.append(remarks.strip())
    archive_note = "\n".join(note_parts)

    offerings = list_active_offerings_for_archive_scope(
        term=archive_request.term,
        branch=archive_request.branch,
        unit=archive_request.unit,
    )
    for offering in offerings:
        offering_before = {
            "offering_id": offering.pk,
            "status": offering.status,
            "course_code": offering.course.code if offering.course_id else "",
        }
        offering.status = CourseOffering.Status.ARCHIVED
        offering.archived_by = user
        offering.archived_at = now
        offering.archive_note = archive_note
        offering.save(
            update_fields=[
                "status",
                "archived_by",
                "archived_at",
                "archive_note",
                "updated_at",
            ]
        )
        create_audit_log(
            user,
            "COURSE_OFFERING_ARCHIVED",
            "CourseOffering",
            offering.pk,
            before=offering_before,
            after={
                "offering_id": offering.pk,
                "status": offering.status,
                "archive_request_id": archive_request.pk,
                "course_code": offering.course.code if offering.course_id else "",
            },
            scope=AuditScopeSnapshot(
                branch=normalize_branch_value(offering.branch) or offering.branch,
                unit=(offering.unit or "").strip(),
                department=(offering.department or "").strip(),
                course_code=(offering.course.code if offering.course_id else "").strip(),
                specialization=(offering.specialization or "").strip(),
            ),
        )

    archive_request.status = CourseTermArchiveRequest.Status.APPROVED
    archive_request.reviewed_by = user
    archive_request.reviewed_at = now
    archive_request.review_remarks = (remarks or "").strip()
    archive_request.save(
        update_fields=[
            "status",
            "reviewed_by",
            "reviewed_at",
            "review_remarks",
            "updated_at",
        ]
    )
    after = _request_audit_payload(archive_request)
    after["archived_offering_ids"] = [o.pk for o in offerings]
    create_audit_log(
        user,
        "COURSE_TERM_ARCHIVE_APPROVED",
        "CourseTermArchiveRequest",
        archive_request.pk,
        before=before,
        after=after,
        scope=_audit_scope_for_request(archive_request),
    )
    return archive_request
