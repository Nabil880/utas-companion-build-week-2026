"""
Parse UTAS-style student timetable PDFs (Phase 2–3).

Primary layout (observed in advising26/Report (10).pdf): pdfplumber ``extract_tables()``
with a footer "Course No / Course Name / …" catalog table. Theory and practical rows
share one logical registration (e.g. EGCO2120 + EGCO2120P) — see ``collapse_registration_courses``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Iterable

# Match services.is_valid_utas_student_id without importing services (avoid cycles).
_UTAS_STUDENT_ID_RE = re.compile(r"^\d{2,3}[A-Z]\d{4,8}$")
_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2,8}\d{3,5})\b")


def _clean(value: str) -> str:
    return " ".join((value or "").replace("\u00a0", " ").split()).strip()


def _valid_utas_student_id(value: str) -> bool:
    s = _clean(value or "").upper()
    if not s or len(s) > 32:
        return False
    return bool(_UTAS_STUDENT_ID_RE.match(s))


def _truncate(s: str, max_len: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= max_len else s[:max_len]


def _extract_student_id_from_filename(name: str) -> str:
    stem = (name or "").replace("\\", "/").split("/")[-1]
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    token_re = re.compile(r"\b(\d{2,3}[A-Za-z]\d{4,8})\b")
    for m in token_re.finditer(stem):
        cand = _clean(m.group(1)).upper()
        if _valid_utas_student_id(cand):
            return cand
    return ""


def extract_student_id_from_timetable_text(text: str) -> str:
    """Prefer labeled fields; fall back to first plausible UTAS ID in the header region."""
    t = text or ""
    patterns = (
        r"Student\s*(?:No|Number|ID)\s+([A-Za-z0-9\-\/]+)",
        r"Student\s*(?:No|Number|ID)\s*[:\-]?\s*([A-Za-z0-9\-\/]+)",
        r"Registration\s*(?:No|Number|#)?\s*[:\-]?\s*([A-Za-z0-9\-\/]+)",
        r"(?:ID|Id)\s*[:\-]?\s*([A-Za-z0-9\-\/]+)",
    )
    for pattern in patterns:
        m = re.search(pattern, t, flags=re.IGNORECASE | re.MULTILINE)
        if m:
            cand = _clean(m.group(1)).upper()
            if _valid_utas_student_id(cand):
                return cand
    head = t[:12000]
    for m in re.finditer(r"\b(\d{2,3}[A-Z]\d{4,8})\b", head):
        cand = m.group(1).upper()
        if _valid_utas_student_id(cand):
            return cand
    return ""


def extract_term_label_from_timetable_text(text: str) -> str:
    """Best-effort semester / term from timetable headers (incl. UTAS Academic Year line)."""
    t = text or ""
    for pattern in (
        r"Academic Year\s*:\s*([^\n]+)",
        r"(?:Semester|Term|Academic\s+Period|Dept\s*Sem)\s*[:\-]\s*([^\n]+)",
        r"\b(20\d{2}\s+(?:Fall|Spring|Summer)|(?:Fall|Spring|Summer)\s+20\d{2})\b",
    ):
        m = re.search(pattern, t, flags=re.IGNORECASE)
        if m:
            raw = _clean(m.group(1))
            if raw:
                return raw[:96]
    return ""


def _text_has_timetable_keywords(text: str) -> bool:
    head = (text or "")[:6000].lower()
    keywords = (
        "class timetable",
        "course timetable",
        "weekly schedule",
        "student schedule",
        "my timetable",
        "timetable for",
        "registered courses",
        "current registration",
        "courses registered",
        "registration schedule",
        "student time table",
    )
    return any(k in head for k in keywords)


def _filename_suggests_timetable(filename: str) -> bool:
    n = (filename or "").lower()
    if "transcript" in n:
        return False
    return any(k in n for k in ("timetable", "time_table", "time-table", "classschedule", "class_schedule", "weekly_schedule"))


def canonical_registration_course_code(code: str) -> str:
    """
    Map timetable/catalog variants onto one advising registration key.

    UTAS timetables use a trailing P for practical rows (e.g. EGCO2120P) paired with EGCO2120 theory;
    both represent one in-progress registration for projection purposes.
    """
    c = _clean(code).upper().replace(" ", "")
    m = re.match(r"^([A-Z]{2,8}\d{3,5})P$", c)
    if m:
        return m.group(1)
    return c


def frozenset_canonical_course_codes(course_codes: Iterable[str]) -> frozenset[str]:
    """Normalize raw timetable/DB codes (incl. practical suffixes) to one set per catalog course."""
    out: set[str] = set()
    for c in course_codes:
        raw = (c or "").strip()
        if not raw:
            continue
        base = canonical_registration_course_code(raw)
        if base and not _valid_utas_student_id(base):
            out.add(base)
    return frozenset(out)


def split_course_no_and_section(cell: str) -> tuple[str, str]:
    """Parse cells like ``EGCO2120 / 1`` or ``UNEP2109 / 9`` → (catalog_fragment, section)."""
    raw = _clean((cell or "").replace("\n", " "))
    if not raw:
        return "", ""
    m = re.match(r"^([A-Z]{2,8}\d{3,5}P?)\s*/\s*(\S+)", raw, re.IGNORECASE)
    if m:
        return m.group(1).upper(), _truncate(m.group(2).upper().replace(" ", ""), 24)
    m2 = re.match(r"^([A-Z]{2,8}\d{3,5}P?)$", raw, re.IGNORECASE)
    if m2:
        return m2.group(1).upper(), ""
    return "", ""


@dataclass
class TimetableParsedCourse:
    code: str
    title: str
    section: str = ""
    session_slots: int = 1


@dataclass
class TimetableParseResult:
    student_id: str
    term_label: str
    courses: list[TimetableParsedCourse] = field(default_factory=list)
    parse_warnings: list[str] = field(default_factory=list)


def looks_like_timetable_pdf(*, text: str, filename: str = "", roster_checker=None) -> bool:
    """
    Return True if this PDF text is likely a student timetable (not transcript / roster).

    roster_checker: optional callable(text) -> bool (e.g. advising.services._looks_like_advisee_roster).
    """
    if roster_checker is not None and roster_checker(text):
        return False
    head = (text or "")[:4500].lower()
    if "student transcript" in head:
        return False
    if "official transcript" in head and "transcript" in head:
        return False

    if not (_text_has_timetable_keywords(text or "") or _filename_suggests_timetable(filename)):
        return False

    course_codes = set()
    for m in _COURSE_CODE_RE.finditer(text or ""):
        c = m.group(1).upper()
        if _valid_utas_student_id(c):
            continue
        if len(c) >= 7:
            course_codes.add(c)
    if len(course_codes) >= 1:
        return True
    if _filename_suggests_timetable(filename) and extract_student_id_from_timetable_text(text):
        return True
    return False


def _header_row_course_table(table: list[list[Any | None]]) -> int | None:
    for i, row in enumerate(table or []):
        if not row:
            continue
        parts = [_clean(str(c or "")).lower() for c in row[:6]]
        joined = " ".join(parts)
        if "course" in joined and "no" in joined and "name" in joined:
            return i
    return None


def _extract_courses_from_utas_course_catalog_table(table: list[list[Any | None]]) -> list[TimetableParsedCourse]:
    """Rows under ``Course No | Course Name | …`` (UTAS student timetable PDF)."""
    hi = _header_row_course_table(table)
    if hi is None:
        return []
    header = [_clean(str(c or "")) for c in table[hi]]
    idx_no = next((j for j, h in enumerate(header) if "course" in h.lower() and "no" in h.lower()), 0)
    idx_name = next((j for j, h in enumerate(header) if "course" in h.lower() and "name" in h.lower()), 1)

    out: list[TimetableParsedCourse] = []
    for row in table[hi + 1 :]:
        if not row or idx_no >= len(row):
            continue
        cell = row[idx_no]
        code_part, sec = split_course_no_and_section(str(cell or ""))
        if not code_part:
            continue
        title_cell = row[idx_name] if idx_name < len(row) else ""
        title = _clean(str(title_cell or "").replace("\n", " "))
        out.append(TimetableParsedCourse(code=code_part, title=title or code_part, section=sec))
    return out


def _courses_from_pdf_tables(pdf) -> list[TimetableParsedCourse]:
    merged: list[TimetableParsedCourse] = []
    for page in pdf.pages:
        for table in page.extract_tables() or []:
            rows = _extract_courses_from_utas_course_catalog_table(table)
            merged.extend(rows)
    return merged


def merge_current_registration_row_dicts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Collapse DB or snapshot rows that describe the same catalog registration: theory + lab/practical
    (``EGCO2120`` + ``EGCO2120P``), duplicate timetable lines, or legacy duplicate imports.

    Identity key matches :func:`canonical_registration_course_code`. Returned ``course_code`` values
    are canonical (no trailing ``P`` practical suffix).
    """
    buckets: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for row in rows:
        raw_code = (row.get("course_code") or "").strip()
        base = canonical_registration_course_code(raw_code)
        if not base or _valid_utas_student_id(base):
            continue
        if base not in buckets:
            order.append(base)
            buckets[base] = {
                "course_code": base,
                "course_title": "",
                "sections": set(),
                "slot_fps": set(),
                "session_slots": 0,
                "term_label": "",
            }
        b = buckets[base]
        fp = (raw_code.upper(), (row.get("section") or "").strip(), str(row.get("course_title") or "")[:80])
        if fp not in b["slot_fps"]:
            b["slot_fps"].add(fp)
            b["session_slots"] += 1
        sec = (row.get("section") or "").strip()
        if sec:
            b["sections"].add(sec)
        t = (row.get("course_title") or "").strip()
        cur = b["course_title"]
        if not cur:
            b["course_title"] = t
        elif t:
            cur_pl = "practical" in cur.lower()
            t_pl = "practical" in t.lower()
            if cur_pl and not t_pl:
                b["course_title"] = t
            elif t_pl and not cur_pl:
                pass
            elif len(t) > len(cur):
                b["course_title"] = t
        tl = (row.get("term_label") or "").strip()
        if tl and not b["term_label"]:
            b["term_label"] = tl
    out: list[dict[str, Any]] = []
    for base in order:
        b = buckets[base]
        sec_join = ", ".join(sorted(b["sections"]))[:32]
        out.append(
            {
                "course_code": base,
                "course_title": _truncate(b["course_title"], 255) or base,
                "section": sec_join,
                "session_slots": max(1, int(b["session_slots"])),
                "term_label": b["term_label"],
            }
        )
    return out


def collapse_registration_courses(courses: list[TimetableParsedCourse]) -> list[TimetableParsedCourse]:
    """
    Merge multiple timetable rows (lecture + lab/practical, duplicate slots) into one registration per course.

    Identity key: ``canonical_registration_course_code`` (e.g. EGCO2120P → EGCO2120).
    """
    buckets: dict[str, dict[str, Any]] = {}
    for r in courses:
        base = canonical_registration_course_code(r.code)
        if not base or _valid_utas_student_id(base):
            continue
        b = buckets.setdefault(
            base,
            {
                "title": "",
                "sections": set(),
                "slot_fps": set(),
                "session_slots": 0,
            },
        )
        fp = (r.code.upper(), (r.section or "").strip(), (r.title or "")[:80])
        if fp not in b["slot_fps"]:
            b["slot_fps"].add(fp)
            b["session_slots"] += 1
        if r.section:
            b["sections"].add(r.section.strip())
        t = (r.title or "").strip()
        cur = b["title"]
        if not cur:
            b["title"] = t
        elif t:
            cur_pl = "practical" in cur.lower()
            t_pl = "practical" in t.lower()
            if cur_pl and not t_pl:
                b["title"] = t
            elif t_pl and not cur_pl:
                pass  # keep the non-practical course title when merging lecture + lab rows
            elif len(t) > len(cur):
                b["title"] = t
    out: list[TimetableParsedCourse] = []
    for base in sorted(buckets):
        b = buckets[base]
        sec_join = ", ".join(sorted(b["sections"]))[:32]
        out.append(
            TimetableParsedCourse(
                code=base,
                title=_truncate(b["title"], 255) or base,
                section=sec_join,
                session_slots=max(1, int(b["session_slots"])),
            )
        )
    return out


def _extract_courses_from_lines(text: str) -> list[TimetableParsedCourse]:
    """Fallback: one course per line ``CODE remainder`` (ReportLab-style exports)."""
    raw_rows: list[TimetableParsedCourse] = []
    for raw_line in text.splitlines():
        line = _clean(raw_line)
        if len(line) < 8:
            continue
        m = re.match(r"^([A-Z]{2,8}\d{3,5}P?)\s+(.+)$", line, flags=re.IGNORECASE)
        if not m:
            continue
        code = m.group(1).upper()
        if _valid_utas_student_id(code):
            continue
        rest = m.group(2).strip()
        section = ""
        sec_m = re.search(r"(?i)\bsection\s*[:\-]?\s*(\S+)", rest)
        if sec_m:
            section = _truncate(sec_m.group(1), 32)
            rest = _truncate(rest[: sec_m.start()].strip(), 255)
        title = _truncate(rest, 255) if rest else code
        raw_rows.append(TimetableParsedCourse(code=code, title=title, section=section))
    return collapse_registration_courses(raw_rows)


def parse_timetable_pdf_bytes(pdf_bytes: bytes, filename: str = "") -> TimetableParseResult:
    """
    Parse timetable from raw PDF bytes (tables + text). Prefer catalog table when present.
    """
    try:
        import pdfplumber
    except ImportError as exc:
        raise RuntimeError("pdfplumber is required for timetable PDF parsing.") from exc

    warnings: list[str] = []
    text_parts: list[str] = []
    table_courses: list[TimetableParsedCourse] = []

    with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            text_parts.append(page.extract_text() or "")
            for table in page.extract_tables() or []:
                table_courses.extend(_extract_courses_from_utas_course_catalog_table(table))

    full_text = "\n".join(part.strip() for part in text_parts if part and part.strip()).strip()

    if _filename_suggests_timetable(filename) and not _text_has_timetable_keywords(full_text):
        warnings.append(
            "Timetable-like filename, but no timetable keywords were found in the PDF text. "
            "Confirm this is a student timetable export; parsing may be incomplete."
        )

    sid = extract_student_id_from_timetable_text(full_text) or _extract_student_id_from_filename(filename)
    if sid and not _valid_utas_student_id(sid):
        sid = ""
    term = extract_term_label_from_timetable_text(full_text)

    if table_courses:
        courses = collapse_registration_courses(table_courses)
    else:
        courses = _extract_courses_from_lines(full_text)

    if not courses:
        warnings.append("No course rows detected in timetable PDF (table or line layout).")

    return TimetableParseResult(student_id=sid, term_label=term, courses=courses, parse_warnings=warnings)


def parse_timetable_pdf_text(text: str, filename: str = "") -> TimetableParseResult:
    """Extract student id, term, and course rows from timetable plain text (no PDF tables)."""
    warnings: list[str] = []
    sid = extract_student_id_from_timetable_text(text) or _extract_student_id_from_filename(filename)
    if sid and not _valid_utas_student_id(sid):
        sid = ""
    term = extract_term_label_from_timetable_text(text)
    courses = _extract_courses_from_lines(text or "")
    if not courses:
        warnings.append("No course code rows detected in timetable text.")
    return TimetableParseResult(student_id=sid, term_label=term, courses=courses, parse_warnings=warnings)
