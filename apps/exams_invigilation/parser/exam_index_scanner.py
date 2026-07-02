"""Scan PDF pages for exam index anchors when table extraction fragments."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pdfplumber

from apps.exams_invigilation.parser.duty_code_classifier import normalize_duty_code
from apps.exams_invigilation.parser.exam_index_tokens import (
    COURSE_CODE_RE,
    SOURCE_TEXT_INDEX_SCAN,
    SOURCE_WORD_POSITION_SCAN,
    detect_unit_section,
    extract_index_token,
    find_index_tokens,
)
from apps.exams_invigilation.parser.table_normalizer import parse_date_string, parse_time_string


@dataclass
class IndexCandidate:
    exam_index: str
    source_page: int = 0
    unit_section: str = ""
    exam_day: str = ""
    exam_date: str = ""
    exam_date_iso: str = ""
    time: str = ""
    start_time_iso: str = ""
    course_code: str = ""
    course_title: str = ""
    room_number: str = ""
    invigilator_1: str = ""
    invigilator_2: str = ""
    confidence: float = 0.0
    source_method: str = SOURCE_TEXT_INDEX_SCAN
    context_snippet: str = ""
    raw: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "exam_index": self.exam_index,
            "source_page": self.source_page,
            "unit_section": self.unit_section,
            "exam_day": self.exam_day,
            "exam_date": self.exam_date,
            "exam_date_iso": self.exam_date_iso,
            "time": self.time,
            "start_time_iso": self.start_time_iso,
            "course_code": self.course_code,
            "course_title": self.course_title,
            "room_number": self.room_number,
            "invigilator_1": self.invigilator_1,
            "invigilator_2": self.invigilator_2,
            "confidence": self.confidence,
            "source_method": self.source_method,
            "context_snippet": self.context_snippet,
            "raw": self.raw,
        }


@dataclass
class ExamIndexMap:
    by_index: dict[str, IndexCandidate] = field(default_factory=dict)
    all_candidates: list[IndexCandidate] = field(default_factory=list)
    recovered_by_method: dict[str, int] = field(default_factory=dict)

    def add(self, candidate: IndexCandidate) -> None:
        self.all_candidates.append(candidate)
        self.recovered_by_method[candidate.source_method] = (
            self.recovered_by_method.get(candidate.source_method, 0) + 1
        )
        existing = self.by_index.get(candidate.exam_index)
        if not existing or candidate.confidence > existing.confidence:
            self.by_index[candidate.exam_index] = candidate

    def get(self, index: str) -> IndexCandidate | None:
        return self.by_index.get(normalize_duty_code(index))

    def summary(self) -> dict:
        return {
            "total_indexes": len(self.by_index),
            "recovered_by_method": dict(self.recovered_by_method),
        }


_DATE_IN_LINE_RE = re.compile(r"\b(\d{1,2}-[A-Za-z]{3}-\d{2,4}|\d{1,2}/\d{1,2}/\d{2,4})\b")
_TIME_RANGE_RE = re.compile(r"\d{1,2}[.:]\d{2}\s*-\s*\d{1,2}[.:]\d{2}")


def _parse_line_context(line: str, index: str, *, page: int, unit: str) -> IndexCandidate | None:
    token = extract_index_token(index) or normalize_duty_code(index)
    if not token:
        return None

    course_code = ""
    course_match = COURSE_CODE_RE.search(line)
    if course_match:
        course_code = course_match.group(1)

    parts = line.split()
    try:
        idx_pos = next(i for i, p in enumerate(parts) if extract_index_token(p) == token or p.upper() == token)
    except StopIteration:
        idx_pos = line.upper().find(token.upper())

    room_number = ""
    if isinstance(idx_pos, int) and idx_pos > 0:
        for part in reversed(parts[:idx_pos]):
            if re.fullmatch(r"[A-Z]{1,3}\d{2,4}|[A-Z]{2}\d{3}", part, re.I):
                room_number = part.upper()
                break

    invigilator_1 = ""
    invigilator_2 = ""
    if isinstance(idx_pos, int) and idx_pos + 1 < len(parts):
        tail = " ".join(parts[idx_pos + 1 :])
        # Strip leading "Mr." fragments glued to index cell.
        tail = re.sub(r"^(Mr\.|Dr\.|Ms\.|Mrs\.)\s*", "", tail, flags=re.I).strip()
        name_parts = re.split(r"\s+(?=(?:Mr\.|Dr\.|Ms\.|Mrs\.))", tail)
        cleaned_names = [n.strip() for n in name_parts if len(n.strip()) > 3]
        if cleaned_names:
            invigilator_1 = cleaned_names[0]
        if len(cleaned_names) > 1:
            invigilator_2 = cleaned_names[1]

    exam_date = ""
    date_match = _DATE_IN_LINE_RE.search(line)
    if date_match:
        exam_date = date_match.group(1)
    parsed_date = parse_date_string(exam_date)
    time = ""
    time_match = _TIME_RANGE_RE.search(line)
    if time_match:
        time = time_match.group(0)
    parsed_time = parse_time_string(time)

    confidence = 0.55
    if course_code:
        confidence += 0.15
    if room_number:
        confidence += 0.1
    if invigilator_1:
        confidence += 0.1
    if exam_date:
        confidence += 0.05

    return IndexCandidate(
        exam_index=token,
        source_page=page,
        unit_section=unit,
        exam_date=exam_date,
        exam_date_iso=parsed_date.isoformat() if parsed_date else "",
        time=time,
        start_time_iso=parsed_time.isoformat() if parsed_time else "",
        course_code=course_code,
        room_number=room_number,
        invigilator_1=invigilator_1,
        invigilator_2=invigilator_2,
        confidence=min(confidence, 0.95),
        source_method=SOURCE_TEXT_INDEX_SCAN,
        context_snippet=line[:300],
        raw={"line": line},
    )


def scan_page_text_for_indexes(page_text: str, *, page_number: int) -> list[IndexCandidate]:
    unit = detect_unit_section(page_text)
    candidates: list[IndexCandidate] = []
    seen: set[str] = set()
    for line in (page_text or "").splitlines():
        line = line.strip()
        if not line or "Exam Day" in line:
            continue
        for token in find_index_tokens(line):
            if token in seen:
                continue
            candidate = _parse_line_context(line, token, page=page_number, unit=unit)
            if candidate:
                seen.add(token)
                candidates.append(candidate)
    return candidates


def scan_words_for_indexes(page, *, page_number: int) -> list[IndexCandidate]:
    """Word-position scan for index tokens on fragmented pages."""
    words = page.extract_words() or []
    if not words:
        return []
    unit = detect_unit_section(page.extract_text() or "")
    candidates: list[IndexCandidate] = []
    seen: set[str] = set()
    for word in words:
        text = word.get("text", "")
        token = extract_index_token(text)
        if not token or token in seen:
            continue
        # Gather words on same visual line (within tolerance).
        top = word.get("top", 0)
        line_words = sorted(
            [w for w in words if abs(w.get("top", 0) - top) < 3],
            key=lambda w: w.get("x0", 0),
        )
        line_text = " ".join(w.get("text", "") for w in line_words)
        candidate = _parse_line_context(line_text, token, page=page_number, unit=unit)
        if candidate:
            candidate.source_method = SOURCE_WORD_POSITION_SCAN
            candidate.confidence = min(candidate.confidence + 0.05, 0.98)
            seen.add(token)
            candidates.append(candidate)
    return candidates


def build_exam_index_map_from_pdf(
    pdf_bytes: bytes,
    *,
    skip_chart_pages: bool = True,
) -> ExamIndexMap:
    from apps.exams_invigilation.parser.duty_code_classifier import text_looks_like_staff_duty_chart_title

    index_map = ExamIndexMap()
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            if skip_chart_pages:
                page_text_head = (page.extract_text() or "")[:500]
                if text_looks_like_staff_duty_chart_title(page_text_head):
                    continue
            page_text = page.extract_text() or ""
            for candidate in scan_page_text_for_indexes(page_text, page_number=page_number):
                index_map.add(candidate)
            for candidate in scan_words_for_indexes(page, page_number=page_number):
                if candidate.exam_index not in index_map.by_index:
                    index_map.add(candidate)
    return index_map
