"""COURSE-WORKSPACE-H2C-A — Course File Audit create/sync/permission/workflow services."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.committee_branch_scope import branches_equivalent
from apps.accounts.models import CommitteeMembership, StaffProfile
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import get_effective_role_key
from apps.catalog.leadership_course_scope import leadership_unit_label_matches
from apps.course_workspace.course_file_audit_constants import (
    AUDIT_ACKNOWLEDGED,
    AUDIT_ARCHIVED,
    AUDIT_COMPLETED,
    AUDIT_COURSE_FILE_AUDIT_ACKNOWLEDGED,
    AUDIT_COURSE_FILE_AUDIT_COMPLETED,
    AUDIT_COURSE_FILE_AUDIT_CREATED,
    AUDIT_COURSE_FILE_AUDIT_UPDATED,
    AUDIT_DRAFT,
    COURSE_FILE_AUDIT_ROW_DEFS,
    ITEM_KEYS,
    REVIEWER_BLANK,
    REVIEWER_RESULT_CHOICES,
)
from apps.course_workspace.course_file_audit_readiness import (
    summarize_course_file_audit_readiness,
)
from apps.course_workspace.models import (
    CourseFileAudit,
    CourseFileAuditItem,
    CourseOffering,
    CourseStaffAssignment,
)
from apps.course_workspace.scoping import (
    offering_matches_manage_scope,
    resolve_workspace_manage_scope,
    user_is_assigned_to_offering,
)
from apps.course_workspace.services import user_can_view_course_offering
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log

_VALID_REVIEWER = {c[0] for c in REVIEWER_RESULT_CHOICES}


class CourseFileAuditError(Exception):
    """Domain error for Course File Audit operations."""


def _audit_scope(audit: CourseFileAudit) -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=(audit.branch or "").strip(),
        unit=(audit.unit or "").strip(),
        department="",
        course_code=(audit.course.code if audit.course_id else "").strip(),
        specialization=(audit.specialization or "").strip(),
    )


def _audit_payload(audit: CourseFileAudit) -> dict:
    return {
        "id": audit.pk,
        "course_offering_id": audit.course_offering_id,
        "status": audit.status,
        "branch": audit.branch,
        "unit": audit.unit,
        "course_id": audit.course_id,
        "term_id": audit.term_id,
        "audited_staff_profile_id": audit.audited_staff_profile_id,
        "qa_auditor_id": audit.qa_auditor_id,
    }


def _log(actor, action: str, audit: CourseFileAudit, *, before=None, after=None) -> None:
    create_audit_log(
        actor,
        action,
        "CourseFileAudit",
        audit.pk,
        before=before,
        after=after if after is not None else _audit_payload(audit),
        scope=_audit_scope(audit),
    )


def resolve_audited_staff_profile(offering: CourseOffering) -> StaffProfile | None:
    assignment = (
        offering.staff_assignments.filter(
            role=CourseStaffAssignment.Role.COORDINATOR,
            is_active=True,
        )
        .select_related("staff_profile")
        .order_by("pk")
        .first()
    )
    return assignment.staff_profile if assignment else None


def get_course_file_audit_for_offering(
    course_offering: CourseOffering,
) -> CourseFileAudit | None:
    return (
        CourseFileAudit.objects.filter(course_offering=course_offering)
        .exclude(status=AUDIT_ARCHIVED)
        .select_related(
            "course",
            "term",
            "course_offering",
            "audited_staff_profile",
            "qa_auditor",
            "created_by",
        )
        .first()
    )


def ensure_course_file_audit_items(audit: CourseFileAudit) -> list[CourseFileAuditItem]:
    """Create any missing fixed cf01–cf16 rows; never duplicates."""
    existing = {i.item_key: i for i in audit.items.all()}
    created: list[CourseFileAuditItem] = []
    for row_def in COURSE_FILE_AUDIT_ROW_DEFS:
        if row_def.item_key in existing:
            continue
        item = CourseFileAuditItem.objects.create(
            audit=audit,
            item_key=row_def.item_key,
            official_number=row_def.official_number,
            label=row_def.label,
            evidence_source=row_def.source_hint,
            system_status=CourseFileAuditItem.SystemStatus.PENDING,
            reviewer_result=REVIEWER_BLANK,
            source_module=row_def.readiness_adapter,
        )
        created.append(item)
        existing[row_def.item_key] = item
    return list(existing[k] for k in ITEM_KEYS)


def sync_course_file_audit_items_from_readiness(audit: CourseFileAudit) -> None:
    """
    Ensure 16 items exist and refresh system_status / source labels from readiness.

    Preserves human ``remarks`` and does not overwrite non-BLANK ``reviewer_result``.
    Does not write central AuditLog (passive sync).
    """
    ensure_course_file_audit_items(audit)
    readiness = summarize_course_file_audit_readiness(
        audit.course_offering,
        audited_staff_profile=audit.audited_staff_profile,
    )
    by_key = {r.item_key: r for r in readiness}
    for item in audit.items.all():
        row = by_key.get(item.item_key)
        if row is None:
            continue
        item.system_status = row.system_status
        item.evidence_source = row.source_label or item.evidence_source
        item.source_module = row.source_module or item.source_module
        item.source_object_label = (row.source_label or "")[:255]
        if row.source_object is not None and getattr(row.source_object, "pk", None) is not None:
            item.source_object_id = str(row.source_object.pk)
        else:
            item.source_object_id = ""
        # Do not overwrite reviewer_result once manually set.
        item.save(
            update_fields=[
                "system_status",
                "evidence_source",
                "source_module",
                "source_object_label",
                "source_object_id",
                "updated_at",
            ]
        )


def sync_course_file_audit_readiness(audit: CourseFileAudit) -> None:
    sync_course_file_audit_items_from_readiness(audit)


def _user_is_qa_committee_manager(user: AbstractBaseUser, audit: CourseFileAudit) -> bool:
    """Conservative QA manager: Quality Assurance committee HEAD, same branch (+ unit soft)."""
    if not has_staff_profile(user):
        return False
    memberships = CommitteeMembership.objects.filter(
        staff_profile__user=user,
        role="HEAD",
        committee__active=True,
    ).filter(
        Q(committee__name__iexact="Quality Assurance")
        | Q(committee__name__icontains="Quality Assurance")
        | Q(committee__definition__key="QUALITY_ASSURANCE_COMMITTEE")
    ).select_related("committee", "staff_profile")
    if not memberships.exists():
        return False
    profile = user.staff_profile
    profile_branch = (profile.branch or "").strip()
    if profile_branch and audit.branch:
        if not branches_equivalent(profile_branch, audit.branch):
            return False
    profile_unit = (profile.unit or "").strip()
    if profile_unit and audit.unit:
        if not leadership_unit_label_matches(profile_unit, audit.unit):
            return False
    return True


def user_can_view_course_file_audit(
    user: AbstractBaseUser | None,
    audit: CourseFileAudit,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    offering = audit.course_offering
    if user_is_assigned_to_offering(user, offering):
        return True
    scope = resolve_workspace_manage_scope(user)
    role = get_effective_role_key(user)
    if role in {"PROGRAM_COORDINATOR", "HOU", "HOD"} and offering_matches_manage_scope(
        offering, scope
    ):
        return True
    if _user_is_qa_committee_manager(user, audit):
        return True
    return False


def user_can_manage_course_file_audit(
    user: AbstractBaseUser | None,
    audit: CourseFileAudit,
) -> bool:
    """
    Conservative manage gate (H2C-A):

    - Superuser
    - Quality Assurance committee HEAD (branch/unit aligned)

    PC is view-only. Dedicated QA Coordinator role/scope deferred to H2C-B.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return _user_is_qa_committee_manager(user, audit)


@transaction.atomic
def create_or_get_course_file_audit(
    user: AbstractBaseUser,
    course_offering: CourseOffering,
) -> tuple[CourseFileAudit, bool]:
    """
    Return ``(audit, created)``. Creates snapshots + 16 fixed items + readiness sync.
    Logs COURSE_FILE_AUDIT_CREATED only when newly created.
    """
    if not user_can_view_course_offering(user, course_offering):
        raise CourseFileAuditError("You do not have access to this course offering.")

    existing = get_course_file_audit_for_offering(course_offering)
    if existing is not None:
        sync_course_file_audit_readiness(existing)
        return existing, False

    audited = resolve_audited_staff_profile(course_offering)
    audit = CourseFileAudit.objects.create(
        course_offering=course_offering,
        term=course_offering.term,
        course=course_offering.course,
        branch=course_offering.branch,
        unit=course_offering.unit or "",
        specialization=course_offering.specialization or "",
        audited_staff_profile=audited,
        status=AUDIT_DRAFT,
        created_by=user,
    )
    ensure_course_file_audit_items(audit)
    sync_course_file_audit_readiness(audit)
    _log(user, AUDIT_COURSE_FILE_AUDIT_CREATED, audit)
    return audit, True


@transaction.atomic
def update_course_file_audit_item(
    user: AbstractBaseUser,
    audit: CourseFileAudit,
    item_key: str,
    reviewer_result: str,
    remarks: str = "",
) -> CourseFileAuditItem:
    if not user_can_manage_course_file_audit(user, audit):
        raise CourseFileAuditError("You cannot update this Course File Audit.")
    if item_key not in ITEM_KEYS:
        raise CourseFileAuditError("Unknown Course File Audit item key.")
    if reviewer_result not in _VALID_REVIEWER:
        raise CourseFileAuditError("Invalid reviewer result.")
    if audit.status == AUDIT_ARCHIVED:
        raise CourseFileAuditError("Archived Course File Audit cannot be updated.")

    item = audit.items.filter(item_key=item_key).first()
    if item is None:
        ensure_course_file_audit_items(audit)
        item = audit.items.get(item_key=item_key)

    before = _audit_payload(audit)
    before["item_key"] = item_key
    before["reviewer_result"] = item.reviewer_result
    before["remarks"] = item.remarks

    item.reviewer_result = reviewer_result
    item.remarks = remarks or ""
    item.save(update_fields=["reviewer_result", "remarks", "updated_at"])

    after = _audit_payload(audit)
    after["item_key"] = item_key
    after["reviewer_result"] = item.reviewer_result
    after["remarks"] = item.remarks
    _log(user, AUDIT_COURSE_FILE_AUDIT_UPDATED, audit, before=before, after=after)
    return item


@transaction.atomic
def complete_course_file_audit(
    user: AbstractBaseUser,
    audit: CourseFileAudit,
    auditor_comments: str = "",
) -> CourseFileAudit:
    if not user_can_manage_course_file_audit(user, audit):
        raise CourseFileAuditError("You cannot complete this Course File Audit.")
    if audit.status == AUDIT_ARCHIVED:
        raise CourseFileAuditError("Archived Course File Audit cannot be completed.")
    if audit.status in {AUDIT_COMPLETED, AUDIT_ACKNOWLEDGED}:
        raise CourseFileAuditError("Course File Audit is already completed.")

    before = _audit_payload(audit)
    now = timezone.now()
    audit.status = AUDIT_COMPLETED
    audit.auditor_comments = auditor_comments or ""
    audit.completed_at = now
    audit.audit_date = timezone.localdate()
    if audit.qa_auditor_id is None and has_staff_profile(user):
        audit.qa_auditor = user.staff_profile
    audit.save(
        update_fields=[
            "status",
            "auditor_comments",
            "completed_at",
            "audit_date",
            "qa_auditor",
            "updated_at",
        ]
    )
    _log(user, AUDIT_COURSE_FILE_AUDIT_COMPLETED, audit, before=before)
    return audit


@transaction.atomic
def acknowledge_course_file_audit(
    user: AbstractBaseUser,
    audit: CourseFileAudit,
) -> CourseFileAudit:
    if not user or not getattr(user, "is_authenticated", False):
        raise CourseFileAuditError("Authentication required.")
    if not getattr(user, "is_superuser", False):
        if not has_staff_profile(user):
            raise CourseFileAuditError("Only the audited staff member may acknowledge.")
        if audit.audited_staff_profile_id is None:
            raise CourseFileAuditError("No audited staff is set on this audit.")
        if user.staff_profile.pk != audit.audited_staff_profile_id:
            raise CourseFileAuditError("Only the audited staff member may acknowledge.")
    if audit.status != AUDIT_COMPLETED:
        raise CourseFileAuditError("Only a completed Course File Audit can be acknowledged.")

    before = _audit_payload(audit)
    now = timezone.now()
    audit.status = AUDIT_ACKNOWLEDGED
    if has_staff_profile(user):
        audit.staff_acknowledged_by = user.staff_profile
    audit.staff_acknowledged_at = now
    audit.staff_signature_date = timezone.localdate()
    audit.save(
        update_fields=[
            "status",
            "staff_acknowledged_by",
            "staff_acknowledged_at",
            "staff_signature_date",
            "updated_at",
        ]
    )
    _log(user, AUDIT_COURSE_FILE_AUDIT_ACKNOWLEDGED, audit, before=before)
    return audit
