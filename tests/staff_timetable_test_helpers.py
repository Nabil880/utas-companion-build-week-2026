"""Shared helpers for Staff Timetable tests (H2B-D grid placement / H2B-F location)."""

from __future__ import annotations

from apps.course_workspace.timetable_constants import (
    DAY_MON,
    DAY_SUN,
    DAY_THU,
    DAY_TUE,
    DAY_WED,
    GRID_START_MINUTES,
)
from apps.course_workspace.timetable_helpers import expected_section_duration_minutes
from apps.course_workspace.timetable_services import (
    add_timetable_grid_block,
    is_grid_placement_complete,
)

_DAYS = (DAY_SUN, DAY_MON, DAY_TUE, DAY_WED, DAY_THU)
DEFAULT_TEST_LOCATION = "T1"


def ensure_grid_placement_complete(user, timetable, *, location: str = DEFAULT_TEST_LOCATION) -> None:
    """
    Place any missing section blocks so submit gating can pass in tests.

    Uses catalog contact-hour duration; puts each missing section on a successive
    day starting at 08:00 (staggers later on the same day if needed).
    """
    if is_grid_placement_complete(timetable):
        # Still fill blank locations on existing course-section blocks so submit
        # location gating can pass for legacy fixtures.
        for block in timetable.grid_blocks.filter(block_type="COURSE_SECTION"):
            if not (block.location or "").strip():
                block.location = location
                if " // " in (block.label or "") and location not in (block.label or ""):
                    block.label = f"{block.label} // {location}"[:160]
                block.save(update_fields=["location", "label", "updated_at"])
        return
    day_i = 0
    starts_by_day: dict[str, int] = {d: GRID_START_MINUTES for d in _DAYS}
    for line in timetable.course_lines.all():
        placed = {int(b.section_number) for b in line.grid_blocks.all()}
        duration = expected_section_duration_minutes(line)
        for sec in line.sections_normalized or []:
            sec = int(sec)
            if sec in placed:
                continue
            day = _DAYS[day_i % len(_DAYS)]
            start = starts_by_day[day]
            end = start + duration
            add_timetable_grid_block(
                user,
                timetable,
                line,
                day=day,
                start_minutes=start,
                end_minutes=end,
                section_number=sec,
                location=location,
            )
            starts_by_day[day] = end
            day_i += 1
