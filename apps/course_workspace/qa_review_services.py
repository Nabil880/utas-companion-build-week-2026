"""COURSE-WORKSPACE-H2C-B1 — Course Review & Reports listing + verify queue."""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.course_workspace.course_file_audit_readiness import (
    apply_role_aware_readiness_overlays,
    summarize_course_file_audit_readiness,
)
from apps.course_workspace.course_file_audit_constants import (
    ATTENDANCE_BLANK,
    ATTENDANCE_ITEM_FIELDS,
    ATTENDANCE_NA,
    ATTENDANCE_NO,
    ATTENDANCE_YES,
    COURSE_FILE_AUDIT_ROW_DEFS,
    ROW_DEF_BY_KEY,
    SCORE_WEIGHTS,
    STAFF_HIDDEN_ITEM_KEYS,
    SYSTEM_AVAILABLE,
    SYSTEM_NOT_APPLICABLE,
    SYSTEM_NOT_OK,
)
from apps.course_workspace.course_file_score import (
    CourseFileScore,
    compute_course_file_score,
    result_band,
)
from apps.course_workspace.models import (
    CourseAttendanceSelfAssessment,
    CourseOffering,
    CourseReviewVerificationEntry,
    CourseReviewVerificationItem,
    CourseStaffAssignment,
)
from apps.course_workspace.qa_review_permissions import (
    can_access_course_review_reports,
    get_course_review_report_scopes,
)
from apps.course_workspace.role_display import (
    ROLE_COORDINATOR,
    ROLE_INSTRUCTOR,
    ROLE_LECTURER,
    get_course_display_code_for_role,
    primary_role_key,
)
from apps.course_workspace.scoping import (
    WorkspaceManageScope,
    filter_offerings_for_manage_scope,
)
from apps.course_workspace.services import resolve_current_term_result
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log

AUDIT_COURSE_REVIEW_VERIFICATION_QUEUED = "COURSE_REVIEW_VERIFICATION_QUEUED"
AUDIT_COURSE_REVIEW_VERIFICATION_REMOVED = "COURSE_REVIEW_VERIFICATION_REMOVED"
AUDIT_COURSE_REVIEW_VERIFICATION_UPDATED = "COURSE_REVIEW_VERIFICATION_UPDATED"
AUDIT_COURSE_REVIEW_VERIFICATION_CONFIRMED = "COURSE_REVIEW_VERIFICATION_CONFIRMED"
AUDIT_COURSE_REVIEW_VERIFICATION_FINAL_CONFIRMED = (
    "COURSE_REVIEW_VERIFICATION_FINAL_CONFIRMED"
)

_ROLE_ORDER = {
    ROLE_COORDINATOR: 0,
    ROLE_LECTURER: 1,
    ROLE_INSTRUCTOR: 2,
}

_ROLE_LABELS = {
    ROLE_COORDINATOR: "Coordinator",
    ROLE_LECTURER: "Lecturer",
    ROLE_INSTRUCTOR: "Instructor",
}


class CourseReviewError(Exception):
    """Domain error for Course Review & Reports."""


@dataclass(frozen=True)
class CourseReviewStaffRow:
    offering: CourseOffering
    staff_profile: object
    role_key: str
    role_label: str
    display_code: str
    sections_label: str
    evidence_score: CourseFileScore
    queued_entry: CourseReviewVerificationEntry | None
    is_queued: bool

    @property
    def verification_status_label(self) -> str:
        if not self.queued_entry:
            return "Not queued"
        if self.queued_entry.final_confirmed_at:
            return "Final confirmed"
        if self.queued_entry.status == CourseReviewVerificationEntry.Status.CONFIRMED:
            return "Attendance confirmed"
        return "Queued"

    @property
    def final_score_display(self) -> str:
        if not self.queued_entry or self.queued_entry.final_score is None:
            return ""
        return f"{float(self.queued_entry.final_score):g}"


@dataclass(frozen=True)
class CourseReviewCourseGroup:
    offering: CourseOffering
    course_code: str
    course_title: str
    staff_rows: tuple[CourseReviewStaffRow, ...]


@dataclass(frozen=True)
class CourseReviewSpecializationGroup:
    specialization: str
    courses: tuple[CourseReviewCourseGroup, ...]


@dataclass(frozen=True)
class CourseReviewReportsPage:
    term: object | None
    term_label: str
    term_error: str
    scope_label: str
    queued_count: int
    specialization_groups: tuple[CourseReviewSpecializationGroup, ...]
    is_empty: bool


@dataclass(frozen=True)
class CourseReviewVerifyQueuePage:
    term: object | None
    term_label: str
    scope_label: str
    specialization_groups: tuple[CourseReviewSpecializationGroup, ...]
    is_empty: bool


def _scope_label_for_user(user: AbstractBaseUser) -> str:
    if getattr(user, "is_superuser", False):
        return "All units (superuser)"
    scopes = get_course_review_report_scopes(user)
    if not scopes:
        return "—"
    parts = []
    for s in scopes:
        if s.unit and s.branch:
            parts.append(f"{s.unit} · {s.branch}")
        elif s.unit:
            parts.append(s.unit)
        elif s.branch:
            parts.append(s.branch)
    return " · ".join(parts) if parts else "—"


def offerings_for_course_review(user: AbstractBaseUser) -> QuerySet[CourseOffering]:
    """Current-term active offerings in the user's Course Review scopes."""
    term, _err = resolve_current_term_result()
    empty = CourseOffering.objects.none()
    if term is None:
        return empty
    qs = (
        CourseOffering.objects.filter(
            term=term,
            status=CourseOffering.Status.ACTIVE,
        )
        .select_related("course", "term")
        .prefetch_related("staff_assignments__staff_profile")
    )
    if getattr(user, "is_superuser", False):
        return qs
    scopes = get_course_review_report_scopes(user)
    if not scopes:
        return empty
    if any(s.source == "SUPERUSER" for s in scopes):
        return qs
    pks: set[int] = set()
    for scope in scopes:
        manage = WorkspaceManageScope(
            scope_type="UNIT",
            branch=scope.branch,
            department=None,
            unit=scope.unit,
            specialization=None,
        )
        pks.update(filter_offerings_for_manage_scope(qs, manage).values_list("pk", flat=True))
    return qs.filter(pk__in=pks)


def _sections_label_for_staff(offering: CourseOffering, staff_profile) -> str:
    """Best-effort sections from approved Staff Timetable course line; else blank."""
    try:
        from apps.course_workspace.models import StaffSemesterTimetable, StaffTimetableCourseLine

        line = (
            StaffTimetableCourseLine.objects.filter(
                course_offering=offering,
                timetable__staff_profile=staff_profile,
                timetable__term_id=offering.term_id,
                timetable__status=StaffSemesterTimetable.Status.APPROVED,
                timetable__archived_at__isnull=True,
            )
            .order_by("-timetable__reviewed_at", "-pk")
            .first()
        )
    except Exception:
        return ""
    if line is None:
        return ""
    return (getattr(line, "sections_raw", None) or "").strip()


def _evidence_for_staff_row(
    offering: CourseOffering, staff_profile, role_key: str
) -> CourseFileScore:
    rows = summarize_course_file_audit_readiness(offering, staff_profile)
    rows = apply_role_aware_readiness_overlays(rows, role_key)
    return compute_course_file_score(rows)


def _active_entry_map(
    offering_ids: list[int],
) -> dict[tuple[int, int], CourseReviewVerificationEntry]:
    if not offering_ids:
        return {}
    entries = CourseReviewVerificationEntry.objects.filter(
        course_offering_id__in=offering_ids,
        status__in=[
            CourseReviewVerificationEntry.Status.PENDING,
            CourseReviewVerificationEntry.Status.CONFIRMED,
        ],
    ).select_related(
        "staff_profile", "queued_by", "confirmed_by", "final_confirmed_by"
    )
    return {(e.course_offering_id, e.staff_profile_id): e for e in entries}


def build_course_review_reports_page(user: AbstractBaseUser) -> CourseReviewReportsPage:
    term, term_error = resolve_current_term_result()
    term_label = term.term_label if term is not None else "—"
    scope_label = _scope_label_for_user(user)
    offerings = list(offerings_for_course_review(user).order_by("specialization", "course__code"))
    pending = _active_entry_map([o.pk for o in offerings])
    queued_count = (
        CourseReviewVerificationEntry.objects.filter(
            status__in=[
                CourseReviewVerificationEntry.Status.PENDING,
                CourseReviewVerificationEntry.Status.CONFIRMED,
            ],
            course_offering_id__in=[o.pk for o in offerings],
        ).count()
        if offerings
        else 0
    )

    by_spec: dict[str, list[CourseReviewCourseGroup]] = {}
    for offering in offerings:
        spec = (offering.specialization or "").strip() or "Unspecified"
        assignments = [
            a
            for a in offering.staff_assignments.all()
            if a.is_active
        ]
        # One row per staff (highest-priority role if multiple).
        by_staff: dict[int, list[CourseStaffAssignment]] = {}
        for a in assignments:
            by_staff.setdefault(a.staff_profile_id, []).append(a)
        staff_rows: list[CourseReviewStaffRow] = []
        for staff_id, staff_assignments in by_staff.items():
            roles = [a.role for a in staff_assignments]
            role_key = primary_role_key(roles) or ROLE_LECTURER
            staff_profile = staff_assignments[0].staff_profile
            display_code = get_course_display_code_for_role(
                offering.course.code or "", role_key
            )
            entry = pending.get((offering.pk, staff_id))
            staff_rows.append(
                CourseReviewStaffRow(
                    offering=offering,
                    staff_profile=staff_profile,
                    role_key=role_key,
                    role_label=_ROLE_LABELS.get(role_key, role_key.title()),
                    display_code=display_code,
                    sections_label=_sections_label_for_staff(offering, staff_profile),
                    evidence_score=_evidence_for_staff_row(
                        offering, staff_profile, role_key
                    ),
                    queued_entry=entry,
                    is_queued=entry is not None,
                )
            )
        staff_rows.sort(
            key=lambda r: (
                _ROLE_ORDER.get(r.role_key, 99),
                (r.staff_profile.name or "").lower(),
            )
        )
        course_group = CourseReviewCourseGroup(
            offering=offering,
            course_code=offering.course.code or "",
            course_title=offering.course.title or "",
            staff_rows=tuple(staff_rows),
        )
        by_spec.setdefault(spec, []).append(course_group)

    groups = tuple(
        CourseReviewSpecializationGroup(
            specialization=spec,
            courses=tuple(sorted(courses, key=lambda c: c.course_code)),
        )
        for spec, courses in sorted(by_spec.items(), key=lambda kv: kv[0].lower())
    )
    return CourseReviewReportsPage(
        term=term,
        term_label=term_label,
        term_error=term_error or "",
        scope_label=scope_label,
        queued_count=queued_count,
        specialization_groups=groups,
        is_empty=not groups,
    )


def build_results_to_verify_page(user: AbstractBaseUser) -> CourseReviewVerifyQueuePage:
    term, _err = resolve_current_term_result()
    term_label = term.term_label if term is not None else "—"
    scope_label = _scope_label_for_user(user)
    offerings = list(offerings_for_course_review(user))
    offering_ids = [o.pk for o in offerings]
    offering_by_id = {o.pk: o for o in offerings}
    entries = list(
        CourseReviewVerificationEntry.objects.filter(
            status__in=[
                CourseReviewVerificationEntry.Status.PENDING,
                CourseReviewVerificationEntry.Status.CONFIRMED,
            ],
            course_offering_id__in=offering_ids,
        )
        .select_related(
            "staff_profile",
            "queued_by",
            "confirmed_by",
            "final_confirmed_by",
            "course_offering",
            "course_offering__course",
            "course_offering__term",
        )
        .order_by(
            "specialization_snapshot",
            "course_display_code_snapshot",
            "staff_profile__name",
        )
    )

    by_spec: dict[str, dict[int, list[CourseReviewStaffRow]]] = {}
    for entry in entries:
        offering = offering_by_id.get(entry.course_offering_id) or entry.course_offering
        role_key = (entry.role_snapshot or "").strip().upper() or ROLE_LECTURER
        display_code = entry.course_display_code_snapshot or get_course_display_code_for_role(
            offering.course.code if offering.course_id else "", role_key
        )
        score = _evidence_for_staff_row(offering, entry.staff_profile, role_key)
        row = CourseReviewStaffRow(
            offering=offering,
            staff_profile=entry.staff_profile,
            role_key=role_key,
            role_label=_ROLE_LABELS.get(role_key, role_key.title()),
            display_code=display_code,
            sections_label=_sections_label_for_staff(offering, entry.staff_profile),
            evidence_score=score,
            queued_entry=entry,
            is_queued=True,
        )
        spec = (entry.specialization_snapshot or offering.specialization or "").strip() or "Unspecified"
        by_spec.setdefault(spec, {}).setdefault(offering.pk, []).append(row)

    groups: list[CourseReviewSpecializationGroup] = []
    for spec, courses_map in sorted(by_spec.items(), key=lambda kv: kv[0].lower()):
        course_groups: list[CourseReviewCourseGroup] = []
        for offering_id, rows in courses_map.items():
            offering = offering_by_id.get(offering_id) or rows[0].offering
            rows.sort(
                key=lambda r: (
                    _ROLE_ORDER.get(r.role_key, 99),
                    (r.staff_profile.name or "").lower(),
                )
            )
            course_groups.append(
                CourseReviewCourseGroup(
                    offering=offering,
                    course_code=offering.course.code or "",
                    course_title=offering.course.title or "",
                    staff_rows=tuple(rows),
                )
            )
        course_groups.sort(key=lambda c: c.course_code)
        groups.append(
            CourseReviewSpecializationGroup(
                specialization=spec, courses=tuple(course_groups)
            )
        )
    return CourseReviewVerifyQueuePage(
        term=term,
        term_label=term_label,
        scope_label=scope_label,
        specialization_groups=tuple(groups),
        is_empty=not groups,
    )


def _entry_audit_scope(entry: CourseReviewVerificationEntry) -> AuditScopeSnapshot:
    course_code = ""
    offering = getattr(entry, "course_offering", None)
    if offering is not None and getattr(offering, "course_id", None):
        course_code = (offering.course.code or "").strip()
    if not course_code:
        # Fall back to snapshot without inventing catalog identity.
        course_code = (entry.course_display_code_snapshot or "").strip()
    return AuditScopeSnapshot(
        branch=(entry.branch_snapshot or "").strip(),
        unit=(entry.unit_snapshot or "").strip(),
        department="",
        course_code=course_code,
        specialization=(entry.specialization_snapshot or "").strip(),
    )


def _entry_payload(entry: CourseReviewVerificationEntry) -> dict:
    return {
        "id": entry.pk,
        "course_offering_id": entry.course_offering_id,
        "staff_profile_id": entry.staff_profile_id,
        "role": entry.role_snapshot,
        "course_display_code": entry.course_display_code_snapshot,
        "branch": entry.branch_snapshot,
        "unit": entry.unit_snapshot,
        "specialization": entry.specialization_snapshot,
        "term_label": entry.term_label_snapshot,
        "status": entry.status,
    }


@transaction.atomic
def queue_course_review_verification(
    user: AbstractBaseUser,
    *,
    course_offering_id: int,
    staff_profile_id: int,
) -> tuple[CourseReviewVerificationEntry, bool]:
    """
    Queue a staff/course row for verification.

    Returns (entry, created). Does not write audit when already pending.
    """
    if not can_access_course_review_reports(user):
        raise CourseReviewError("You do not have permission to queue verification.")

    try:
        offering = CourseOffering.objects.select_related("course", "term").get(
            pk=course_offering_id
        )
    except CourseOffering.DoesNotExist as exc:
        raise CourseReviewError("Course offering not found.") from exc

    if offering.status != CourseOffering.Status.ACTIVE:
        raise CourseReviewError("Archived offerings cannot be queued.")

    if not can_access_course_review_reports(
        user, branch=offering.branch, unit=offering.unit
    ):
        raise CourseReviewError("This offering is outside your review scope.")

    # Must be in current-term scoped set for non-superusers consistency.
    if not offerings_for_course_review(user).filter(pk=offering.pk).exists():
        if not getattr(user, "is_superuser", False):
            raise CourseReviewError("This offering is outside your review scope.")

    assignment = (
        CourseStaffAssignment.objects.filter(
            offering=offering,
            staff_profile_id=staff_profile_id,
            is_active=True,
        )
        .select_related("staff_profile")
        .first()
    )
    if assignment is None:
        raise CourseReviewError("No active staff assignment found for this course.")

    roles = list(
        CourseStaffAssignment.objects.filter(
            offering=offering,
            staff_profile_id=staff_profile_id,
            is_active=True,
        ).values_list("role", flat=True)
    )
    role_key = primary_role_key(roles) or assignment.role
    staff_profile = assignment.staff_profile

    existing = (
        CourseReviewVerificationEntry.objects.select_for_update()
        .filter(
            course_offering=offering,
            staff_profile=staff_profile,
            status__in=[
                CourseReviewVerificationEntry.Status.PENDING,
                CourseReviewVerificationEntry.Status.CONFIRMED,
            ],
        )
        .first()
    )
    if existing is not None:
        return existing, False

    display_code = get_course_display_code_for_role(
        offering.course.code or "", role_key
    )
    term_label = (
        offering.term.term_label if offering.term_id else ""
    ) or ""
    now = timezone.now()
    entry = CourseReviewVerificationEntry.objects.create(
        course_offering=offering,
        staff_profile=staff_profile,
        role_snapshot=role_key,
        course_display_code_snapshot=display_code,
        branch_snapshot=(offering.branch or "").strip(),
        unit_snapshot=(offering.unit or "").strip(),
        specialization_snapshot=(offering.specialization or "").strip(),
        term_label_snapshot=term_label,
        status=CourseReviewVerificationEntry.Status.PENDING,
        queued_by=user,
        queued_at=now,
    )
    after = _entry_payload(entry)
    create_audit_log(
        user,
        AUDIT_COURSE_REVIEW_VERIFICATION_QUEUED,
        "CourseReviewVerificationEntry",
        entry.pk,
        before=None,
        after=after,
        scope=_entry_audit_scope(entry),
    )
    return entry, True


@transaction.atomic
def remove_course_review_verification(
    user: AbstractBaseUser,
    *,
    entry_id: int,
) -> CourseReviewVerificationEntry:
    if not can_access_course_review_reports(user):
        raise CourseReviewError("You do not have permission to update the verification list.")

    try:
        entry = (
            CourseReviewVerificationEntry.objects.select_for_update()
            .select_related("course_offering", "staff_profile", "course_offering__course")
            .get(pk=entry_id)
        )
    except CourseReviewVerificationEntry.DoesNotExist as exc:
        raise CourseReviewError("Verification entry not found.") from exc

    offering = entry.course_offering
    if not can_access_course_review_reports(
        user, branch=entry.branch_snapshot or offering.branch, unit=entry.unit_snapshot or offering.unit
    ):
        raise CourseReviewError("This entry is outside your review scope.")

    if entry.status == CourseReviewVerificationEntry.Status.REMOVED:
        return entry

    before = _entry_payload(entry)
    entry.status = CourseReviewVerificationEntry.Status.REMOVED
    entry.removed_by = user
    entry.removed_at = timezone.now()
    entry.save(update_fields=["status", "removed_by", "removed_at", "updated_at"])
    after = _entry_payload(entry)
    create_audit_log(
        user,
        AUDIT_COURSE_REVIEW_VERIFICATION_REMOVED,
        "CourseReviewVerificationEntry",
        entry.pk,
        before=before,
        after=after,
        scope=_entry_audit_scope(entry),
    )
    return entry


def _get_verification_entry(entry_id: int) -> CourseReviewVerificationEntry:
    try:
        return CourseReviewVerificationEntry.objects.select_related(
            "staff_profile",
            "course_offering",
            "course_offering__course",
            "course_offering__term",
            "queued_by",
            "confirmed_by",
            "final_confirmed_by",
        ).get(pk=entry_id)
    except CourseReviewVerificationEntry.DoesNotExist as exc:
        raise CourseReviewError("Verification entry not found.") from exc


def _can_view_verification_entry(user, entry: CourseReviewVerificationEntry) -> bool:
    if can_access_course_review_reports(
        user, branch=entry.branch_snapshot, unit=entry.unit_snapshot
    ):
        return True
    profile = getattr(user, "staff_profile", None)
    return bool(profile and profile.pk == entry.staff_profile_id)


def _can_edit_verification_entry(user, entry: CourseReviewVerificationEntry) -> bool:
    return can_access_course_review_reports(
        user, branch=entry.branch_snapshot, unit=entry.unit_snapshot
    )


def _staff_attendance_snapshots(entry: CourseReviewVerificationEntry) -> dict[str, tuple[str, str]]:
    assessment = CourseAttendanceSelfAssessment.objects.filter(
        course_offering=entry.course_offering,
        staff_profile=entry.staff_profile,
    ).first()
    snapshots = {}
    for item_key, field_name in ATTENDANCE_ITEM_FIELDS.items():
        value = getattr(assessment, field_name, ATTENDANCE_BLANK) if assessment else ATTENDANCE_BLANK
        value = (value or ATTENDANCE_BLANK).upper()
        snapshots[item_key] = (value, "Staff self-assessment")
    return snapshots


@transaction.atomic
def ensure_attendance_verification_items(
    entry: CourseReviewVerificationEntry,
) -> tuple[CourseReviewVerificationItem, ...]:
    snapshots = _staff_attendance_snapshots(entry)
    existing = {item.item_key: item for item in entry.verification_items.all()}
    items = []
    for item_key in ATTENDANCE_ITEM_FIELDS:
        value, source = snapshots[item_key]
        item = existing.get(item_key)
        if item is None:
            item = CourseReviewVerificationItem.objects.create(
                verification_entry=entry,
                item_key=item_key,
                staff_value_snapshot=value,
                staff_source_snapshot=source,
            )
        else:
            changed = []
            if item.staff_value_snapshot != value:
                item.staff_value_snapshot = value
                changed.append("staff_value_snapshot")
            if item.staff_source_snapshot != source:
                item.staff_source_snapshot = source
                changed.append("staff_source_snapshot")
            if changed:
                item.save(update_fields=[*changed, "updated_at"])
        items.append(item)
    return tuple(items)


def _role_aware_readiness_for_entry(entry: CourseReviewVerificationEntry):
    role_key = (entry.role_snapshot or "").strip().upper()
    return apply_role_aware_readiness_overlays(
        summarize_course_file_audit_readiness(
            entry.course_offering, entry.staff_profile
        ),
        role_key,
    )


@transaction.atomic
def ensure_full_verification_items(
    entry: CourseReviewVerificationEntry,
) -> tuple[CourseReviewVerificationItem, ...]:
    """Ensure cf01-cf15 snapshots without changing saved reviewer input."""
    attendance = _staff_attendance_snapshots(entry)
    readiness_by_key = {
        row.item_key: row
        for row in _role_aware_readiness_for_entry(entry)
        if row.item_key not in STAFF_HIDDEN_ITEM_KEYS
    }
    existing = {item.item_key: item for item in entry.verification_items.all()}
    items = []
    for row_def in COURSE_FILE_AUDIT_ROW_DEFS:
        item_key = row_def.item_key
        if item_key in STAFF_HIDDEN_ITEM_KEYS:
            continue
        readiness = readiness_by_key[item_key]
        staff_value, staff_source = attendance.get(item_key, ("", ""))
        item = existing.get(item_key)
        if item is None:
            item = CourseReviewVerificationItem.objects.create(
                verification_entry=entry,
                item_key=item_key,
                staff_value_snapshot=staff_value,
                staff_source_snapshot=staff_source,
                current_status_snapshot=readiness.system_status,
                current_source_snapshot=readiness.source_label or readiness.remarks,
            )
        else:
            updates = {
                "staff_value_snapshot": staff_value,
                "staff_source_snapshot": staff_source,
                "current_status_snapshot": readiness.system_status,
                "current_source_snapshot": readiness.source_label or readiness.remarks,
            }
            changed = []
            for field_name, value in updates.items():
                if getattr(item, field_name) != value:
                    setattr(item, field_name, value)
                    changed.append(field_name)
            if changed:
                item.save(update_fields=[*changed, "updated_at"])
        items.append(item)
    return tuple(items)


def _item_allows_na(item: CourseReviewVerificationItem) -> bool:
    role = (item.verification_entry.role_snapshot or "").strip().upper()
    return (
        item.item_key == "cf08"
        or item.current_status_snapshot == SYSTEM_NOT_APPLICABLE
        or (role == ROLE_INSTRUCTOR and item.item_key in {"cf09", "cf10", "cf11", "cf12"})
    )


def _submitted_full_values(entry, items, data) -> dict[str, tuple[str, str]]:
    values = {}
    for item in items:
        item.verification_entry = entry
        qa_value = str(
            data.get(f"qa_value_{item.item_key}") or ATTENDANCE_BLANK
        ).strip().upper()
        remarks = str(data.get(f"qa_remarks_{item.item_key}") or "").strip()
        allowed = {ATTENDANCE_BLANK, ATTENDANCE_YES, ATTENDANCE_NO}
        if _item_allows_na(item):
            allowed.add(ATTENDANCE_NA)
        if qa_value not in allowed:
            raise CourseReviewError(
                f"Invalid QA result for {item.item_key}; N/A is only available for non-applicable rows."
            )
        values[item.item_key] = (qa_value, remarks)
    return values


def calculate_final_qa_score_for_verification(
    entry: CourseReviewVerificationEntry,
) -> CourseFileScore:
    """Calculate the separate final result from QA-confirmed item snapshots."""
    total = 0.0
    for item in entry.verification_items.all():
        weight = SCORE_WEIGHTS.get(item.item_key)
        if weight is None:
            continue
        value = item.confirmed_value_snapshot or item.qa_value
        if value in {ATTENDANCE_YES, ATTENDANCE_NA}:
            total += weight
    total = round(total, 1)
    return CourseFileScore(score=total, total=100.0, result_label=result_band(total))


def _final_result_key(result_label: str) -> str:
    return {
        "Exceed Expectations": CourseReviewVerificationEntry.FinalResult.EXCEED_EXPECTATIONS,
        "Meet Expectations": CourseReviewVerificationEntry.FinalResult.MEET_EXPECTATIONS,
        "Below Expectations": CourseReviewVerificationEntry.FinalResult.BELOW_EXPECTATIONS,
    }[result_label]


def _full_verification_payload(entry, items) -> dict:
    payload = _entry_payload(entry)
    payload.update(
        {
            "final_score": str(entry.final_score) if entry.final_score is not None else None,
            "final_result": entry.final_result,
            "final_confirmed_by_id": entry.final_confirmed_by_id,
            "final_confirmed_at": (
                entry.final_confirmed_at.isoformat() if entry.final_confirmed_at else None
            ),
            "verification_items": {
                item.item_key: {
                    "qa_value": item.qa_value,
                    "qa_remarks": item.qa_remarks,
                    "confirmed_value": item.confirmed_value_snapshot,
                }
                for item in items
            },
        }
    )
    return payload


@transaction.atomic
def save_full_evidence_verification(
    user,
    *,
    entry_id: int,
    data,
    confirm_final: bool = False,
):
    entry = _get_verification_entry(entry_id)
    if not _can_edit_verification_entry(user, entry):
        raise CourseReviewError("You do not have permission to edit this verification.")
    if entry.status == CourseReviewVerificationEntry.Status.REMOVED:
        raise CourseReviewError("Removed verification entries cannot be edited.")

    entry = CourseReviewVerificationEntry.objects.select_for_update().get(pk=entry.pk)
    items = list(ensure_full_verification_items(entry))
    values = _submitted_full_values(entry, items, data)
    if confirm_final and any(value == ATTENDANCE_BLANK for value, _ in values.values()):
        raise CourseReviewError("Select a QA result for every active evidence item.")

    before = _full_verification_payload(entry, items)
    now = timezone.now()
    for item in items:
        item.qa_value, item.qa_remarks = values[item.item_key]
        update_fields = ["qa_value", "qa_remarks", "updated_at"]
        if confirm_final:
            item.confirmed_value_snapshot = item.qa_value
            item.confirmed_by = user
            item.confirmed_at = now
            update_fields.extend(
                ["confirmed_value_snapshot", "confirmed_by", "confirmed_at"]
            )
        item.full_clean()
        item.save(update_fields=update_fields)

    if confirm_final:
        score = calculate_final_qa_score_for_verification(entry)
        entry.status = CourseReviewVerificationEntry.Status.CONFIRMED
        entry.final_score = score.score
        entry.final_result = _final_result_key(score.result_label)
        entry.final_confirmed_by = user
        entry.final_confirmed_at = now
        entry.final_remarks = str(data.get("final_remarks") or "").strip()
        entry.save(
            update_fields=[
                "status",
                "final_score",
                "final_result",
                "final_confirmed_by",
                "final_confirmed_at",
                "final_remarks",
                "updated_at",
            ]
        )

    create_audit_log(
        user,
        (
            AUDIT_COURSE_REVIEW_VERIFICATION_FINAL_CONFIRMED
            if confirm_final
            else AUDIT_COURSE_REVIEW_VERIFICATION_UPDATED
        ),
        "CourseReviewVerificationEntry",
        entry.pk,
        before=before,
        after=_full_verification_payload(entry, items),
        scope=_entry_audit_scope(entry),
    )
    return entry


def _submitted_attendance_values(data) -> dict[str, tuple[str, str]]:
    values = {}
    for item_key in ATTENDANCE_ITEM_FIELDS:
        qa_value = str(data.get(f"qa_value_{item_key}") or ATTENDANCE_BLANK).strip().upper()
        remarks = str(data.get(f"qa_remarks_{item_key}") or "").strip()
        allowed = {ATTENDANCE_BLANK, ATTENDANCE_YES, ATTENDANCE_NO}
        if item_key == "cf08":
            allowed.add(ATTENDANCE_NA)
        if qa_value not in allowed:
            raise CourseReviewError(f"Invalid QA verification value for {item_key}.")
        values[item_key] = (qa_value, remarks)
    return values


def _verification_payload(entry, items) -> dict:
    payload = _entry_payload(entry)
    payload["attendance_items"] = {
        item.item_key: {
            "qa_value": item.qa_value,
            "qa_remarks": item.qa_remarks,
            "confirmed_value": item.confirmed_value_snapshot,
        }
        for item in items
    }
    return payload


@transaction.atomic
def save_attendance_verification(user, *, entry_id: int, data, confirm: bool = False):
    entry = _get_verification_entry(entry_id)
    if not _can_edit_verification_entry(user, entry):
        raise CourseReviewError("You do not have permission to edit this verification.")
    if entry.status == CourseReviewVerificationEntry.Status.REMOVED:
        raise CourseReviewError("Removed verification entries cannot be edited.")
    entry = CourseReviewVerificationEntry.objects.select_for_update().get(pk=entry.pk)
    items = list(ensure_attendance_verification_items(entry))
    values = _submitted_attendance_values(data)
    if confirm:
        missing = [key for key, (value, _remarks) in values.items() if value == ATTENDANCE_BLANK]
        if missing:
            raise CourseReviewError("Select a QA verification value for every attendance item.")

    before = _verification_payload(entry, items)
    now = timezone.now()
    for item in items:
        item.qa_value, item.qa_remarks = values[item.item_key]
        update_fields = ["qa_value", "qa_remarks", "updated_at"]
        if confirm:
            item.confirmed_value_snapshot = item.qa_value
            item.confirmed_by = user
            item.confirmed_at = now
            update_fields.extend(["confirmed_value_snapshot", "confirmed_by", "confirmed_at"])
        item.full_clean()
        item.save(update_fields=update_fields)

    if confirm:
        entry.status = CourseReviewVerificationEntry.Status.CONFIRMED
        entry.confirmed_by = user
        entry.confirmed_at = now
        entry.save(update_fields=["status", "confirmed_by", "confirmed_at", "updated_at"])

    action = (
        AUDIT_COURSE_REVIEW_VERIFICATION_CONFIRMED
        if confirm
        else AUDIT_COURSE_REVIEW_VERIFICATION_UPDATED
    )
    create_audit_log(
        user,
        action,
        "CourseReviewVerificationEntry",
        entry.pk,
        before=before,
        after=_verification_payload(entry, items),
        scope=_entry_audit_scope(entry),
    )
    return entry


def build_verification_detail_context(user: AbstractBaseUser, entry_id: int) -> dict:
    """Full cf01-cf15 QA detail, editable only by an in-scope reviewer."""
    entry = _get_verification_entry(entry_id)

    if not _can_view_verification_entry(user, entry):
        raise CourseReviewError("This entry is outside your review scope.")

    offering = entry.course_offering
    role_key = (entry.role_snapshot or "").strip().upper()
    score = _evidence_for_staff_row(offering, entry.staff_profile, role_key)
    readiness = apply_role_aware_readiness_overlays(
        summarize_course_file_audit_readiness(offering, entry.staff_profile),
        role_key,
    )
    items = ensure_full_verification_items(entry)
    value_display = {
        ATTENDANCE_BLANK: "Pending",
        ATTENDANCE_YES: "Yes",
        ATTENDANCE_NO: "No",
        ATTENDANCE_NA: "N/A",
    }
    item_rows = []
    for item in items:
        row_def = ROW_DEF_BY_KEY[item.item_key]
        is_attendance = item.item_key in ATTENDANCE_ITEM_FIELDS
        suggested_value = {
            SYSTEM_AVAILABLE: ATTENDANCE_YES,
            SYSTEM_NOT_OK: ATTENDANCE_NO,
            SYSTEM_NOT_APPLICABLE: ATTENDANCE_NA,
        }.get(item.current_status_snapshot, ATTENDANCE_BLANK)
        item_rows.append(
            {
                "item": item,
                "number": row_def.official_number,
                "label": row_def.label,
                "staff_value_display": value_display.get(item.staff_value_snapshot, "Pending"),
                "is_attendance": is_attendance,
                "allow_na": _item_allows_na(item),
                "selected_value": (
                    item.qa_value
                    if item.qa_value != ATTENDANCE_BLANK
                    else suggested_value
                ),
                "qa_value_display": (
                    value_display.get(item.qa_value, "Pending")
                    if is_attendance
                    else {
                        ATTENDANCE_BLANK: "Pending",
                        ATTENDANCE_YES: "Checked",
                        ATTENDANCE_NO: "Not OK",
                        ATTENDANCE_NA: "N/A",
                    }.get(item.qa_value, "Pending")
                ),
            }
        )
    if entry.final_confirmed_at:
        verification_status_label = "Final confirmed"
    elif entry.status == CourseReviewVerificationEntry.Status.CONFIRMED:
        verification_status_label = "Attendance confirmed"
    elif entry.status == CourseReviewVerificationEntry.Status.REMOVED:
        verification_status_label = "Removed"
    else:
        verification_status_label = "Pending"
    return {
        "entry": entry,
        "offering": offering,
        "role_label": _ROLE_LABELS.get(role_key, role_key.title()),
        "evidence_score": score,
        "readiness_rows": readiness,
        "evidence_item_rows": item_rows,
        "attendance_item_rows": [row for row in item_rows if row["is_attendance"]],
        "verification_status_label": verification_status_label,
        "final_score_display": (
            f"{float(entry.final_score):g}" if entry.final_score is not None else ""
        ),
        "can_edit_verification": _can_edit_verification_entry(user, entry),
    }
