"""Detect annexure / form sections that must not be parsed as exam duties."""

from __future__ import annotations

import re

# Row/cell markers — annexure form tables at end of document.
ANNEXURE_ROW_MARKERS = (
    "annexure i",
    "annexure ii",
    "annexure 1",
    "annexure 2",
    "requester invigilation duty details",
    "invigilation duty swap details",
    "invigilation duty replacement details",
)

# Page-level stop only when a page is primarily an annexure form (end of PDF).
ANNEXURE_PAGE_MARKERS = (
    "annexure i",
    "annexure ii",
    "annexure 1",
    "annexure 2",
)

SCHEDULE_HEADER_MARKERS = (
    "exam day",
    "exam date",
    "course code",
    "invigilator",
    "room",
    "exam index",
)

UNSUPPORTED_SECTION_MARKERS = (
    "standby invigil",
    "standby invigilation",
    "rhs duties",
    "rhs responder",
)

PAGE_TITLE_MARKERS = (
    "mce final examination time table",
    "eece final examination time table",
    "cae final examination time table",
    "college of engineering and technology",
    "engineering department",
)


def _clean(text: str) -> str:
    return " ".join((text or "").replace("\u00a0", " ").split()).strip()


def text_looks_like_annexure_row(text: str) -> bool:
    lowered = _clean(text).casefold()
    return any(marker in lowered for marker in ANNEXURE_ROW_MARKERS)


def text_looks_like_annexure(text: str) -> bool:
    """Backward-compatible alias for row-level annexure detection."""
    return text_looks_like_annexure_row(text)


def row_looks_like_annexure(cells: list[str]) -> bool:
    joined = _clean(" ".join(cells or []))
    return text_looks_like_annexure_row(joined)


def page_should_stop_parsing(page_text: str) -> bool:
    """
    Stop page iteration only when the page is an annexure form section (I/II),
    not when preamble instructions mention swap/replacement forms.
    """
    lowered = _clean(page_text).casefold()
    if not any(marker in lowered for marker in ANNEXURE_PAGE_MARKERS):
        return False
    # Require annexure marker near the start of the page (form section, not a footnote).
    head = lowered[:800]
    return any(marker in head for marker in ANNEXURE_PAGE_MARKERS)


def row_looks_like_schedule_header(cells: list[str]) -> bool:
    joined = _clean(" ".join(cells or [])).casefold()
    hits = sum(1 for marker in SCHEDULE_HEADER_MARKERS if marker in joined)
    return hits >= 4


def row_looks_like_page_title(cells: list[str]) -> bool:
    joined = _clean(" ".join(cells or [])).casefold()
    return any(marker in joined for marker in PAGE_TITLE_MARKERS)


def row_looks_like_unsupported_section(cells: list[str]) -> bool:
    joined = _clean(" ".join(cells or [])).casefold()
    return any(marker in joined for marker in UNSUPPORTED_SECTION_MARKERS)


def row_looks_like_standby_or_rhs_data(cells: list[str], *, in_unsupported_section: bool) -> bool:
    if in_unsupported_section:
        return True
    joined = _clean(" ".join(cells or []))
    if not joined:
        return False
    lowered = joined.casefold()
    # Page/section titles contain semester tokens such as S2 — not standby duties.
    if "time table" in lowered or "final examination" in lowered:
        return False
    if re.search(r"sem[- ]?\d", lowered):
        return False
    # Standby index S10..S99 or explicit S1 when not a semester marker.
    if re.search(r"\bS([1-9]\d{1,2}|\d{2,3})\b", joined) and not re.search(r"[A-Z]{3,8}\d{4}", joined):
        return True
    if re.search(r"\bR\d{1,3}\b", joined) and not re.search(r"[A-Z]{3,8}\d{4}", joined):
        return True
    if re.search(r"\bRC\d+\b", joined) and not re.search(r"[A-Z]{3,8}\d{4}", joined):
        return True
    if joined.casefold().startswith("day ") and "standby" not in joined.casefold():
        if not re.search(r"[A-Z]{3,8}\d{4}", joined):
            return True
    return False


_STAFF_NAME_TITLE_RE = re.compile(
    r"^(dr|mr|ms|mrs|ar|prof|eng)\.?\s+",
    re.IGNORECASE,
)
_COURSE_CODE_IN_NAME_RE = re.compile(r"\b[A-Z]{3,8}\d{3,4}\b")


def looks_like_staff_name_part(text: str) -> bool:
    """True when text plausibly names one invigilator (not a course title or duty code)."""
    cleaned = _clean(text)
    if len(cleaned) < 4:
        return False
    if _COURSE_CODE_IN_NAME_RE.search(cleaned):
        return False
    if re.search(r"\bS\d{1,3}\b|\bSRD\d+\b|\bR\d+\b", cleaned, re.IGNORECASE):
        return False
    if _STAFF_NAME_TITLE_RE.match(cleaned):
        return True
    return len(cleaned.split()) >= 2


def split_invigilator_names(cell_text: str) -> list[str]:
    text = _clean(cell_text)
    if not text:
        return []
    if "\n" in cell_text:
        parts = [_clean(p) for p in cell_text.splitlines() if _clean(p)]
        if len(parts) > 1 and all(looks_like_staff_name_part(part) for part in parts[:2]):
            return parts[:2]
    if "/" in text and not re.search(r"\bS\d+\b|\bR\d+\b", text):
        parts = [_clean(p) for p in text.split("/") if _clean(p)]
        if len(parts) > 1 and all(looks_like_staff_name_part(part) for part in parts[:2]):
            return parts[:2]
    return [text]
