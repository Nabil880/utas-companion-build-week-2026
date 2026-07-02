"""
FYP Project Logbook entry services (C6B).
"""

from __future__ import annotations

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .audit import log_fyp
from .models import (
    FYPProjectLogbookEntry,
    FYPProjectLogbookEntryAttendanceStatus,
    FYPProjectLogbookEntryStatus,
    FYPProjectLogbookEntryStudentAttendance,
    FYPProjectLogbookMeetingType,
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
)
from . import permissions as perm


def get_next_logbook_entry_no(workspace: FYPProjectWorkspace) -> int:
    current = workspace.logbook_entries.aggregate(max_no=Max("entry_no"))["max_no"]
    return (current or 0) + 1


def _validate_required_fields(
    *,
    entry_date,
    work_completed: str,
    next_actions: str,
) -> None:
    if entry_date is None:
        raise ValueError("Entry date is required.")
    if not (work_completed or "").strip():
        raise ValueError("Work completed is required.")
    if not (next_actions or "").strip():
        raise ValueError("Next actions are required.")


def create_logbook_entry(
    *,
    workspace: FYPProjectWorkspace,
    user,
    entry_date,
    work_completed: str,
    next_actions: str,
    meeting_type: str | None = None,
    week_no: int | None = None,
    issues_or_challenges: str = "",
    supervisor_feedback: str = "",
) -> FYPProjectLogbookEntry:
    if not perm.user_may_create_logbook_entry(user, workspace):
        raise ValueError("You cannot create logbook entries for this workspace.")
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        raise ValueError("Logbook entries can only be added to active workspaces.")
    _validate_required_fields(
        entry_date=entry_date,
        work_completed=work_completed,
        next_actions=next_actions,
    )
    with transaction.atomic():
        entry_no = get_next_logbook_entry_no(workspace)
        entry = FYPProjectLogbookEntry.objects.create(
            workspace=workspace,
            entry_no=entry_no,
            entry_date=entry_date,
            week_no=week_no,
            meeting_type=meeting_type or FYPProjectLogbookMeetingType.SUPERVISION_MEETING,
            work_completed=(work_completed or "").strip(),
            issues_or_challenges=(issues_or_challenges or "").strip(),
            next_actions=(next_actions or "").strip(),
            supervisor_feedback=(supervisor_feedback or "").strip(),
            status=FYPProjectLogbookEntryStatus.DRAFT,
            created_by=user,
        )
    sync_logbook_entry_attendance_rows(entry)
    log_fyp(
        user,
        "FYP_LOGBOOK_ENTRY_CREATED",
        "FYPProjectLogbookEntry",
        entry.pk,
        after={"workspace_id": workspace.pk, "entry_no": entry.entry_no},
    )
    return entry


def sync_logbook_entry_attendance_rows(entry: FYPProjectLogbookEntry) -> list[FYPProjectLogbookEntryStudentAttendance]:
    """Ensure one attendance row per current assigned student; preserve historical rows."""
    assigned_ids = set(
        entry.workspace.proposal.students.values_list("pk", flat=True)
    )
    existing = {
        row.proposal_student_id: row
        for row in entry.student_attendance.select_related("proposal_student")
    }
    rows: list[FYPProjectLogbookEntryStudentAttendance] = []
    with transaction.atomic():
        for student in entry.workspace.proposal.students.order_by("student_name", "pk"):
            row = existing.get(student.pk)
            if row is None:
                row = FYPProjectLogbookEntryStudentAttendance.objects.create(
                    entry=entry,
                    proposal_student=student,
                    attendance_status=FYPProjectLogbookEntryAttendanceStatus.NOT_SET,
                )
            rows.append(row)
        for student_id, row in existing.items():
            if student_id not in assigned_ids:
                rows.append(row)
    rows.sort(
        key=lambda row: (
            row.proposal_student.student_name if row.proposal_student_id else "",
            row.pk,
        )
    )
    return rows


def get_logbook_entry_attendance_rows(entry: FYPProjectLogbookEntry) -> list[FYPProjectLogbookEntryStudentAttendance]:
    sync_logbook_entry_attendance_rows(entry)
    return list(
        entry.student_attendance.select_related("proposal_student").order_by(
            "proposal_student__student_name", "pk"
        )
    )


def attendance_status_docx_label(status: str) -> str:
    if status == FYPProjectLogbookEntryAttendanceStatus.NOT_SET:
        return ""
    try:
        return FYPProjectLogbookEntryAttendanceStatus(status).label
    except ValueError:
        return ""


def update_logbook_entry_attendance(
    entry: FYPProjectLogbookEntry,
    attendance_data: dict,
    *,
    user,
) -> None:
    if not perm.user_may_edit_logbook_entry_attendance(user, entry):
        raise ValueError("You cannot update attendance for this logbook entry.")
    rows = sync_logbook_entry_attendance_rows(entry)
    row_by_student = {row.proposal_student_id: row for row in rows if row.proposal_student_id}
    valid_statuses = set(FYPProjectLogbookEntryAttendanceStatus.values)
    for student_pk, payload in (attendance_data or {}).items():
        row = row_by_student.get(int(student_pk))
        if row is None:
            continue
        status = (payload.get("status") or FYPProjectLogbookEntryAttendanceStatus.NOT_SET).strip()
        if status not in valid_statuses:
            raise ValueError("Invalid attendance status.")
        row.attendance_status = status
        row.notes = (payload.get("notes") or "").strip()
        row.save(update_fields=["attendance_status", "notes", "updated_at"])


def update_logbook_entry(
    *,
    entry: FYPProjectLogbookEntry,
    user,
    entry_date=None,
    meeting_type: str | None = None,
    week_no=...,
    work_completed: str | None = None,
    issues_or_challenges: str | None = None,
    next_actions: str | None = None,
    supervisor_feedback: str | None = None,
) -> FYPProjectLogbookEntry:
    if not perm.user_may_edit_logbook_entry(user, entry):
        raise ValueError("You cannot edit this logbook entry.")
    if entry.status != FYPProjectLogbookEntryStatus.DRAFT:
        raise ValueError("Only draft logbook entries can be edited.")
    if entry_date is not None:
        entry.entry_date = entry_date
    if meeting_type is not None:
        entry.meeting_type = meeting_type
    if week_no is not ...:
        entry.week_no = week_no or None
    if work_completed is not None:
        entry.work_completed = (work_completed or "").strip()
    if issues_or_challenges is not None:
        entry.issues_or_challenges = (issues_or_challenges or "").strip()
    if next_actions is not None:
        entry.next_actions = (next_actions or "").strip()
    if supervisor_feedback is not None:
        entry.supervisor_feedback = (supervisor_feedback or "").strip()
    _validate_required_fields(
        entry_date=entry.entry_date,
        work_completed=entry.work_completed,
        next_actions=entry.next_actions,
    )
    entry.save()
    log_fyp(
        user,
        "FYP_LOGBOOK_ENTRY_UPDATED",
        "FYPProjectLogbookEntry",
        entry.pk,
        after={"workspace_id": entry.workspace_id, "entry_no": entry.entry_no},
    )
    return entry


def finalize_logbook_entry(*, entry: FYPProjectLogbookEntry, user) -> FYPProjectLogbookEntry:
    if not perm.user_may_finalize_logbook_entry(user, entry):
        raise ValueError("You cannot finalize this logbook entry.")
    if entry.status != FYPProjectLogbookEntryStatus.DRAFT:
        raise ValueError("Only draft logbook entries can be finalized.")
    _validate_required_fields(
        entry_date=entry.entry_date,
        work_completed=entry.work_completed,
        next_actions=entry.next_actions,
    )
    now = timezone.now()
    entry.status = FYPProjectLogbookEntryStatus.REVIEWED
    entry.submitted_by = user
    entry.submitted_at = now
    entry.reviewed_by = user
    entry.reviewed_at = now
    entry.save(
        update_fields=[
            "status",
            "submitted_by",
            "submitted_at",
            "reviewed_by",
            "reviewed_at",
            "updated_at",
        ]
    )
    log_fyp(
        user,
        "FYP_LOGBOOK_ENTRY_FINALIZED",
        "FYPProjectLogbookEntry",
        entry.pk,
        after={"workspace_id": entry.workspace_id, "entry_no": entry.entry_no},
    )
    return entry


def delete_logbook_entry(*, entry: FYPProjectLogbookEntry, user) -> None:
    if not perm.user_may_delete_logbook_entry(user, entry):
        raise ValueError("You cannot delete this logbook entry.")
    if entry.status != FYPProjectLogbookEntryStatus.DRAFT:
        raise ValueError("Only draft logbook entries can be deleted.")
    entry_pk = entry.pk
    workspace_id = entry.workspace_id
    entry_no = entry.entry_no
    entry.delete()
    log_fyp(
        user,
        "FYP_LOGBOOK_ENTRY_DELETED",
        "FYPProjectLogbookEntry",
        entry_pk,
        after={"workspace_id": workspace_id, "entry_no": entry_no},
    )


def preview_text(value: str, *, limit: int = 80) -> str:
    text = (value or "").strip()
    if len(text) <= limit:
        return text
    return f"{text[: limit - 1].rstrip()}…"


def get_workspace_logbook_summary(workspace: FYPProjectWorkspace) -> dict:
    entries = list(
        workspace.logbook_entries.select_related("reviewed_by", "created_by").order_by(
            "-entry_date", "-entry_no", "-pk"
        )
    )
    latest = entries[0] if entries else None
    return {
        "total_entries": len(entries),
        "latest_entry_date": latest.entry_date if latest else None,
        "latest_status": latest.get_status_display() if latest else None,
        "latest_status_code": latest.status if latest else None,
        "recent_entries": entries[:5],
    }
