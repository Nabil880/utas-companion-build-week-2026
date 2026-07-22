"""Display helpers for Staff Timetable grid (H2B-D / H2B-D-C / H2B-F)."""

from __future__ import annotations

from dataclasses import dataclass

from apps.course_workspace.models import StaffSemesterTimetable, StaffTimetableGridBlock
from apps.course_workspace.timetable_constants import (
    BLOCK_TYPE_COURSE_SECTION,
    DAY_LABELS,
    GRID_END_MINUTES,
    GRID_SLOT_MINUTES,
    GRID_START_MINUTES,
    WEEKDAY_CHOICES,
)
from apps.course_workspace.timetable_helpers import (
    format_staff_time_range,
    iter_grid_slot_starts,
    minutes_to_staff_time_label,
    minutes_to_time_label,
)
from apps.course_workspace.timetable_services import (
    build_grid_section_coverage,
    is_grid_placement_complete,
)

_DAY_SORT = {key: idx for idx, (key, _) in enumerate(WEEKDAY_CHOICES)}


@dataclass(frozen=True)
class GridSlotCell:
    day: str
    start_minutes: int
    end_minutes: int
    block: StaffTimetableGridBlock | None
    label: str
    rowspan: int = 1
    skip: bool = False  # continuation of a rowspan block — omit <td>


@dataclass(frozen=True)
class GridDisplayRow:
    start_minutes: int
    end_minutes: int
    time_label: str
    cells: tuple[GridSlotCell, ...]  # Sun–Thu


@dataclass(frozen=True)
class PlacedBlockDisplay:
    block: StaffTimetableGridBlock
    title: str
    type_label: str
    day_label: str
    time_range: str
    location: str
    meta_line: str


@dataclass(frozen=True)
class TimetableGridDisplay:
    day_headers: tuple[tuple[str, str], ...]  # (key, label)
    rows: tuple[GridDisplayRow, ...]
    coverage: tuple
    is_complete: bool
    blocks: tuple[StaffTimetableGridBlock, ...]
    placed_blocks: tuple[PlacedBlockDisplay, ...]


def _placed_block_display(block: StaffTimetableGridBlock) -> PlacedBlockDisplay:
    type_label = block.get_block_type_display()
    day_label = DAY_LABELS.get(block.day, block.get_day_display())
    time_range = format_staff_time_range(block.start_minutes, block.end_minutes)
    location = (block.location or "").strip()
    if block.block_type == BLOCK_TYPE_COURSE_SECTION:
        title = (block.label or "").strip() or "Untitled block"
    else:
        title = (block.custom_label or "").strip()
        if not title:
            raw = (block.label or "Untitled block").strip()
            title = raw.split(" // ", 1)[0].strip() or "Untitled block"
    meta_parts = [type_label, day_label, time_range]
    if location:
        meta_parts.append(location)
    return PlacedBlockDisplay(
        block=block,
        title=title,
        type_label=type_label,
        day_label=day_label,
        time_range=time_range,
        location=location,
        meta_line=" · ".join(meta_parts),
    )


def sort_grid_blocks_for_display(
    blocks: list[StaffTimetableGridBlock],
) -> list[StaffTimetableGridBlock]:
    """Sunday→Thursday, then start time, then label."""
    return sorted(
        blocks,
        key=lambda b: (
            _DAY_SORT.get(b.day, 99),
            int(b.start_minutes),
            (b.label or "").lower(),
            b.pk or 0,
        ),
    )


def build_timetable_grid_display(timetable: StaffSemesterTimetable) -> TimetableGridDisplay:
    blocks = sort_grid_blocks_for_display(
        list(
            timetable.grid_blocks.select_related(
                "course_line",
                "course_line__course_offering__course",
            )
        )
    )
    # Map (day, slot_start) -> block occupying that slot
    occupied: dict[tuple[str, int], StaffTimetableGridBlock] = {}
    for block in blocks:
        for slot in range(block.start_minutes, block.end_minutes, GRID_SLOT_MINUTES):
            occupied[(block.day, slot)] = block

    day_keys = tuple(key for key, _ in WEEKDAY_CHOICES)
    slot_starts = iter_grid_slot_starts(
        grid_start=GRID_START_MINUTES,
        grid_end=GRID_END_MINUTES,
        slot=GRID_SLOT_MINUTES,
    )
    rows: list[GridDisplayRow] = []
    for start in slot_starts:
        end = start + GRID_SLOT_MINUTES
        cells = []
        for day in day_keys:
            block = occupied.get((day, start))
            if block is None:
                cells.append(
                    GridSlotCell(
                        day=day,
                        start_minutes=start,
                        end_minutes=end,
                        block=None,
                        label="",
                        rowspan=1,
                        skip=False,
                    )
                )
                continue
            # Contiguous visual merge: label only on the block's first slot.
            if int(block.start_minutes) == start:
                span = max(
                    1,
                    (int(block.end_minutes) - int(block.start_minutes))
                    // GRID_SLOT_MINUTES,
                )
                cells.append(
                    GridSlotCell(
                        day=day,
                        start_minutes=start,
                        end_minutes=end,
                        block=block,
                        label=(block.label or "").strip(),
                        rowspan=span,
                        skip=False,
                    )
                )
            else:
                cells.append(
                    GridSlotCell(
                        day=day,
                        start_minutes=start,
                        end_minutes=end,
                        block=block,
                        label="",
                        rowspan=1,
                        skip=True,
                    )
                )
        rows.append(
            GridDisplayRow(
                start_minutes=start,
                end_minutes=end,
                time_label=f"{minutes_to_time_label(start)}–{minutes_to_time_label(end)}",
                cells=tuple(cells),
            )
        )

    coverage = tuple(build_grid_section_coverage(timetable))
    placed = tuple(_placed_block_display(b) for b in blocks)
    return TimetableGridDisplay(
        day_headers=tuple((k, DAY_LABELS.get(k, v)) for k, v in WEEKDAY_CHOICES),
        rows=tuple(rows),
        coverage=coverage,
        is_complete=is_grid_placement_complete(timetable),
        blocks=tuple(blocks),
        placed_blocks=placed,
    )


def grid_time_choices() -> list[tuple[int, str]]:
    """Choices for start/end selects (inclusive of grid end for end-time)."""
    choices = []
    for m in range(GRID_START_MINUTES, GRID_END_MINUTES + 1, GRID_SLOT_MINUTES):
        choices.append((m, minutes_to_staff_time_label(m)))
    return choices
