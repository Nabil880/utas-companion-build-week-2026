"""Normalize extracted PDF table rows with carry-forward and multiline handling."""

from __future__ import annotations

import re
from typing import Any

from .annexure_guard import (
    row_looks_like_annexure,
    row_looks_like_page_title,
    row_looks_like_schedule_header,
    row_looks_like_standby_or_rhs_data,
    row_looks_like_unsupported_section,
    split_invigilator_names,
)
from . import NormalizedScheduleRow
from .exam_index_tokens import extract_index_token

_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "exam_day": ("exam day", "day"),
    "exam_date": ("exam date", "date"),
    "time": ("time", "exam time", "session time"),
    "course_code": ("course code", "code", "course no"),
    "course_title": ("course title", "course name", "title"),
    "section": ("section", "sec", "sec. no", "sec. no."),
    "student_count": (
        "students",
        "student count",
        "students no",
        "students no.",
        "student no",
        "student no.",
        "no. of students",
        "students count",
    ),
    "teacher_name": ("teacher", "teacher name", "lecturer", "course lecturer"),
    "room_number": ("room", "room number", "room no", "room no."),
    "exam_index": ("exam index", "index", "index no", "index no."),
    "invigilator_1": ("invigilator 1", "invigilator1", "invigilator i", "inviglator-1", "inviglator 1"),
    "invigilator_2": ("invigilator 2", "invigilator2", "invigilator ii", "inviglator-2", "inviglator 2"),
}

_COURSE_CODE_RE = re.compile(r"\b([A-Z]{3,8}\d{4})\b")


def _clean(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\u00a0", " ")
    return " ".join(text.split()).strip()


def _normalize_header(cell: str) -> str:
    return _clean(cell).casefold()


def map_table_headers(header_row: list[str]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for idx, cell in enumerate(header_row):
        header = _normalize_header(cell)
        if not header:
            continue
        for field_name, aliases in _COLUMN_ALIASES.items():
            if any(alias in header for alias in aliases):
                mapping[idx] = field_name
                break
    return mapping


def row_to_field_dict(cells: list[str], header_map: dict[int, str]) -> dict[str, str]:
    data: dict[str, str] = {key: "" for key in _COLUMN_ALIASES}
    for idx, field_name in header_map.items():
        if idx < len(cells):
            raw_cell = cells[idx] if cells[idx] is not None else ""
            data[field_name] = _clean(raw_cell) if field_name != "course_title" else _clean(
                str(raw_cell).replace("\n", " ")
            )
            if field_name in {"invigilator_1", "invigilator_2", "teacher_name"} and "\n" in str(raw_cell):
                data[field_name] = _clean(str(raw_cell).replace("\n", " "))
            if field_name == "exam_index" and raw_cell:
                token = extract_index_token(str(raw_cell))
                data[field_name] = token or _clean(str(raw_cell))
    if not data["invigilator_1"] and not data["invigilator_2"]:
        for idx, cell in enumerate(cells):
            if idx not in header_map:
                continue
            field = header_map[idx]
            if field in {"invigilator_1", "invigilator_2"} and cell:
                names = split_invigilator_names(str(cell))
                if field == "invigilator_1" and names:
                    data["invigilator_1"] = names[0]
                    if len(names) > 1:
                        data["invigilator_2"] = names[1]
                elif field == "invigilator_2" and names:
                    data["invigilator_2"] = names[-1]
    else:
        if data["invigilator_1"]:
            names = split_invigilator_names(data["invigilator_1"])
            data["invigilator_1"] = names[0] if names else data["invigilator_1"]
            if len(names) > 1 and not data["invigilator_2"]:
                data["invigilator_2"] = names[1]
        if data["invigilator_2"]:
            names = split_invigilator_names(data["invigilator_2"])
            data["invigilator_2"] = names[-1] if names else data["invigilator_2"]
    return data


_CARRY_FORWARD_KEYS = (
    "exam_day",
    "exam_date",
    "time",
    "course_code",
    "course_title",
    "teacher_name",
)


def carry_forward_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    last: dict[str, str] = {key: "" for key in _CARRY_FORWARD_KEYS}
    out: list[dict[str, str]] = []
    for row in rows:
        merged = dict(row)
        for key in _CARRY_FORWARD_KEYS:
            if not merged.get(key) and last.get(key):
                merged[key] = last[key]
            if merged.get(key):
                last[key] = merged[key]
        out.append(merged)
    return out


def _row_has_course_code(cells: list[str]) -> bool:
    joined = " ".join(_clean(c) for c in cells)
    return bool(_COURSE_CODE_RE.search(joined))


def normalize_schedule_rows(
    raw_rows: list[list[str]],
    *,
    start_index: int = 0,
    skipped_sections: list[str] | None = None,
) -> list[NormalizedScheduleRow]:
    if not raw_rows:
        return []

    header_map: dict[int, str] = {}
    data_rows: list[dict[str, str]] = []
    in_unsupported_section = False
    row_index = start_index

    for cells in raw_rows:
        cleaned = [str(c) if c is not None else "" for c in (cells or [])]
        if not any(_clean(c) for c in cleaned):
            continue
        if row_looks_like_annexure(cleaned):
            break
        if row_looks_like_page_title(cleaned):
            in_unsupported_section = False
            continue
        if row_looks_like_unsupported_section(cleaned):
            in_unsupported_section = True
            continue
        if row_looks_like_schedule_header(cleaned):
            header_map = map_table_headers(cleaned)
            in_unsupported_section = False
            continue
        if in_unsupported_section or row_looks_like_standby_or_rhs_data(cleaned, in_unsupported_section=in_unsupported_section):
            in_unsupported_section = True
            continue
        if not header_map:
            continue

        field_data = row_to_field_dict(cleaned, header_map)
        if not any(field_data.values()):
            continue
        if row_looks_like_annexure(list(field_data.values())):
            break
        has_course = bool(field_data.get("course_code")) or _row_has_course_code(cleaned)
        has_section_only = bool(field_data.get("section") or field_data.get("student_count")) and not has_course
        if not has_course and not has_section_only:
            continue
        if not field_data.get("course_code"):
            match = _COURSE_CODE_RE.search(" ".join(_clean(c) for c in cleaned))
            if match:
                field_data["course_code"] = match.group(1)
            elif not has_section_only:
                continue

        field_data["_original_has_course"] = has_course
        data_rows.append(field_data)
        row_index += 1

    carried = carry_forward_rows(data_rows)
    normalized: list[NormalizedScheduleRow] = []
    for offset, field_data in enumerate(carried):
        original_has_course = field_data.pop("_original_has_course", True)
        has_course_after_carry = bool(field_data.get("course_code"))
        has_exam_index = bool(field_data.get("exam_index"))
        has_invigilator = bool(field_data.get("invigilator_1") or field_data.get("invigilator_2"))
        has_room = bool(field_data.get("room_number"))
        has_section_data = bool(field_data.get("section") or field_data.get("student_count"))
        is_section_continuation = (not original_has_course) and has_course_after_carry
        is_course_component = (
            is_section_continuation
            and not has_exam_index
            and not has_invigilator
            and not has_room
            and has_section_data
        )
        normalized.append(
            NormalizedScheduleRow(
                row_index=start_index + offset,
                exam_day=field_data.get("exam_day", ""),
                exam_date=field_data.get("exam_date", ""),
                time=field_data.get("time", ""),
                course_code=field_data.get("course_code", ""),
                course_title=field_data.get("course_title", ""),
                section=field_data.get("section", ""),
                student_count=field_data.get("student_count", ""),
                teacher_name=field_data.get("teacher_name", ""),
                room_number=field_data.get("room_number", ""),
                exam_index=field_data.get("exam_index", ""),
                invigilator_1=field_data.get("invigilator_1", ""),
                invigilator_2=field_data.get("invigilator_2", ""),
                is_section_continuation=is_section_continuation,
                is_course_component=is_course_component,
                raw=field_data,
            )
        )
    return normalized


_DATE_PATTERNS = (
    re.compile(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})"),
    re.compile(r"(\d{4})-(\d{2})-(\d{2})"),
    re.compile(r"(\d{1,2})-([A-Za-z]{3})-(\d{2,4})"),
)


_MONTH_MAP = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


def parse_date_string(value: str):
    from datetime import date

    text = _clean(value)
    if not text:
        return None

    month_name_match = re.search(r"(\d{1,2})-([A-Za-z]{3})-(\d{2,4})", text)
    if month_name_match:
        day = int(month_name_match.group(1))
        month = _MONTH_MAP.get(month_name_match.group(2).casefold()[:3])
        year = int(month_name_match.group(3))
        if year < 100:
            year += 2000
        if month:
            try:
                return date(year, month, day)
            except ValueError:
                return None

    for pattern in _DATE_PATTERNS[:2]:
        match = pattern.search(text)
        if not match:
            continue
        groups = match.groups()
        if len(groups[0]) == 4:
            year, month, day = int(groups[0]), int(groups[1]), int(groups[2])
        else:
            day, month, year = int(groups[0]), int(groups[1]), int(groups[2])
            if year < 100:
                year += 2000
        try:
            return date(year, month, day)
        except ValueError:
            return None
    return None


def parse_time_string(value: str):
    from datetime import time as dt_time

    text = _clean(value)
    if not text:
        return None
    range_match = re.search(r"(\d{1,2})[.:](\d{2})\s*-\s*(\d{1,2})[.:](\d{2})", text)
    if range_match:
        hour, minute = int(range_match.group(1)), int(range_match.group(2))
    else:
        # Malformed PDF cells such as "12-02" meaning 12:00-14:00.
        compact_range = re.search(r"(\d{1,2})-(\d{1,2})$", text)
        if compact_range:
            hour = int(compact_range.group(1))
            minute = 0
        else:
            match = re.search(r"(\d{1,2})[.:](\d{2})", text)
            if not match:
                return None
            hour, minute = int(match.group(1)), int(match.group(2))
    try:
        return dt_time(hour, minute)
    except ValueError:
        return None


def session_sort_key(exam_date, start_time) -> str:
    date_part = exam_date.isoformat() if exam_date else "9999-12-31"
    time_part = start_time.strftime("%H:%M") if start_time else "99:99"
    return f"{date_part}T{time_part}"
