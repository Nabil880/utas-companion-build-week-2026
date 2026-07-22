"""Pure helpers for Staff Semester Timetable workload (COURSE-WORKSPACE-H2B-B / H2B-F).

Coordinator/Lecturer: catalog ``Course.hours_theory``.
Instructor: catalog ``Course.hours_practical`` (H2B-F).
Display codes use role-aware P suffix for Instructors (catalog code unchanged).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Sequence

from django.core.exceptions import ValidationError

from apps.course_workspace.role_display import (
    ROLE_INSTRUCTOR,
    get_course_display_code_for_role,
    primary_role_for_staff_on_offering,
)


class SectionParseError(ValidationError):
    """Raised when section input cannot be normalized to positive integers."""


def normalize_section_numbers(raw: Any) -> list[int]:
    """
    Parse a section list from staff input.

    Accepts comma-separated strings (e.g. ``"1, 3"``, ``"01, 3, 3"``) or
    sequences of ints/strings. Returns sorted unique positive integers.
    """
    if raw is None:
        raise SectionParseError("At least one section number is required.")

    if isinstance(raw, (list, tuple)):
        tokens = [str(t).strip() for t in raw if str(t).strip() != ""]
    else:
        text = str(raw).strip()
        if not text:
            raise SectionParseError("At least one section number is required.")
        tokens = [p.strip() for p in text.split(",") if p.strip()]

    if not tokens:
        raise SectionParseError("At least one section number is required.")

    values: list[int] = []
    for token in tokens:
        try:
            n = int(token, 10)
        except (TypeError, ValueError) as exc:
            raise SectionParseError(
                f"Invalid section number: {token!r}. Use positive integers only."
            ) from exc
        if n <= 0:
            raise SectionParseError(
                f"Invalid section number: {n}. Section numbers must be positive."
            )
        values.append(n)

    return sorted(set(values))


def role_key_for_timetable_offering(timetable, offering) -> str | None:
    """Primary CourseStaffAssignment role of the timetable owner on an offering."""
    if timetable is None or offering is None:
        return None
    return primary_role_for_staff_on_offering(offering, timetable.staff_profile)


def course_contact_hours(course, role_key: str | None = None) -> Decimal:
    """
    Catalog contact hours for timetable workload.

    Coordinator/Lecturer (default): ``hours_theory``.
    Instructor: ``hours_practical`` (missing/None → 0).
    """
    if (role_key or "").strip().upper() == ROLE_INSTRUCTOR:
        raw = getattr(course, "hours_practical", None)
        if raw is None:
            return Decimal("0")
        return Decimal(raw)
    raw = getattr(course, "hours_theory", None)
    if raw is None:
        return Decimal("0")
    return Decimal(raw)


def calculate_course_hours(
    course, sections: Sequence[int], role_key: str | None = None
) -> Decimal:
    """``course_contact_hours × number of distinct sections`` (role-aware)."""
    distinct = normalize_section_numbers(list(sections))
    return course_contact_hours(course, role_key=role_key) * Decimal(len(distinct))


def calculate_total_contact_hours(timetable) -> Decimal:
    """
    Official course contact total for a timetable.

    Sum of course-line ``course_hours`` plus legacy project/committee hours
    (kept for DOCX compatibility; normal UI no longer edits those fields).
    """
    total = Decimal("0")
    for line in timetable.course_lines.all():
        total += Decimal(line.course_hours or 0)
    total += Decimal(timetable.project_hours or 0)
    total += Decimal(timetable.committee_hours or 0)
    return total


def calculate_course_lines_contact_total(timetable) -> Decimal:
    """Sum of course-line ``course_hours`` only (staff-facing Total contact hours)."""
    total = Decimal("0")
    for line in timetable.course_lines.all():
        total += Decimal(line.course_hours or 0)
    return total


def _format_workload_hours(value) -> str:
    """Compact hours for weekly workload rows (e.g. ``2`` or ``1.5``)."""
    d = Decimal(str(value or 0))
    if d == d.to_integral():
        return str(int(d))
    return format(d.normalize(), "f").rstrip("0").rstrip(".") or "0"


def course_line_display_label(line, *, role_key: str | None = None) -> str:
    """Official course display: ``CODE[P] TITLE`` for workload summary / DOCX."""
    offering = getattr(line, "course_offering", None)
    course = getattr(offering, "course", None) if offering is not None else None
    raw = (getattr(course, "code", None) or "").strip()
    title = (getattr(course, "title", None) or "").strip()
    if role_key is None and offering is not None:
        timetable = getattr(line, "timetable", None)
        if timetable is not None:
            role_key = role_key_for_timetable_offering(timetable, offering)
    code = get_course_display_code_for_role(raw, role_key) if raw else ""
    if code and title:
        return f"{code} {title}"
    return code or title or "Course"


@dataclass(frozen=True)
class WeeklyWorkloadSummaryRow:
    label: str
    hours: Decimal
    row_type: str  # COURSE | CUSTOM
    sort_order: int

    @property
    def hours_display(self) -> str:
        return _format_workload_hours(self.hours)

    @property
    def text(self) -> str:
        return f"{self.label} — {self.hours_display}"


@dataclass(frozen=True)
class WeeklyWorkloadSummary:
    rows: tuple[WeeklyWorkloadSummaryRow, ...]
    course_contact_hours_total: Decimal
    weekly_workload_hours_total: Decimal

    def as_template_rows(self) -> list[dict[str, str]]:
        """Dict rows for Django templates (label / hours / text / kind)."""
        out: list[dict[str, str]] = []
        for row in self.rows:
            out.append(
                {
                    "label": row.label,
                    "hours": row.hours_display,
                    "text": row.text,
                    "kind": row.row_type.lower(),
                    "row_type": row.row_type,
                }
            )
        return out


def build_weekly_workload_summary(timetable) -> WeeklyWorkloadSummary:
    """
    Canonical weekly workload summary for Staff Timetable web + DOCX (H2B-G).

    - Course rows: one per course line (grouped by course, not section/room).
    - Custom rows: grouped by activity title (location ignored for grouping).
    - Course hours: role-aware course_line.course_hours.
    - Custom hours: sum of block durations (minutes / 60).
    """
    from apps.course_workspace.timetable_constants import (
        BLOCK_TYPE_CUSTOM,
        DAY_MON,
        DAY_SUN,
        DAY_THU,
        DAY_TUE,
        DAY_WED,
    )

    day_order = {DAY_SUN: 0, DAY_MON: 1, DAY_TUE: 2, DAY_WED: 3, DAY_THU: 4}
    rows: list[WeeklyWorkloadSummaryRow] = []
    sort_i = 0

    lines = list(
        timetable.course_lines.select_related("course_offering__course").order_by(
            "sort_order", "pk"
        )
    )
    course_total = Decimal("0")
    for line in lines:
        hours = Decimal(line.course_hours or 0)
        course_total += hours
        role = role_key_for_timetable_offering(timetable, line.course_offering)
        label = course_line_display_label(line, role_key=role)
        rows.append(
            WeeklyWorkloadSummaryRow(
                label=label,
                hours=hours,
                row_type="COURSE",
                sort_order=sort_i,
            )
        )
        sort_i += 1

    custom_blocks = [
        b
        for b in timetable.grid_blocks.all()
        if (b.block_type or "") == BLOCK_TYPE_CUSTOM
    ]
    custom_blocks.sort(
        key=lambda b: (
            day_order.get(b.day, 99),
            int(b.start_minutes or 0),
            (b.custom_label or b.label or "").lower(),
            b.pk or 0,
        )
    )
    custom_merged: dict[str, dict] = {}
    for block in custom_blocks:
        display = (block.custom_label or "").strip()
        if not display:
            raw = (block.label or "Custom activity").strip()
            display = raw.split(" // ", 1)[0].strip() or "Custom activity"
        start = int(block.start_minutes or 0)
        end = int(block.end_minutes or 0)
        hours = Decimal(max(end - start, 0)) / Decimal(60)
        key = display.casefold()
        if key not in custom_merged:
            custom_merged[key] = {
                "display": display,
                "hours": Decimal("0"),
                "order": sort_i,
            }
            sort_i += 1
        custom_merged[key]["hours"] += hours

    for item in sorted(custom_merged.values(), key=lambda x: x["order"]):
        rows.append(
            WeeklyWorkloadSummaryRow(
                label=item["display"],
                hours=item["hours"],
                row_type="CUSTOM",
                sort_order=item["order"],
            )
        )

    weekly_total = sum((r.hours for r in rows), Decimal("0"))
    return WeeklyWorkloadSummary(
        rows=tuple(rows),
        course_contact_hours_total=course_total,
        weekly_workload_hours_total=weekly_total,
    )


def build_weekly_workload_rows(timetable) -> list[dict[str, str]]:
    """Template-friendly rows from the canonical weekly workload summary."""
    return build_weekly_workload_summary(timetable).as_template_rows()


def expected_section_duration_minutes(course_line) -> int:
    """Catalog contact hours × 60 — duration each section block must occupy."""
    hours = Decimal(course_line.catalog_contact_hours or 0)
    return int(hours * 60)


def minutes_to_time_label(minutes: int) -> str:
    """Format minutes-from-midnight as HH:MM (24-hour; used in compact grid axes)."""
    h, m = divmod(int(minutes), 60)
    return f"{h:02d}:{m:02d}"


def minutes_to_staff_time_label(minutes: int) -> str:
    """Staff-facing clock label, e.g. ``8:00 AM`` or ``10:30 PM``."""
    h, m = divmod(int(minutes), 60)
    suffix = "AM" if h < 12 else "PM"
    h12 = h % 12
    if h12 == 0:
        h12 = 12
    if m == 0:
        return f"{h12}:00 {suffix}"
    return f"{h12}:{m:02d} {suffix}"


def format_staff_time_range(start_minutes: int, end_minutes: int) -> str:
    """Staff-facing range, e.g. ``8:00 AM – 10:00 AM``."""
    return (
        f"{minutes_to_staff_time_label(start_minutes)} – "
        f"{minutes_to_staff_time_label(end_minutes)}"
    )


def iter_grid_slot_starts(
    *,
    grid_start: int = 8 * 60,
    grid_end: int = 18 * 60,
    slot: int = 30,
) -> list[int]:
    """Start minutes for each half-hour row from grid_start to grid_end (exclusive end)."""
    return list(range(grid_start, grid_end, slot))


def make_grid_block_label(
    course_line,
    section_number: int,
    *,
    location: str = "",
    role_key: str | None = None,
) -> str:
    """Cached grid label: ``CODE[P] // section[ // location]``."""
    offering = getattr(course_line, "course_offering", None)
    course = getattr(offering, "course", None) if offering is not None else None
    raw = (getattr(course, "code", None) or "").strip() or "?"
    code = get_course_display_code_for_role(raw, role_key)
    parts = [code, str(int(section_number))]
    loc = (location or "").strip()
    if loc:
        parts.append(loc)
    return " // ".join(parts)


def make_custom_grid_block_label(title: str, location: str = "") -> str:
    """Custom activity label; append location when provided."""
    base = (title or "").strip() or "Custom activity"
    loc = (location or "").strip()
    if loc:
        return f"{base} // {loc}"
    return base


def minutes_aligned_to_slot(minutes: int, slot: int = 30) -> bool:
    return minutes % slot == 0


def validate_grid_time_range(
    start_minutes: int,
    end_minutes: int,
    *,
    grid_start: int,
    grid_end: int,
    slot: int,
) -> None:
    if start_minutes < grid_start or end_minutes > grid_end:
        raise ValidationError(
            f"Grid times must be within {grid_start // 60:02d}:00–{grid_end // 60:02d}:00."
        )
    if end_minutes <= start_minutes:
        raise ValidationError("End time must be after start time.")
    if not minutes_aligned_to_slot(start_minutes, slot) or not minutes_aligned_to_slot(
        end_minutes, slot
    ):
        raise ValidationError(
            f"Grid times must align to {slot}-minute boundaries."
        )
