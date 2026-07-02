"""Extract and normalize M/E/C exam index tokens from schedule text."""

from __future__ import annotations

import re

from apps.exams_invigilation.parser.duty_code_classifier import normalize_duty_code

# Regular exam index families for detailed schedule + chart reconciliation.
REGULAR_INDEX_TOKEN_RE = re.compile(r"\b([MEC])(\d{1,3})\b", re.IGNORECASE)

# Course codes in UTAS Engineering schedules.
COURSE_CODE_RE = re.compile(r"\b([A-Z]{3,8}\d{4})\b")

# Room tokens such as SP01, N337, ME211, AR105.
ROOM_RE = re.compile(r"\b([A-Z]{1,3}\d{2,4}|[A-Z]{2}\d{3})\b")

SOURCE_TABLE_ROW = "TABLE_ROW"
SOURCE_TEXT_INDEX_SCAN = "TEXT_INDEX_SCAN"
SOURCE_WORD_POSITION_SCAN = "WORD_POSITION_SCAN"
SOURCE_CHART_BACKFILL = "CHART_BACKFILL"
SOURCE_INDEX_CELL_RECOVERY = "INDEX_CELL_RECOVERY"
SOURCE_MANUAL_REVIEW_REQUIRED = "MANUAL_REVIEW_REQUIRED"


def extract_index_token(text: str) -> str:
    """Return normalized M/E/C index from raw cell or text, or empty string."""
    cleaned = " ".join((text or "").replace("\u00a0", " ").split()).strip()
    if not cleaned:
        return ""
    match = REGULAR_INDEX_TOKEN_RE.search(cleaned)
    if not match:
        return ""
    return normalize_duty_code(f"{match.group(1).upper()}{match.group(2)}")


def find_index_tokens(text: str) -> list[str]:
    """Find all unique regular exam indexes in text."""
    seen: set[str] = set()
    tokens: list[str] = []
    for match in REGULAR_INDEX_TOKEN_RE.finditer(text or ""):
        token = normalize_duty_code(f"{match.group(1).upper()}{match.group(2)}")
        if token and token not in seen:
            seen.add(token)
            tokens.append(token)
    return tokens


def detect_unit_section(page_text: str) -> str:
    lowered = (page_text or "").casefold()
    if "cae final examination" in lowered or "civil" in lowered and "time table" in lowered:
        return "CAE"
    if "eece final examination" in lowered or "electrical" in lowered and "time table" in lowered:
        return "EECE"
    if "mce final examination" in lowered:
        return "MCE"
    return ""


def _parse_context_window(text: str, index: str, *, window: int = 220) -> dict:
    """Parse course/room/invigilator hints from text near an index token."""
    upper = text.upper()
    pos = upper.find(index.upper())
    if pos < 0:
        return {}
    start = max(0, pos - window)
    end = min(len(text), pos + window)
    snippet = text[start:end]

    course_code = ""
    course_match = COURSE_CODE_RE.search(snippet)
    if course_match:
        course_code = course_match.group(1)

    room_number = ""
    # Prefer room immediately before index in table-like text.
    before = snippet[: snippet.upper().find(index.upper())]
    room_matches = ROOM_RE.findall(before)
    if room_matches:
        room_number = room_matches[-1]

    return {
        "course_code": course_code,
        "room_number": room_number,
        "context_snippet": " ".join(snippet.split())[:300],
    }
