"""
Parse Class Absent Percentage PDFs (text-based).

Uses pdfplumber text extraction only (no OCR). Layout varies; this module uses
label heuristics plus line/table patterns. Fails clearly when no extractable text
or no student rows are found.
"""

from __future__ import annotations

import io
import re
from decimal import Decimal, InvalidOperation
from typing import Any

import pdfplumber

# Typical UTAS-style codes: letters + digits (e.g. EGCO3110)
_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2,6}\d{4,5}[A-Z]?)\b", re.IGNORECASE)
_STUDENT_ID_RE = re.compile(r"^(\d{6,12})\s+(.+)$")
_ROW_WITH_PCT_RE = re.compile(
    r"^(\d{6,12})\s+(.+?)\s+([\d.]+)\s*%?\s*$",
    re.IGNORECASE,
)
_ROW_SECTION_ID_NAME_PCT_RE = re.compile(
    r"^(\d{1,3})\s+(\d{6,12})\s+(.+?)\s+([\d.]+)\s*%?\s*$",
    re.IGNORECASE,
)

# Muscat branch "Absent Percentage Based On Classlist" PDFs (UTAS):
# - Student No like 99S92001 (2 digits + letter + 3–7 digits)
# - Names wrap across lines until Male/Female
# - Section No :1, then table rows; repeated for each section
_UTAS_CLASSLIST_MARKER = re.compile(
    r"Absent Percentage Based On Classlist|Absent Percentage\s+Based\s+On\s+Classlist",
    re.IGNORECASE,
)
_UTAS_SECTION_RE = re.compile(r"Section No\s*:\s*(\d+)", re.IGNORECASE)
_UTAS_COURSE_NAME_RE = re.compile(
    r"Course Name\s*:\s*([A-Za-z]{2,}\d{4,5}[A-Za-z]?)\s*-\s*(.+?)\s*$",
    re.IGNORECASE,
)
_UTAS_LECTURER_RE = re.compile(r"Lecturer Name\s*:\s*(.+?)\s*$", re.IGNORECASE)
# Sno + Student No + start of name (rest of name may continue on following lines)
_UTAS_STUDENT_START_RE = re.compile(
    r"^\s*(\d+)\s+(\d{2,3}[A-Za-z]\d{3,7})\s+(.+)$",
)


def _normalize_ws(s: str) -> str:
    return " ".join((s or "").split())


def _extract_pdf_text(file_bytes: bytes) -> str:
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            parts: list[str] = []
            for page in pdf.pages:
                txt = page.extract_text() or ""
                if txt.strip():
                    parts.append(txt)
    except Exception as e:
        raise ValueError(f"Invalid or unsupported PDF: {e}") from e
    return "\n".join(parts)


def _find_after_label(text: str, label_variants: list[str]) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    label_norms = [_normalize_ws(l).lower() for l in label_variants]
    for i, line in enumerate(lines):
        low = line.lower()
        for lv in label_norms:
            if not lv:
                continue
            if lv in low:
                m = re.search(r":\s*(.+)$", line, re.IGNORECASE)
                if m:
                    return m.group(1).strip()
                for j in range(1, 3):
                    if i + j < len(lines):
                        cand = lines[i + j].strip()
                        if cand and not any(
                            cand.lower().startswith(x + ":") or cand.lower().startswith(x + " ")
                            for x in ("course", "lecturer", "section", "student")
                        ):
                            return cand
    return ""


def _parse_decimal_percent(raw: str) -> Decimal | None:
    s = (raw or "").strip().rstrip("%").strip()
    if not s:
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _try_table_rows(file_bytes: bytes) -> list[dict[str, Any]]:
    """Best-effort table extraction when lines are structured as a grid."""
    rows_out: list[dict[str, Any]] = []
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                tables = page.extract_tables() or []
                for table in tables:
                    if not table:
                        continue
                    header_idx = None
                    headers_lower: list[str] = []
                    for ri, row in enumerate(table):
                        if not row:
                            continue
                        cells = [(_normalize_ws(str(c or "")).lower()) for c in row]
                        joined = " ".join(cells)
                        if "student" in joined and (
                            "absent" in joined or "%" in joined or "percentage" in joined
                        ):
                            header_idx = ri
                            headers_lower = cells
                            break
                    if header_idx is None:
                        continue
                    col_sid = col_name = col_sec = col_pct = None
                    for ci, h in enumerate(headers_lower):
                        if "student" in h and ("id" in h or "no" in h or "number" in h):
                            col_sid = ci
                        if "name" in h:
                            col_name = ci
                        if "section" in h:
                            col_sec = ci
                        if "absent" in h or "%" in h or "percentage" in h:
                            col_pct = ci
                    for row in table[header_idx + 1 :]:
                        if not row:
                            continue
                        def cell(i):
                            if i is None or i >= len(row):
                                return ""
                            return _normalize_ws(str(row[i] or ""))

                        sid = cell(col_sid) if col_sid is not None else ""
                        if not sid.isdigit():
                            continue
                        name = cell(col_name) if col_name is not None else ""
                        sec = cell(col_sec) if col_sec is not None else ""
                        pct_raw = cell(col_pct) if col_pct is not None else ""
                        pct = _parse_decimal_percent(pct_raw) if pct_raw else None
                        if not name:
                            continue
                        rows_out.append(
                            {
                                "student_number": sid,
                                "student_name": name,
                                "section_number": sec,
                                "absent_percentage": str(pct) if pct is not None else None,
                            }
                        )
    except Exception:
        return rows_out
    return rows_out


def _is_utas_absent_classlist_format(text: str) -> bool:
    if _UTAS_CLASSLIST_MARKER.search(text):
        return True
    low = text.lower()
    return "section no" in low and "student no" in low and "absent" in low and "percentage" in low


def _extract_utas_header_fields(text: str) -> tuple[str, str, str]:
    course_code, course_title, lecturer_name = "", "", ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        mc = _UTAS_COURSE_NAME_RE.match(line)
        if mc:
            course_code = mc.group(1).strip().upper()
            course_title = mc.group(2).strip()
        ml = _UTAS_LECTURER_RE.match(line)
        if ml:
            lecturer_name = ml.group(1).strip()
    return course_code, course_title, lecturer_name


def _utas_plausible_percent_token(s: str) -> bool:
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError, TypeError):
        return False
    return Decimal("0") <= d <= Decimal("100")


def _cut_at_gender_token(s: str) -> tuple[str, bool]:
    """
    In UTAS classlist PDFs, `pdfplumber.extract_text()` often collapses the row so
    Gender (Male/Female) and other columns appear on the same line as the name.
    We treat everything after the first gender token as non-name.
    """
    raw = _normalize_ws(s)
    if not raw:
        return "", False
    m = re.search(r"\b(Male|Female)\b", raw, re.IGNORECASE)
    if not m:
        return raw, False
    name = raw[: m.start()].strip()
    return name, True


def _utas_name_suffix_from_line(s: str) -> str:
    """
    After a collapsed first line (name + gender + other columns), UTAS PDFs often
    put the surname/tribe name on the next line, followed by 'Diploma' etc.
    Example: 'AL AKHZAMI Diploma Engineering ...' -> 'AL AKHZAMI'
    """
    st = _normalize_ws(s)
    if not st:
        return ""
    if _UTAS_SECTION_RE.search(st) or _UTAS_STUDENT_START_RE.match(st):
        return ""
    if st.lower().startswith("page "):
        return ""
    words = st.split()
    stop_words = {
        "Diploma",
        "Bachelor",
        "Masters",
        "Master",
        "PhD",
        "Advanced",
        "Engineering",
        "Computer",
        "Business",
    }
    out: list[str] = []
    for w in words:
        if any(ch.isdigit() for ch in w):
            break
        if w in stop_words:
            break
        if w.lower() in ("male", "female"):
            break
        out.append(w)
        # Safety: surnames are short; don't consume whole wrapped columns.
        if len(out) >= 4:
            break
    return _normalize_ws(" ".join(out))


def _parse_utas_student_block(
    lines: list[str],
    idx: int,
    section: str,
) -> tuple[dict[str, Any] | None, int]:
    if idx >= len(lines):
        return None, idx
    m = _UTAS_STUDENT_START_RE.match(lines[idx])
    if not m:
        return None, idx
    _, sid, name0 = m.group(1), m.group(2).strip(), m.group(3).strip()
    first_name, gender_on_first_line = _cut_at_gender_token(name0)
    name_parts = [first_name] if first_name else []
    i = idx + 1
    if gender_on_first_line:
        # Row was collapsed: name + gender + other columns on same line.
        # Try to capture surname/tribe from the next line (up to 'Diploma', etc.).
        if i < len(lines):
            suf = _utas_name_suffix_from_line(lines[i])
            if suf:
                name_parts.append(suf)
                i += 1
        name = _normalize_ws(" ".join(name_parts))
        return (
            {
                "student_number": sid,
                "student_name": name,
                "section_number": section,
                "absent_percentage": None,
            },
            i,
        )
    while i < len(lines):
        raw = lines[i]
        if _UTAS_STUDENT_START_RE.match(raw):
            break
        if _UTAS_SECTION_RE.search(raw):
            break
        st = raw.strip()
        if not st:
            i += 1
            continue
        cut, hit = _cut_at_gender_token(st)
        if cut:
            name_parts.append(cut)
        if hit:
            break
        i += 1

    name = _normalize_ws(" ".join(name_parts))
    absent_str: str | None = None
    j = i
    while j < len(lines):
        raw = lines[j]
        if _UTAS_STUDENT_START_RE.match(raw):
            break
        if _UTAS_SECTION_RE.search(raw):
            break
        for pm in re.finditer(r"\b(\d+\.\d{1,2})\b", raw):
            if _utas_plausible_percent_token(pm.group(1)):
                absent_str = pm.group(1)
        j += 1

    return (
        {
            "student_number": sid,
            "student_name": name,
            "section_number": section,
            "absent_percentage": absent_str,
        },
        j,
    )


def _parse_utas_absent_classlist(full_text: str) -> dict[str, Any]:
    """Parse Muscat branch classlist + absent % PDFs (fixed layout from registrar)."""
    warnings: list[str] = []
    course_code, course_title, lecturer_name = _extract_utas_header_fields(full_text)

    lines = full_text.splitlines()
    current_section = ""
    rows: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        sm = _UTAS_SECTION_RE.search(line)
        if sm:
            current_section = sm.group(1)
            i += 1
            continue
        row, new_i = _parse_utas_student_block(lines, i, current_section)
        if row:
            if row["student_name"]:
                rows.append(row)
            i = new_i
        else:
            i += 1

    if not rows:
        raise ValueError(
            "This PDF looks like a UTAS class absent list, but no student rows were found. "
            "Try re-exporting the PDF so text stays selectable."
        )

    by_sid: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for r in rows:
        sid = (r.get("student_number") or "").strip()
        if not sid:
            continue
        sid_key = sid.upper()
        if sid_key not in by_sid:
            order.append(sid_key)
        else:
            warnings.append(f"Duplicate student number in PDF: {sid} (keeping last occurrence).")
        by_sid[sid_key] = {
            "student_number": sid,
            "student_name": r.get("student_name") or "",
            "section_number": _normalize_ws(str(r.get("section_number") or "")),
            "absent_percentage": r.get("absent_percentage"),
        }

    final_rows = [by_sid[k] for k in order if k in by_sid]

    summary = {
        "course_code": course_code,
        "course_title": course_title,
        "lecturer_name": lecturer_name,
        "default_section": "",
        "row_count": len(final_rows),
        "warnings": warnings,
        "parser_format": "UTAS_CLASSLIST",
    }
    return {"summary": summary, "rows": final_rows}


def parse_class_absent_percentage_pdf(file_bytes: bytes) -> dict[str, Any]:
    """
    Return a dict suitable for FinalResultsImport.parsed_summary_json / rows:
    - course_code, course_title, lecturer_name (strings, may be empty)
    - default_section (string)
    - rows: list of {student_number, student_name, section_number, absent_percentage}
    - warnings: list[str]
    """
    full_text = _extract_pdf_text(file_bytes)
    if not full_text.strip():
        raise ValueError("PDF appears to contain no extractable text (scanned PDFs are not supported).")

    if _is_utas_absent_classlist_format(full_text):
        return _parse_utas_absent_classlist(full_text)

    warnings: list[str] = []

    course_code = _find_after_label(
        full_text,
        ["course code", "course code:", "code"],
    ).strip()
    if not course_code:
        m = _COURSE_CODE_RE.search(full_text)
        if m:
            course_code = m.group(1).upper()
            warnings.append("Course code was inferred from document text (no explicit label found).")

    course_title = _find_after_label(
        full_text,
        ["course name", "course title", "course name:", "course title:"],
    ).strip()

    lecturer_name = _find_after_label(
        full_text,
        ["lecturer", "lecturer:", "instructor", "instructor name", "faculty"],
    ).strip()

    default_section = _find_after_label(
        full_text,
        ["section", "section no", "section number", "section:"],
    ).strip()
    # Often "Section: 1" or "1" — keep short token
    if default_section:
        msec = re.search(r"\b(\d{1,3})\b", default_section)
        if msec:
            default_section = msec.group(1)

    table_rows = _try_table_rows(file_bytes)
    line_rows: list[dict[str, Any]] = []

    for raw_line in full_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m3 = _ROW_SECTION_ID_NAME_PCT_RE.match(line)
        if m3:
            sec, sid, name, pct_s = m3.groups()
            pct = _parse_decimal_percent(pct_s)
            line_rows.append(
                {
                    "student_number": sid,
                    "student_name": _normalize_ws(name),
                    "section_number": sec.strip(),
                    "absent_percentage": str(pct) if pct is not None else None,
                }
            )
            continue
        m2 = _ROW_WITH_PCT_RE.match(line)
        if m2:
            sid, name, pct_s = m2.groups()
            pct = _parse_decimal_percent(pct_s)
            line_rows.append(
                {
                    "student_number": sid,
                    "student_name": _normalize_ws(name),
                    "section_number": default_section or "",
                    "absent_percentage": str(pct) if pct is not None else None,
                }
            )
            continue
        m1 = _STUDENT_ID_RE.match(line)
        if m1:
            sid, rest = m1.groups()
            # Avoid header lines like "Student ID Name"
            if not sid.isdigit():
                continue
            if re.match(r"(?i)^student\b", rest):
                continue
            # If rest looks like a name only (no percentage), still capture
            if re.search(r"[\d.]+\s*%?\s*$", rest):
                m_tail = re.search(r"^(.+?)\s+([\d.]+)\s*%?\s*$", rest)
                if m_tail:
                    name, pct_s = m_tail.groups()
                    pct = _parse_decimal_percent(pct_s)
                    line_rows.append(
                        {
                            "student_number": sid,
                            "student_name": _normalize_ws(name),
                            "section_number": default_section or "",
                            "absent_percentage": str(pct) if pct is not None else None,
                        }
                    )
            else:
                line_rows.append(
                    {
                        "student_number": sid,
                        "student_name": _normalize_ws(rest),
                        "section_number": default_section or "",
                        "absent_percentage": None,
                    }
                )

    if table_rows and line_rows:
        merged = table_rows if len(table_rows) >= len(line_rows) else line_rows
        if len(table_rows) != len(line_rows):
            warnings.append(
                f"Table and line parsers disagreed ({len(table_rows)} vs {len(line_rows)} rows); "
                "using the larger set."
            )
    elif table_rows:
        merged = table_rows
    elif line_rows:
        merged = line_rows
    else:
        merged = []

    if not merged:
        raise ValueError(
            "No student rows could be parsed. Check that the PDF has selectable text and a clear student list."
        )

    # Deduplicate by student_number (last wins)
    by_sid: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for r in merged:
        sid = (r.get("student_number") or "").strip()
        if not sid or not sid.isdigit():
            continue
        if sid not in by_sid:
            order.append(sid)
        else:
            warnings.append(f"Duplicate student number in PDF: {sid} (keeping last occurrence).")
        entry = {
            "student_number": sid,
            "student_name": _normalize_ws(str(r.get("student_name") or "")),
            "section_number": _normalize_ws(str(r.get("section_number") or "")),
            "absent_percentage": r.get("absent_percentage"),
        }
        if not entry["student_name"]:
            continue
        by_sid[sid] = entry

    final_rows = [by_sid[s] for s in order if s in by_sid]
    if not final_rows:
        raise ValueError("Parsed rows contained no valid student numbers and names.")

    summary = {
        "course_code": course_code.upper() if course_code else "",
        "course_title": course_title,
        "lecturer_name": lecturer_name,
        "default_section": default_section or "",
        "row_count": len(final_rows),
        "warnings": warnings,
    }
    return {"summary": summary, "rows": final_rows}
