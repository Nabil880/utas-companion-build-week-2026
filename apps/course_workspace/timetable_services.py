"""Staff Semester Timetable services (COURSE-WORKSPACE-H2B-B).

Models/services only — no create/edit/submit UI, no DOCX generation.

``archive_staff_timetables_for_scope`` is implemented for later H1F-A
integration but is **not wired** into CourseTermArchiveRequest approval yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.deputy_pc import user_is_deputy_pc
from apps.accounts.pc_initiator_routing import (
    pc_stage_candidates_for_submit,
    pc_stage_requires_deputy_assignee,
)
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import get_effective_role_key
from apps.accounts.utas_branches import branch_from_config_value
from apps.catalog.leadership_course_scope import leadership_unit_label_matches
from apps.catalog.models import AcademicTermSequence
from apps.course_workspace.models import (
    CourseOffering,
    StaffSemesterTimetable,
    StaffTimetableCourseLine,
    StaffTimetableGridBlock,
)
from apps.course_workspace.scoping import (
    offering_matches_manage_scope,
    resolve_workspace_manage_scope,
    user_is_assigned_to_offering,
)
from apps.course_workspace.role_display import get_course_display_code_for_role
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_APPROVED,
    AUDIT_STAFF_TIMETABLE_CREATED,
    AUDIT_STAFF_TIMETABLE_RETURNED,
    AUDIT_STAFF_TIMETABLE_REVISION_STARTED,
    AUDIT_STAFF_TIMETABLE_SUBMITTED,
    AUDIT_STAFF_TIMETABLE_UPDATED,
    BLOCK_TYPE_COURSE_SECTION,
    BLOCK_TYPE_CUSTOM,
    CUSTOM_ACTIVITY_LABEL_MAX,
    DAY_LABELS,
    EDITABLE_STATUSES,
    GRID_END_MINUTES,
    GRID_INCOMPLETE_MESSAGE,
    GRID_LOCATION_REQUIRED_MESSAGE,
    GRID_SLOT_MINUTES,
    GRID_START_MINUTES,
    NO_APPROVER_MESSAGE,
    NO_DEPUTY_PC_MESSAGE,
    STATUS_APPROVED,
    STATUS_ARCHIVED,
    STATUS_DRAFT,
    STATUS_RETURNED,
    STATUS_REVISION_DRAFT,
    STATUS_SUBMITTED,
    SUBMITTABLE_STATUSES,
)
from apps.course_workspace.timetable_helpers import (
    calculate_course_hours,
    course_contact_hours,
    expected_section_duration_minutes,
    format_staff_time_range,
    make_custom_grid_block_label,
    make_grid_block_label,
    normalize_section_numbers,
    role_key_for_timetable_offering,
    validate_grid_time_range,
)
from apps.course_workspace.timetable_signatures import clear_timetable_signatures
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log


@dataclass(frozen=True)
class TimetableCreateResult:
    ok: bool
    timetable: StaffSemesterTimetable | None = None
    created: bool = False
    error: str = ""


def _normalize_branch(branch: str) -> str:
    raw = (branch or "").strip()
    return branch_from_config_value(raw) or normalize_branch_value(raw) or raw


def _audit_scope_for_timetable(tt: StaffSemesterTimetable) -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=normalize_branch_value(tt.branch) or (tt.branch or ""),
        unit=(tt.unit or "").strip(),
        department="",
        course_code="",
        specialization=(tt.specialization or "").strip(),
    )


def _timetable_audit_payload(tt: StaffSemesterTimetable) -> dict:
    return {
        "timetable_id": tt.pk,
        "staff_profile_id": tt.staff_profile_id,
        "term_id": tt.term_id,
        "term_label": tt.term.term_label if tt.term_id else "",
        "branch": tt.branch,
        "unit": tt.unit,
        "specialization": tt.specialization,
        "status": tt.status,
        "project_hours": str(tt.project_hours),
        "committee_hours": str(tt.committee_hours),
        "submitted_to_id": tt.submitted_to_id,
        "reviewed_by_id": tt.reviewed_by_id,
        "review_remarks": tt.review_remarks,
        "generated_docx": bool(tt.generated_docx),
        "generated_at": tt.generated_at.isoformat() if tt.generated_at else None,
        "generated_by_id": tt.generated_by_id,
    }


def _log_timetable(actor, action: str, tt: StaffSemesterTimetable, *, before=None, after=None):
    create_audit_log(
        actor,
        action,
        "StaffSemesterTimetable",
        tt.pk,
        before=before,
        after=after if after is not None else _timetable_audit_payload(tt),
        scope=_audit_scope_for_timetable(tt),
    )


def create_or_get_staff_timetable(
    user: AbstractBaseUser | None,
    term: AcademicTermSequence | None = None,
) -> TimetableCreateResult:
    """
    Create or fetch the active (non-archived) staff timetable for the user.

    Resolves current term via Course Workspace resolver when ``term`` is omitted.
    Does not create when no valid term / staff profile exists.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return TimetableCreateResult(ok=False, error="Authentication required.")
    if not has_staff_profile(user):
        return TimetableCreateResult(
            ok=False,
            error="A staff profile is required to create a staff timetable.",
        )

    from apps.course_workspace.services import (
        CURRENT_TERM_NOT_CONFIGURED,
        resolve_current_term_result,
    )

    if term is None:
        term, term_error = resolve_current_term_result()
        if term is None:
            return TimetableCreateResult(
                ok=False,
                error=term_error or CURRENT_TERM_NOT_CONFIGURED,
            )

    profile = user.staff_profile
    branch = _normalize_branch(profile.branch or "")
    if not branch:
        return TimetableCreateResult(
            ok=False,
            error="Your staff profile branch is not configured. "
            "Please contact the system administrator.",
        )
    unit = (profile.unit or "").strip()
    specialization = (profile.specialization or "").strip()

    existing = (
        StaffSemesterTimetable.objects.filter(
            staff_profile=profile,
            term=term,
            branch=branch,
        )
        .exclude(status=STATUS_ARCHIVED)
        .first()
    )
    if existing is not None:
        return TimetableCreateResult(ok=True, timetable=existing, created=False)

    with transaction.atomic():
        tt = StaffSemesterTimetable.objects.create(
            staff_profile=profile,
            term=term,
            branch=branch,
            unit=unit,
            specialization=specialization,
            status=STATUS_DRAFT,
            created_by=user,
        )
        _log_timetable(user, AUDIT_STAFF_TIMETABLE_CREATED, tt)
    return TimetableCreateResult(ok=True, timetable=tt, created=True)


def _same_branch_unit(user, timetable: StaffSemesterTimetable) -> bool:
    if not has_staff_profile(user):
        return False
    profile = user.staff_profile
    if not branches_equivalent(profile.branch, timetable.branch):
        return False
    return leadership_unit_label_matches(
        (timetable.unit or "").strip(),
        (profile.unit or "").strip(),
    )


def user_can_view_staff_timetable(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if not has_staff_profile(user):
        return False
    if timetable.staff_profile_id == user.staff_profile.pk:
        return True
    # Cross-branch denied for all non-superuser paths below
    if not branches_equivalent(user.staff_profile.branch, timetable.branch):
        return False
    if timetable.submitted_to_id and timetable.submitted_to_id == user.pk:
        return True
    role = get_effective_role_key(user)
    if role in ("PROGRAM_COORDINATOR", "HOU") and _same_branch_unit(user, timetable):
        return True
    if user_is_deputy_pc(user) and _same_branch_unit(user, timetable):
        return True
    return False


def user_can_edit_staff_timetable(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if not has_staff_profile(user):
        return False
    if timetable.staff_profile_id != user.staff_profile.pk:
        return False
    return timetable.status in EDITABLE_STATUSES


def _user_may_use_offering_on_timetable(
    user: AbstractBaseUser,
    timetable: StaffSemesterTimetable,
    offering: CourseOffering,
) -> bool:
    if getattr(user, "is_superuser", False):
        return True
    scope = resolve_workspace_manage_scope(user)
    if scope.scope_type != "NONE" and offering_matches_manage_scope(offering, scope):
        # Management scope may edit own timetable lines for in-scope offerings
        if has_staff_profile(user) and timetable.staff_profile_id == user.staff_profile.pk:
            return True
    return user_is_assigned_to_offering(user, offering)


def add_or_update_timetable_course_line(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
    course_offering: CourseOffering,
    sections_raw: str,
) -> StaffTimetableCourseLine:
    if not user_can_edit_staff_timetable(user, timetable):
        raise PermissionDenied("You cannot edit this staff timetable.")

    if course_offering.term_id != timetable.term_id:
        raise ValidationError("Course offering must match the timetable term.")
    if not branches_equivalent(course_offering.branch, timetable.branch):
        raise ValidationError("Course offering must match the timetable branch.")

    if not _user_may_use_offering_on_timetable(user, timetable, course_offering):
        raise PermissionDenied(
            "You may only add courses assigned to you for this term "
            "(or within your management scope)."
        )

    sections = normalize_section_numbers(sections_raw)
    role_key = role_key_for_timetable_offering(timetable, course_offering)
    contact = course_contact_hours(course_offering.course, role_key=role_key)
    hours = contact * Decimal(len(sections))
    # Defensive: same as calculate_course_hours
    _ = calculate_course_hours(course_offering.course, sections, role_key=role_key)

    before = _timetable_audit_payload(timetable)
    with transaction.atomic():
        line, _created = StaffTimetableCourseLine.objects.update_or_create(
            timetable=timetable,
            course_offering=course_offering,
            defaults={
                "sections_raw": (sections_raw or "").strip(),
                "sections_normalized": sections,
                "catalog_contact_hours": contact,
                "course_hours": hours,
            },
        )
        timetable.save(update_fields=["updated_at"])
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_UPDATED,
            timetable,
            before=before,
            after={
                **_timetable_audit_payload(timetable),
                "course_line_id": line.pk,
                "course_offering_id": course_offering.pk,
                "sections_normalized": sections,
                "catalog_contact_hours": str(contact),
                "course_hours": str(hours),
                "change": "course_line_upsert",
            },
        )
    return line


def remove_timetable_course_line(
    user: AbstractBaseUser | None,
    course_line: StaffTimetableCourseLine,
) -> None:
    timetable = course_line.timetable
    if not user_can_edit_staff_timetable(user, timetable):
        raise PermissionDenied("You cannot edit this staff timetable.")

    before = _timetable_audit_payload(timetable)
    line_id = course_line.pk
    offering_id = course_line.course_offering_id
    with transaction.atomic():
        course_line.grid_blocks.all().delete()
        course_line.delete()
        timetable.save(update_fields=["updated_at"])
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_UPDATED,
            timetable,
            before=before,
            after={
                **_timetable_audit_payload(timetable),
                "removed_course_line_id": line_id,
                "course_offering_id": offering_id,
                "change": "course_line_removed",
            },
        )


def _blocks_overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def _first_overlapping_block(
    timetable: StaffSemesterTimetable,
    *,
    day: str,
    start_minutes: int,
    end_minutes: int,
) -> StaffTimetableGridBlock | None:
    for other in timetable.grid_blocks.filter(day=day).order_by("start_minutes", "pk"):
        if _blocks_overlap(
            int(start_minutes),
            int(end_minutes),
            other.start_minutes,
            other.end_minutes,
        ):
            return other
    return None


def grid_overlap_error_message(conflicting: StaffTimetableGridBlock) -> str:
    """Staff-facing overlap message naming the conflicting block."""
    day_label = DAY_LABELS.get(conflicting.day, conflicting.get_day_display())
    time_range = format_staff_time_range(
        conflicting.start_minutes, conflicting.end_minutes
    )
    label = (conflicting.label or "another block").strip() or "another block"
    return (
        f"This block overlaps with {label} on {day_label}, {time_range}. "
        f"Please choose another time."
    )


@dataclass(frozen=True)
class GridSectionCoverageRow:
    course_line_id: int
    course_code: str
    sections_entered: tuple[int, ...]
    sections_placed: tuple[int, ...]
    sections_missing: tuple[int, ...]


def build_grid_section_coverage(
    timetable: StaffSemesterTimetable,
) -> list[GridSectionCoverageRow]:
    """Per course line: entered vs placed section numbers."""
    rows: list[GridSectionCoverageRow] = []
    lines = timetable.course_lines.select_related("course_offering__course").order_by(
        "sort_order", "pk"
    )
    for line in lines:
        entered = tuple(int(s) for s in (line.sections_normalized or []))
        # Only course-section blocks count toward required placement.
        placed_set = {
            int(b.section_number)
            for b in line.grid_blocks.all()
            if b.block_type == BLOCK_TYPE_COURSE_SECTION
            and b.section_number is not None
        }
        placed = tuple(s for s in entered if s in placed_set)
        missing = tuple(s for s in entered if s not in placed_set)
        raw = (
            line.course_offering.course.code
            if line.course_offering_id and line.course_offering.course_id
            else "?"
        )
        role_key = role_key_for_timetable_offering(timetable, line.course_offering)
        code = get_course_display_code_for_role(raw, role_key)
        rows.append(
            GridSectionCoverageRow(
                course_line_id=line.pk,
                course_code=code,
                sections_entered=entered,
                sections_placed=placed,
                sections_missing=missing,
            )
        )
    return rows


def is_grid_placement_complete(timetable: StaffSemesterTimetable) -> bool:
    """True when every entered section on every course line has a grid block."""
    if not timetable.course_lines.exists():
        return False
    for row in build_grid_section_coverage(timetable):
        if row.sections_missing:
            return False
        if not row.sections_entered:
            return False
    return True


def course_section_blocks_missing_location(timetable: StaffSemesterTimetable) -> bool:
    """True when any COURSE_SECTION block has a blank location."""
    for block in timetable.grid_blocks.filter(block_type=BLOCK_TYPE_COURSE_SECTION):
        if not (block.location or "").strip():
            return True
    return False


def add_timetable_grid_block(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
    course_line: StaffTimetableCourseLine,
    *,
    day: str,
    start_minutes: int,
    end_minutes: int,
    section_number: int,
    location: str = "",
) -> StaffTimetableGridBlock:
    if not user_can_edit_staff_timetable(user, timetable):
        raise PermissionDenied("You cannot edit this staff timetable.")
    if course_line.timetable_id != timetable.pk:
        raise ValidationError("Course line does not belong to this timetable.")

    day_key = (day or "").strip().upper()
    valid_days = {c.value for c in StaffTimetableGridBlock.Day}
    if day_key not in valid_days:
        raise ValidationError("Day must be Sunday–Thursday (SUN–THU).")

    loc = (location or "").strip()
    if not loc:
        raise ValidationError("Room/Location is required for course-section blocks.")

    validate_grid_time_range(
        int(start_minutes),
        int(end_minutes),
        grid_start=GRID_START_MINUTES,
        grid_end=GRID_END_MINUTES,
        slot=GRID_SLOT_MINUTES,
    )

    sections = course_line.sections_normalized or []
    if int(section_number) not in [int(s) for s in sections]:
        raise ValidationError(
            "Section number must exist on the course line sections list."
        )

    expected = expected_section_duration_minutes(course_line)
    actual = int(end_minutes) - int(start_minutes)
    role_key = role_key_for_timetable_offering(timetable, course_line.course_offering)
    hours_word = "practical" if (role_key or "") == "INSTRUCTOR" else "theory"
    if expected <= 0:
        raise ValidationError(
            f"Course {hours_word} contact hours are not set; cannot place a grid block."
        )
    if actual != expected:
        raise ValidationError(
            f"Section block duration must be {expected} minutes "
            f"({course_line.catalog_contact_hours} {hours_word} hour(s)). "
            f"Got {actual} minutes."
        )

    # One course-section block per section on a course line
    if course_line.grid_blocks.filter(
        block_type=BLOCK_TYPE_COURSE_SECTION,
        section_number=int(section_number),
    ).exists():
        raise ValidationError(
            f"Section {section_number} is already placed on the timetable grid."
        )

    conflicting = _first_overlapping_block(
        timetable,
        day=day_key,
        start_minutes=int(start_minutes),
        end_minutes=int(end_minutes),
    )
    if conflicting is not None:
        raise ValidationError(grid_overlap_error_message(conflicting))

    label = make_grid_block_label(
        course_line,
        int(section_number),
        location=loc,
        role_key=role_key,
    )
    before = _timetable_audit_payload(timetable)
    with transaction.atomic():
        block = StaffTimetableGridBlock.objects.create(
            timetable=timetable,
            block_type=BLOCK_TYPE_COURSE_SECTION,
            course_line=course_line,
            day=day_key,
            start_minutes=int(start_minutes),
            end_minutes=int(end_minutes),
            section_number=int(section_number),
            custom_label="",
            location=loc[:100],
            label=label[:160],
        )
        timetable.save(update_fields=["updated_at"])
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_UPDATED,
            timetable,
            before=before,
            after={
                **_timetable_audit_payload(timetable),
                "grid_block_id": block.pk,
                "change": "grid_block_added",
                "block_type": BLOCK_TYPE_COURSE_SECTION,
                "location": loc[:100],
            },
        )
    return block


def add_timetable_custom_grid_block(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
    *,
    day: str,
    start_minutes: int,
    end_minutes: int,
    custom_label: str,
    location: str = "",
) -> StaffTimetableGridBlock:
    """Place a custom activity block (does not satisfy course-section coverage)."""
    if not user_can_edit_staff_timetable(user, timetable):
        raise PermissionDenied("You cannot edit this staff timetable.")

    day_key = (day or "").strip().upper()
    valid_days = {c.value for c in StaffTimetableGridBlock.Day}
    if day_key not in valid_days:
        raise ValidationError("Day must be Sunday–Thursday (SUN–THU).")

    title = (custom_label or "").strip()
    if not title:
        raise ValidationError("Enter an activity title.")
    if len(title) > CUSTOM_ACTIVITY_LABEL_MAX:
        raise ValidationError(
            f"Activity title must be at most {CUSTOM_ACTIVITY_LABEL_MAX} characters."
        )
    loc = (location or "").strip()

    validate_grid_time_range(
        int(start_minutes),
        int(end_minutes),
        grid_start=GRID_START_MINUTES,
        grid_end=GRID_END_MINUTES,
        slot=GRID_SLOT_MINUTES,
    )

    conflicting = _first_overlapping_block(
        timetable,
        day=day_key,
        start_minutes=int(start_minutes),
        end_minutes=int(end_minutes),
    )
    if conflicting is not None:
        raise ValidationError(grid_overlap_error_message(conflicting))

    label = make_custom_grid_block_label(title, loc)
    before = _timetable_audit_payload(timetable)
    with transaction.atomic():
        block = StaffTimetableGridBlock.objects.create(
            timetable=timetable,
            block_type=BLOCK_TYPE_CUSTOM,
            course_line=None,
            day=day_key,
            start_minutes=int(start_minutes),
            end_minutes=int(end_minutes),
            section_number=None,
            custom_label=title,
            location=loc[:100],
            label=label[:160],
        )
        timetable.save(update_fields=["updated_at"])
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_UPDATED,
            timetable,
            before=before,
            after={
                **_timetable_audit_payload(timetable),
                "grid_block_id": block.pk,
                "change": "grid_block_added",
                "block_type": BLOCK_TYPE_CUSTOM,
                "location": loc[:100],
            },
        )
    return block

def remove_timetable_grid_block(
    user: AbstractBaseUser | None,
    block: StaffTimetableGridBlock,
) -> None:
    timetable = block.timetable
    if not user_can_edit_staff_timetable(user, timetable):
        raise PermissionDenied("You cannot edit this staff timetable.")

    before = _timetable_audit_payload(timetable)
    block_id = block.pk
    with transaction.atomic():
        block.delete()
        timetable.save(update_fields=["updated_at"])
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_UPDATED,
            timetable,
            before=before,
            after={
                **_timetable_audit_payload(timetable),
                "removed_grid_block_id": block_id,
                "change": "grid_block_removed",
            },
        )


def _resolve_submit_approver(
    user: AbstractBaseUser,
    timetable: StaffSemesterTimetable,
) -> AbstractBaseUser:
    """Pick first scoped PC / Deputy PC candidate; raise ValidationError on failure."""
    # Keep specialization snapshot aligned with staff profile when still blank
    # (legacy rows created before specialization was set on the profile).
    if not (timetable.specialization or "").strip():
        profile_spec = ""
        if has_staff_profile(user):
            profile_spec = (user.staff_profile.specialization or "").strip()
        if not profile_spec and timetable.staff_profile_id:
            profile_spec = (timetable.staff_profile.specialization or "").strip()
        if profile_spec:
            timetable.specialization = profile_spec
            timetable.save(update_fields=["specialization", "updated_at"])

    requires_deputy = pc_stage_requires_deputy_assignee(timetable, user)
    candidates = pc_stage_candidates_for_submit(timetable, user)
    if not candidates.exists():
        if requires_deputy:
            raise ValidationError(NO_DEPUTY_PC_MESSAGE)
        raise ValidationError(NO_APPROVER_MESSAGE)

    # Exclude self always (Deputy PC / PC must not self-approve)
    candidates = candidates.exclude(pk=user.pk)
    approver = candidates.order_by("first_name", "last_name", "username").first()
    if approver is None:
        if requires_deputy:
            raise ValidationError(NO_DEPUTY_PC_MESSAGE)
        raise ValidationError(NO_APPROVER_MESSAGE)
    return approver


def user_can_start_staff_timetable_revision(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
) -> bool:
    """True when owner or superuser may start a controlled revision of an approved timetable."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if timetable.status != STATUS_APPROVED:
        return False
    if getattr(user, "is_superuser", False):
        return True
    if not has_staff_profile(user):
        return False
    return timetable.staff_profile_id == user.staff_profile.pk


def start_staff_timetable_revision(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
) -> StaffSemesterTimetable:
    """
    Move an approved timetable into REVISION_DRAFT for re-edit and re-approval.

    Preserves any existing generated_docx as the last approved output.
    """
    if not user_can_start_staff_timetable_revision(user, timetable):
        raise PermissionDenied(
            "You cannot start a revision for this staff timetable."
        )
    if timetable.status != STATUS_APPROVED:
        raise ValidationError("Only approved timetables can be revised.")

    before = _timetable_audit_payload(timetable)
    with transaction.atomic():
        clear_timetable_signatures(timetable)
        timetable.status = STATUS_REVISION_DRAFT
        timetable.submitted_to = None
        timetable.submitted_at = None
        timetable.reviewed_by = None
        timetable.reviewed_at = None
        timetable.review_remarks = ""
        timetable.save(
            update_fields=[
                "status",
                "submitted_to",
                "submitted_at",
                "reviewed_by",
                "reviewed_at",
                "review_remarks",
                "staff_signature",
                "staff_signed_at",
                "staff_signature_uploaded_by",
                "pc_signature",
                "pc_signed_at",
                "pc_signature_uploaded_by",
                "updated_at",
            ]
        )
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_REVISION_STARTED,
            timetable,
            before=before,
            after={
                **_timetable_audit_payload(timetable),
                "preserved_generated_docx": bool(timetable.generated_docx),
            },
        )
    return timetable


def submit_staff_timetable(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
    *,
    signature_file=None,
) -> StaffSemesterTimetable:
    from apps.course_workspace.timetable_constants import (
        STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE,
    )

    if not user or not getattr(user, "is_authenticated", False):
        raise PermissionDenied("Authentication required.")
    if not has_staff_profile(user) or timetable.staff_profile_id != user.staff_profile.pk:
        if not getattr(user, "is_superuser", False):
            raise PermissionDenied("Only the timetable owner can submit.")
    if timetable.status not in SUBMITTABLE_STATUSES:
        raise ValidationError(
            "Only draft, revision, or returned timetables can be submitted."
        )
    if not timetable.course_lines.exists():
        raise ValidationError("Add at least one course before submitting.")
    if not is_grid_placement_complete(timetable):
        raise ValidationError(GRID_INCOMPLETE_MESSAGE)
    if course_section_blocks_missing_location(timetable):
        raise ValidationError(GRID_LOCATION_REQUIRED_MESSAGE)
    if signature_file is None:
        raise ValidationError(STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE)

    approver = _resolve_submit_approver(user, timetable)
    before = _timetable_audit_payload(timetable)
    now = timezone.now()
    with transaction.atomic():
        if timetable.staff_signature:
            try:
                timetable.staff_signature.delete(save=False)
            except Exception:
                pass
        timetable.staff_signature.save(
            getattr(signature_file, "name", None) or "staff_signature.png",
            signature_file,
            save=False,
        )
        timetable.staff_signed_at = now
        timetable.staff_signature_uploaded_by = user
        timetable.status = STATUS_SUBMITTED
        timetable.submitted_to = approver
        timetable.submitted_at = now
        timetable.reviewed_by = None
        timetable.reviewed_at = None
        timetable.review_remarks = ""
        # Fresh submit clears any previous PC signature on this working copy
        if timetable.pc_signature:
            try:
                timetable.pc_signature.delete(save=False)
            except Exception:
                pass
        timetable.pc_signature = None
        timetable.pc_signed_at = None
        timetable.pc_signature_uploaded_by = None
        timetable.save(
            update_fields=[
                "status",
                "submitted_to",
                "submitted_at",
                "reviewed_by",
                "reviewed_at",
                "review_remarks",
                "staff_signature",
                "staff_signed_at",
                "staff_signature_uploaded_by",
                "pc_signature",
                "pc_signed_at",
                "pc_signature_uploaded_by",
                "updated_at",
            ]
        )
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_SUBMITTED,
            timetable,
            before=before,
            after={
                **_timetable_audit_payload(timetable),
                "submitted_to_id": approver.pk,
            },
        )
    return timetable


def _user_is_timetable_approver(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if timetable.submitted_to_id and timetable.submitted_to_id == user.pk:
        return True
    return False


def user_can_review_staff_timetable(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
) -> bool:
    """True when user may approve/return a submitted timetable (or view as assignee)."""
    if not _user_is_timetable_approver(user, timetable):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return timetable.status == STATUS_SUBMITTED or bool(timetable.submitted_to_id)


def list_staff_timetables_for_reviewer(user: AbstractBaseUser | None):
    """Submitted timetables assigned to the reviewer (superuser: all submitted)."""
    qs = (
        StaffSemesterTimetable.objects.filter(status=STATUS_SUBMITTED)
        .select_related(
            "staff_profile",
            "term",
            "submitted_to",
            "created_by",
        )
        .order_by("-submitted_at", "-pk")
    )
    if not user or not getattr(user, "is_authenticated", False):
        return qs.none()
    if getattr(user, "is_superuser", False):
        return qs
    return qs.filter(submitted_to=user)


def _parse_non_negative_decimal(value, *, field_label: str) -> Decimal:
    text = str(value if value is not None else "").strip()
    if text == "":
        return Decimal("0")
    try:
        amount = Decimal(text)
    except Exception as exc:
        raise ValidationError(f"{field_label} must be a number.") from exc
    if amount < 0:
        raise ValidationError(f"{field_label} must be zero or positive.")
    return amount


def update_staff_timetable_meta(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
    *,
    project_hours=0,
    committee_hours=0,
    sunday_time_in_out: str = "",
    monday_time_in_out: str = "",
    tuesday_time_in_out: str = "",
    wednesday_time_in_out: str = "",
    thursday_time_in_out: str = "",
) -> StaffSemesterTimetable:
    """Save project/committee hours and weekday time-in/out (editable statuses only)."""
    if not user_can_edit_staff_timetable(user, timetable):
        raise PermissionDenied("You cannot edit this staff timetable.")

    project = _parse_non_negative_decimal(project_hours, field_label="Project hours")
    committee = _parse_non_negative_decimal(committee_hours, field_label="Committee hours")

    before = _timetable_audit_payload(timetable)
    with transaction.atomic():
        timetable.project_hours = project
        timetable.committee_hours = committee
        timetable.sunday_time_in_out = (sunday_time_in_out or "").strip()[:64]
        timetable.monday_time_in_out = (monday_time_in_out or "").strip()[:64]
        timetable.tuesday_time_in_out = (tuesday_time_in_out or "").strip()[:64]
        timetable.wednesday_time_in_out = (wednesday_time_in_out or "").strip()[:64]
        timetable.thursday_time_in_out = (thursday_time_in_out or "").strip()[:64]
        timetable.save(
            update_fields=[
                "project_hours",
                "committee_hours",
                "sunday_time_in_out",
                "monday_time_in_out",
                "tuesday_time_in_out",
                "wednesday_time_in_out",
                "thursday_time_in_out",
                "updated_at",
            ]
        )
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_UPDATED,
            timetable,
            before=before,
            after={
                **_timetable_audit_payload(timetable),
                "change": "meta_updated",
            },
        )
    return timetable


def get_active_staff_timetable_for_user(
    user: AbstractBaseUser | None,
    term: AcademicTermSequence | None = None,
) -> StaffSemesterTimetable | None:
    """Return the user's non-archived timetable for the term (no create)."""
    if not user or not getattr(user, "is_authenticated", False):
        return None
    if not has_staff_profile(user):
        return None
    from apps.course_workspace.services import resolve_current_term_result

    if term is None:
        term, _err = resolve_current_term_result()
        if term is None:
            return None
    branch = _normalize_branch(user.staff_profile.branch or "")
    if not branch:
        return None
    return (
        StaffSemesterTimetable.objects.filter(
            staff_profile=user.staff_profile,
            term=term,
            branch=branch,
        )
        .exclude(status=STATUS_ARCHIVED)
        .select_related("submitted_to", "reviewed_by", "term", "staff_profile")
        .first()
    )


def return_staff_timetable(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
    remarks: str = "",
) -> StaffSemesterTimetable:
    if not _user_is_timetable_approver(user, timetable):
        raise PermissionDenied("You are not the approver for this timetable.")
    if timetable.status != STATUS_SUBMITTED:
        raise ValidationError("Only submitted timetables can be returned.")

    before = _timetable_audit_payload(timetable)
    with transaction.atomic():
        timetable.status = STATUS_RETURNED
        timetable.reviewed_by = user
        timetable.reviewed_at = timezone.now()
        timetable.review_remarks = (remarks or "").strip()
        timetable.save(
            update_fields=[
                "status",
                "reviewed_by",
                "reviewed_at",
                "review_remarks",
                "updated_at",
            ]
        )
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_RETURNED,
            timetable,
            before=before,
        )
    return timetable


def approve_staff_timetable(
    user: AbstractBaseUser | None,
    timetable: StaffSemesterTimetable,
    remarks: str = "",
    *,
    signature_file=None,
) -> StaffSemesterTimetable:
    from apps.course_workspace.timetable_constants import (
        STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE,
    )

    if not _user_is_timetable_approver(user, timetable):
        raise PermissionDenied("You are not the approver for this timetable.")
    if timetable.status != STATUS_SUBMITTED:
        raise ValidationError("Only submitted timetables can be approved.")
    if signature_file is None:
        raise ValidationError(STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE)

    before = _timetable_audit_payload(timetable)
    now = timezone.now()
    with transaction.atomic():
        if timetable.pc_signature:
            try:
                timetable.pc_signature.delete(save=False)
            except Exception:
                pass
        timetable.pc_signature.save(
            getattr(signature_file, "name", None) or "pc_signature.png",
            signature_file,
            save=False,
        )
        timetable.pc_signed_at = now
        timetable.pc_signature_uploaded_by = user
        timetable.status = STATUS_APPROVED
        timetable.reviewed_by = user
        timetable.reviewed_at = now
        timetable.review_remarks = (remarks or "").strip()
        timetable.save(
            update_fields=[
                "status",
                "reviewed_by",
                "reviewed_at",
                "review_remarks",
                "pc_signature",
                "pc_signed_at",
                "pc_signature_uploaded_by",
                "updated_at",
            ]
        )
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_APPROVED,
            timetable,
            before=before,
        )
    return timetable


def archive_staff_timetables_for_scope(
    *,
    term: AcademicTermSequence,
    branch: str,
    unit: str,
    note: str = "",
    actor: AbstractBaseUser | None = None,
) -> int:
    """
    Archive active staff timetables for term + branch + unit.

    Deferred wiring: not called from CourseTermArchiveRequest approval (H1F-A).
    Returns count of timetables archived.
    """
    branch_norm = _normalize_branch(branch)
    unit_val = (unit or "").strip()
    qs = StaffSemesterTimetable.objects.filter(
        term=term,
        branch=branch_norm,
    ).exclude(status=STATUS_ARCHIVED)
    count = 0
    now = timezone.now()
    for tt in qs:
        if not leadership_unit_label_matches(unit_val, tt.unit or ""):
            continue
        before = _timetable_audit_payload(tt)
        tt.status = STATUS_ARCHIVED
        tt.archived_at = now
        tt.archive_note = (note or "").strip()
        tt.save(update_fields=["status", "archived_at", "archive_note", "updated_at"])
        if actor is not None:
            _log_timetable(
                actor,
                AUDIT_STAFF_TIMETABLE_UPDATED,
                tt,
                before=before,
                after={**_timetable_audit_payload(tt), "change": "archived_for_scope"},
            )
        count += 1
    return count
