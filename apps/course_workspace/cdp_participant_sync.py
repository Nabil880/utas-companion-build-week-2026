"""COURSE-WORKSPACE-H2C-A-E — sync CourseStaffAssignment from an approved CDP.

After CDP approval, Faculty Details staff (except the coordinator) become Lecturers.
Prepared & Agreed By staff who are not in Faculty Details become Instructors.
Existing Coordinator assignments are preserved. Sync is idempotent and does not
remove manual assignments in this phase.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.db import transaction

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import branch_from_config_value
from apps.catalog.models import Course
from apps.cdp_builder.access import (
    get_cdp_signature_staff,
)
from apps.cdp_builder.cdp_branch_scope import effective_semester_term_for_doc
from apps.cdp_builder.course_workspace_create import (
    academic_year_from_offering_term,
    semester_term_from_offering,
)
from apps.cdp_builder.models import CDPDocument
from apps.course_workspace.models import CourseOffering, CourseStaffAssignment
from apps.course_workspace.role_display import ROLE_COORDINATOR, ROLE_INSTRUCTOR, ROLE_LECTURER
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log

User = get_user_model()

AUDIT_STAFF_ASSIGNED_FROM_CDP = "COURSE_STAFF_ASSIGNED_FROM_CDP"
SYNC_NOTE = "Synced from approved CDP"


@dataclass
class CdpParticipantSyncResult:
    offering: CourseOffering | None = None
    lecturer_assigned: list[int] = field(default_factory=list)  # staff_profile ids
    instructor_assigned: list[int] = field(default_factory=list)
    unchanged: list[int] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped_reason: str = ""


def _emails_for_profile(profile: StaffProfile) -> set[str]:
    out: set[str] = set()
    for value in [profile.email or "", getattr(profile.user, "email", "") if profile.user_id else ""]:
        norm = (value or "").strip().casefold()
        if norm:
            out.add(norm)
    return out


def match_staff_profile_from_cdp_row(row: dict) -> StaffProfile | None:
    """Match a CDP faculty/prepared_by row to StaffProfile (user id, then email)."""
    if not isinstance(row, dict):
        return None
    uid = str(row.get("staff_user_id") or "").strip()
    if uid.isdigit():
        profile = (
            StaffProfile.objects.filter(user_id=int(uid))
            .select_related("user")
            .first()
        )
        if profile is not None:
            return profile
    email = (row.get("email") or "").strip().casefold()
    if not email:
        return None
    # Prefer StaffProfile.email, then linked User.email.
    profile = (
        StaffProfile.objects.filter(email__iexact=email)
        .select_related("user")
        .first()
    )
    if profile is not None:
        return profile
    user = User.objects.filter(email__iexact=email).first()
    if user is None:
        return None
    return StaffProfile.objects.filter(user=user).select_related("user").first()


def find_course_offering_for_approved_cdp(doc: CDPDocument) -> CourseOffering | None:
    """Best-effort ACTIVE CourseOffering matching approved CDP course/term/branch."""
    if doc is None or doc.status != "APPROVED":
        return None
    code = (doc.course_code or "").strip()
    if not code:
        return None
    course = Course.objects.filter(code__iexact=code).first()
    if course is None:
        return None
    branch = branch_from_config_value(doc.branch) or normalize_branch_value(doc.branch or "")
    qs = (
        CourseOffering.objects.filter(
            course=course,
            status=CourseOffering.Status.ACTIVE,
        )
        .select_related("course", "term")
        .order_by("-updated_at")
    )
    if branch:
        qs = [o for o in qs if branches_equivalent(o.branch or "", branch)]
    else:
        qs = list(qs)
    if not qs:
        return None

    year = (doc.academic_year or "").strip()
    sem = effective_semester_term_for_doc(doc)
    for offering in qs:
        if year and academic_year_from_offering_term(offering) != year:
            continue
        if sem and semester_term_from_offering(offering) != sem:
            continue
        return offering
    for offering in qs:
        if year and academic_year_from_offering_term(offering) == year:
            return offering
    return qs[0]


def _faculty_email_set(doc: CDPDocument) -> set[str]:
    emails: set[str] = set()
    for row in (doc.data or {}).get("faculty") or []:
        if not isinstance(row, dict):
            continue
        email = (row.get("email") or "").strip().casefold()
        if email:
            emails.add(email)
    return emails


def _row_label(row: dict) -> str:
    name = (row.get("name") or row.get("staff_name") or row.get("staff") or "").strip()
    email = (row.get("email") or "").strip()
    uid = str(row.get("staff_user_id") or "").strip()
    parts = [p for p in (name, email or (f"user:{uid}" if uid else "")) if p]
    return " / ".join(parts) if parts else "(unnamed participant)"


def _active_coordinator_profile_id(offering: CourseOffering) -> int | None:
    a = (
        CourseStaffAssignment.objects.filter(
            offering=offering,
            role=ROLE_COORDINATOR,
            is_active=True,
        )
        .values_list("staff_profile_id", flat=True)
        .first()
    )
    return a


def _audit_scope(offering: CourseOffering) -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=normalize_branch_value(offering.branch) or (offering.branch or ""),
        unit=(offering.unit or "").strip(),
        department=(offering.department or "").strip(),
        course_code=(offering.course.code if offering.course_id else "").strip(),
        specialization=(offering.specialization or "").strip(),
    )


def _resolve_sync_actor(actor, doc: CDPDocument, offering: CourseOffering):
    """
    ``CourseStaffAssignment.assigned_by`` is NOT NULL.

    Prefer the explicit actor; otherwise CDP owner; otherwise active coordinator user.
    """
    if actor is not None and getattr(actor, "is_authenticated", False):
        return actor
    if doc is not None and getattr(doc, "owner_id", None):
        return doc.owner
    coord = (
        CourseStaffAssignment.objects.filter(
            offering=offering,
            role=ROLE_COORDINATOR,
            is_active=True,
        )
        .select_related("staff_profile__user")
        .first()
    )
    if coord is not None and coord.staff_profile and coord.staff_profile.user_id:
        return coord.staff_profile.user
    return None


@transaction.atomic
def _ensure_role_assignment(
    *,
    actor,
    offering: CourseOffering,
    staff_profile: StaffProfile,
    role: str,
) -> tuple[CourseStaffAssignment, bool]:
    """
    Ensure an active assignment exists. Returns ``(assignment, created_or_reactivated)``.

    Does not demote coordinators. Does not remove other roles. Idempotent.
    """
    # Never demote or duplicate over an active coordinator as Instructor/Lecturer
    # when the same person is already coordinator — caller skips coordinator.
    active = (
        CourseStaffAssignment.objects.select_for_update()
        .filter(
            offering=offering,
            staff_profile=staff_profile,
            role=role,
            is_active=True,
        )
        .first()
    )
    if active is not None:
        return active, False

    if actor is None or not getattr(actor, "pk", None):
        raise ValueError(
            "CDP participant sync requires an actor (or CDP owner) because "
            "CourseStaffAssignment.assigned_by is required."
        )

    inactive = (
        CourseStaffAssignment.objects.select_for_update()
        .filter(
            offering=offering,
            staff_profile=staff_profile,
            role=role,
            is_active=False,
        )
        .first()
    )
    if inactive is not None:
        inactive.is_active = True
        inactive.assigned_by = actor
        inactive.note = SYNC_NOTE
        inactive.save(update_fields=["is_active", "assigned_by", "note"])
        assignment = inactive
        created = True
    else:
        assignment = CourseStaffAssignment.objects.create(
            offering=offering,
            staff_profile=staff_profile,
            role=role,
            assigned_by=actor,
            is_active=True,
            note=SYNC_NOTE,
        )
        created = True

    if created:
        create_audit_log(
            actor,
            AUDIT_STAFF_ASSIGNED_FROM_CDP,
            "CourseStaffAssignment",
            assignment.pk,
            after={
                "offering_id": offering.pk,
                "staff_profile_id": staff_profile.pk,
                "role": role,
                "source": "approved_cdp",
            },
            scope=_audit_scope(offering),
        )
    return assignment, created


def derive_cdp_participant_roles(doc: CDPDocument) -> tuple[list[StaffProfile], list[StaffProfile], list[str]]:
    """
    Return ``(lecturers, instructors, unmatched_labels)``.

    Faculty Details → Lecturer (excluding active coordinator when syncing).
    Prepared & Agreed By-only → Instructor.
    Faculty wins over Prepared & Agreed By (no duplicate Instructor).
    """
    unmatched: list[str] = []
    lecturer_profiles: dict[int, StaffProfile] = {}
    instructor_profiles: dict[int, StaffProfile] = {}

    # Product rule: all Faculty Details rows are teaching staff (not schedule-only).
    raw = (doc.data or {}).get("faculty") or []
    faculty_rows = [r for r in raw if isinstance(r, dict)]

    faculty_emails = set()
    faculty_user_ids = set()
    for row in faculty_rows:
        profile = match_staff_profile_from_cdp_row(row)
        if profile is None:
            unmatched.append(f"Faculty: {_row_label(row)}")
            continue
        lecturer_profiles[profile.pk] = profile
        faculty_emails |= _emails_for_profile(profile)
        if profile.user_id:
            faculty_user_ids.add(profile.user_id)

    for row in get_cdp_signature_staff(doc):
        profile = match_staff_profile_from_cdp_row(row)
        if profile is None:
            unmatched.append(f"Prepared & Agreed By: {_row_label(row)}")
            continue
        # Faculty Details wins → Lecturer only.
        if profile.pk in lecturer_profiles:
            continue
        if profile.user_id and profile.user_id in faculty_user_ids:
            continue
        if _emails_for_profile(profile) & faculty_emails:
            continue
        instructor_profiles[profile.pk] = profile

    return (
        list(lecturer_profiles.values()),
        list(instructor_profiles.values()),
        unmatched,
    )


@transaction.atomic
def sync_course_staff_from_approved_cdp(
    doc: CDPDocument,
    *,
    actor=None,
) -> CdpParticipantSyncResult:
    """
    Synchronize LECTURER / INSTRUCTOR assignments from an approved CDP.

    Preserves existing COORDINATOR. Does not remove other assignments.
    """
    result = CdpParticipantSyncResult()
    if doc is None:
        result.skipped_reason = "No CDP document."
        return result
    if doc.status != "APPROVED":
        result.skipped_reason = "CDP is not approved."
        return result

    offering = find_course_offering_for_approved_cdp(doc)
    if offering is None:
        result.skipped_reason = (
            f"No active CourseOffering found for {doc.course_code} "
            f"({doc.academic_year} / {doc.branch or '—'})."
        )
        return result
    result.offering = offering

    actor = _resolve_sync_actor(actor, doc, offering)
    if actor is None:
        result.skipped_reason = (
            "No actor available for assigned_by (pass actor= or ensure CDP has an owner)."
        )
        return result

    coordinator_id = _active_coordinator_profile_id(offering)
    # Also treat CDP owner as coordinator identity for exclusion.
    owner_profile = (
        StaffProfile.objects.filter(user_id=doc.owner_id).first()
        if doc.owner_id
        else None
    )
    if owner_profile is not None and coordinator_id is None:
        # Offering may exist without coordinator assignment yet — still don't
        # assign the owner as Lecturer/Instructor from CDP lists.
        coordinator_id = owner_profile.pk

    lecturers, instructors, unmatched = derive_cdp_participant_roles(doc)
    result.unmatched = unmatched

    for profile in lecturers:
        if coordinator_id and profile.pk == coordinator_id:
            result.unchanged.append(profile.pk)
            continue
        # If they somehow have Instructor already and are now Lecturer, add Lecturer
        # without removing Instructor (phase rule: do not remove). Faculty wins for
        # role derivation going forward; primary display prefers Lecturer.
        _assignment, created = _ensure_role_assignment(
            actor=actor,
            offering=offering,
            staff_profile=profile,
            role=ROLE_LECTURER,
        )
        if created:
            result.lecturer_assigned.append(profile.pk)
        else:
            result.unchanged.append(profile.pk)

    for profile in instructors:
        if coordinator_id and profile.pk == coordinator_id:
            result.unchanged.append(profile.pk)
            continue
        # Skip if they already have an active Lecturer assignment (faculty wins).
        if CourseStaffAssignment.objects.filter(
            offering=offering,
            staff_profile=profile,
            role=ROLE_LECTURER,
            is_active=True,
        ).exists():
            result.unchanged.append(profile.pk)
            continue
        _assignment, created = _ensure_role_assignment(
            actor=actor,
            offering=offering,
            staff_profile=profile,
            role=ROLE_INSTRUCTOR,
        )
        if created:
            result.instructor_assigned.append(profile.pk)
        else:
            result.unchanged.append(profile.pk)

    return result
