"""
Derived header fields for Exam Moderation Step 5 (Moderation Form foundation).

Kept separate from views so templates and tests can reuse the same derivation logic.
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import date

from django.utils import timezone

from .models import ExamModerationRequest


def creator_branch_display(req: ExamModerationRequest) -> str:
    """Campus/branch of the moderation creator (StaffProfile.branch), matching Step 4 ToS Branch column."""
    profile = getattr(req.created_by, "staff_profile", None)
    if profile and getattr(profile, "branch", None):
        return profile.get_branch_display()
    return "—"


def owner_display_name(req: ExamModerationRequest) -> str:
    """Course teacher / coordinator line: prefer StaffProfile.name, then User full name."""
    owner = req.owner
    profile = getattr(owner, "staff_profile", None)
    if profile and getattr(profile, "name", None):
        return profile.name.strip()
    return (owner.get_full_name() or owner.username or "").strip() or "—"


def section_numbers_display(req: ExamModerationRequest) -> str:
    """
    Best-effort section / question listing from Mapping Matrix rows (Section label + Q. No.).
    Returns "—" when there are no mapping rows.
    """
    rows = list(req.mapping_rows.all().order_by("sort_order", "id"))
    if not rows:
        return "—"
    groups: OrderedDict[str, list[str]] = OrderedDict()
    for r in rows:
        sec = (r.section_label or "").strip() or "Section"
        qn = (r.question_no or "").strip()
        groups.setdefault(sec, [])
        if qn and qn not in groups[sec]:
            groups[sec].append(qn)
    parts: list[str] = []
    for sec, nums in groups.items():
        if nums:
            parts.append(f"{sec}: {', '.join(nums)}")
        else:
            parts.append(sec)
    return "; ".join(parts) if parts else "—"


def step5_semester_calendar_digit(for_date: date) -> str | None:
    """
    Step 5 display: semester 1 for Sep–Jan, semester 2 for Feb–Jun.
    Jul–Aug return semester 3.
    """
    m = for_date.month
    if m in (9, 10, 11, 12, 1):
        return "1"
    if m in (2, 3, 4, 5, 6):
        return "2"
    if m in (7, 8):
        return "3"
    return None


def semester_display_for_step5(req: ExamModerationRequest) -> str:
    """Semester shown in Step 5 header: calendar-based 1/2, else stored semester (e.g. Jul–Aug)."""
    today = timezone.localdate()
    digit = step5_semester_calendar_digit(today)
    if digit is not None:
        return digit
    stored = (req.semester or "").strip()
    return stored or "—"


def section_numbers_header_display(req: ExamModerationRequest) -> str:
    """
    Section numbers shown on the Step 5 header.

    We intentionally do NOT auto-derive this from the Mapping Matrix, because the lecturer
    provides this header value explicitly (e.g. "1,2,3"). Auto-derivation can produce
    confusing values like "Section A: 1, 2; Section B: 3, 4".
    """
    manual = (getattr(req, "section_numbers_text", None) or "").strip()
    if manual:
        return manual
    return "—"


def date_for_moderation_value(req: ExamModerationRequest) -> date | None:
    """
    System-derived date for moderation when the workflow has a clear timestamp:
    prefer moderator assignment, else submission to Program Coordinator.
    """
    dt = None
    if req.moderator_assigned_at:
        dt = req.moderator_assigned_at
    elif req.submitted_at:
        dt = req.submitted_at
    if not dt:
        return None
    if timezone.is_aware(dt):
        return timezone.localtime(dt).date()
    return dt.date() if hasattr(dt, "date") else None


def build_moderation_form_header_context(req: ExamModerationRequest) -> dict:
    """Read-only header fields for Step 5 Moderation Form (and review pages)."""
    return {
        "branch": creator_branch_display(req),
        "semester": semester_display_for_step5(req),
        "academic_year": req.academic_year or "—",
        "course_code": req.course_code or "—",
        "course_title": req.course_title or "—",
        "unit": req.unit or "—",
        "specialization": (req.specialization or "").strip() or "—",
        "level": (req.level or "").strip() or "—",
        "section_numbers": section_numbers_header_display(req),
        "course_teacher_coordinator": owner_display_name(req),
        "date_for_moderation": date_for_moderation_value(req),
        "template_used_for": req.get_template_used_for_display(),
    }
