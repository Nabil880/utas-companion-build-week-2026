"""
Parse official CIMS Mark List PDFs (text-based, table-first).

Uses pdfplumber only (no OCR). Supports multi-page PDFs with one section table per file.
"""

from __future__ import annotations

import io
import re
from decimal import Decimal, InvalidOperation
from typing import Any

import pdfplumber

from apps.final_results.section_access import normalize_section_label

_COURSE_CODE_TITLE_RE = re.compile(
    r"^([A-Za-z]{2,6}\d{4,5}[A-Za-z]?)\s*-\s*(.+)$",
    re.IGNORECASE,
)
_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2,6}\d{4,5}[A-Za-z]?)\b", re.IGNORECASE)
_SECTION_RE = re.compile(r"Section\s+No\s*:\s*(\S+)", re.IGNORECASE)
_STUDENT_COUNT_RE = re.compile(r"No\s+Of\s+Student\s*:\s*(\d+)", re.IGNORECASE)
_GENERATED_AT_RE = re.compile(
    r"^(January|February|March|April|May|June|July|August|September|October|November|December)\s+"
    r"\d{1,2},\s+\d{4}\s+\d{1,2}:\d{2}\s+(?:AM|PM)$",
    re.IGNORECASE,
)
_ACADEMIC_YEAR_RE = re.compile(r"(\d{4})\s*/\s*(\d{4})")
_SEMESTER_RE = re.compile(r"Semester\s+(\d+)", re.IGNORECASE)


def _normalize_ws(value: str) -> str:
    return " ".join((value or "").split())


def _normalize_student_number(raw: str) -> str:
    return re.sub(r"\s+", "", (raw or "")).upper()


def _normalize_student_name(raw: str) -> str:
    return _normalize_ws((raw or "").replace("\n", " "))


def _normalize_grade(raw: str) -> str | None:
    value = _normalize_ws(raw)
    if not value or value in {"—", "-", "–"}:
        return None
    return value


def _normalize_result(raw: str) -> str | None:
    value = _normalize_ws(raw).upper()
    if not value:
        return None
    if value in {"P", "F"}:
        return value
    return None


def _parse_marks(raw: str) -> Decimal | None:
    value = _normalize_ws(raw)
    if not value or value in {"—", "-", "–"}:
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _extract_pdf_text(file_bytes: bytes) -> str:
    if not file_bytes:
        raise ValueError("PDF appears empty or unreadable.")
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            if not pdf.pages:
                raise ValueError("PDF appears empty or unreadable.")
            parts: list[str] = []
            for page in pdf.pages:
                txt = page.extract_text() or ""
                if txt.strip():
                    parts.append(txt)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Invalid or unsupported PDF: {exc}") from exc
    full_text = "\n".join(parts)
    if not full_text.strip():
        raise ValueError("PDF appears to contain no extractable text (scanned PDFs are not supported).")
    return full_text


def _find_label_value(text: str, label_variants: list[str]) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        low = stripped.lower()
        for label in label_variants:
            label_low = label.lower()
            if label_low in low:
                match = re.search(r":\s*(.+)$", stripped, re.IGNORECASE)
                if match:
                    return match.group(1).strip()
    return ""


def _parse_course_code_title(raw: str) -> tuple[str, str]:
    cleaned = _normalize_ws(raw)
    if not cleaned:
        return ("", "")
    match = _COURSE_CODE_TITLE_RE.match(cleaned)
    if match:
        return (match.group(1).upper(), match.group(2).strip())
    code_match = _COURSE_CODE_RE.search(cleaned)
    if code_match:
        code = code_match.group(1).upper()
        title = cleaned.replace(code_match.group(0), "", 1).strip(" -")
        return (code, title)
    return ("", cleaned)


def _is_mark_list_header_row(cells: list[str]) -> bool:
    joined = " ".join(cells).lower()
    return "student" in joined and "marks" in joined and "grade" in joined


def _header_column_map(headers: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, header in enumerate(headers):
        low = _normalize_ws(header).lower()
        if "sno" in low or low == "s no":
            mapping["sno"] = idx
        elif "student" in low and "no" in low:
            mapping["student_number"] = idx
        elif "student" in low and "name" in low:
            mapping["student_name"] = idx
        elif "department" in low:
            mapping["department_name"] = idx
        elif low == "marks":
            mapping["marks"] = idx
        elif low == "result":
            mapping["result"] = idx
        elif low == "grade":
            mapping["grade"] = idx
        elif low == "remarks":
            mapping["remarks"] = idx
    return mapping


def _parse_table_rows(
    file_bytes: bytes,
    *,
    section: str,
    warnings: list[str],
) -> list[dict[str, Any]]:
    rows_out: list[dict[str, Any]] = []
    seen_header = False

    with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables() or []:
                if not table:
                    continue
                header_idx = None
                col_map: dict[str, int] = {}
                for row_idx, row in enumerate(table):
                    cells = [_normalize_ws(str(cell or "")) for cell in row]
                    if not any(cells):
                        continue
                    if _is_mark_list_header_row(cells):
                        header_idx = row_idx
                        col_map = _header_column_map(cells)
                        if seen_header:
                            warnings.append("Repeated CIMS table header detected on a later page.")
                        seen_header = True
                        continue
                    if header_idx is None or not col_map:
                        continue

                    def _cell(key: str) -> str:
                        idx = col_map.get(key)
                        if idx is None or idx >= len(row):
                            return ""
                        return _normalize_ws(str(row[idx] or ""))

                    sno_raw = _cell("sno")
                    student_number_raw = _cell("student_number")
                    if not student_number_raw and not sno_raw:
                        continue

                    student_number = _normalize_student_number(student_number_raw)
                    if not student_number:
                        rows_out.append(
                            {
                                "section": section,
                                "sno": sno_raw,
                                "student_number": "",
                                "student_name": _normalize_student_name(_cell("student_name")),
                                "department_name": _cell("department_name"),
                                "marks": None,
                                "result": None,
                                "grade": None,
                                "remarks": _cell("remarks"),
                                "_unparsed": True,
                            }
                        )
                        continue

                    rows_out.append(
                        {
                            "section": section,
                            "sno": sno_raw,
                            "student_number": student_number,
                            "student_name": _normalize_student_name(_cell("student_name")),
                            "department_name": _cell("department_name"),
                            "marks": _parse_marks(_cell("marks")),
                            "result": _normalize_result(_cell("result")),
                            "grade": _normalize_grade(_cell("grade")),
                            "remarks": _cell("remarks"),
                        }
                    )
    return rows_out


def _parse_metadata(full_text: str) -> dict[str, Any]:
    warnings: list[str] = []
    branch = ""
    for line in full_text.splitlines():
        stripped = line.strip()
        if stripped.endswith("Branch"):
            branch = stripped
            break

    report_name = ""
    for line in full_text.splitlines():
        if "mark_list" in line.lower() or "mark list" in line.lower():
            report_name = _normalize_ws(line)
            break

    academic_year = ""
    semester = ""
    for line in full_text.splitlines():
        year_match = _ACADEMIC_YEAR_RE.search(line)
        if year_match:
            academic_year = f"{year_match.group(1)} / {year_match.group(2)}"
        sem_match = _SEMESTER_RE.search(line)
        if sem_match:
            semester = f"Semester {sem_match.group(1)}"

    course_department = _find_label_value(full_text, ["Course Department Name", "Course Department"])
    course_raw = _find_label_value(full_text, ["Course Name"])
    course_code, course_title = _parse_course_code_title(course_raw)
    if not course_code:
        match = _COURSE_CODE_RE.search(full_text)
        if match:
            course_code = match.group(1).upper()
            warnings.append("Course code inferred from document text.")

    section_raw = ""
    section_match = _SECTION_RE.search(full_text)
    if section_match:
        section_raw = section_match.group(1)
    section = normalize_section_label(section_raw)

    lecturer_name = _find_label_value(full_text, ["Lecturer Name", "Lecturer"])
    student_count_declared = None
    count_match = _STUDENT_COUNT_RE.search(full_text)
    if count_match:
        try:
            student_count_declared = int(count_match.group(1))
        except ValueError:
            student_count_declared = None

    generated_at = ""
    for line in full_text.splitlines():
        if _GENERATED_AT_RE.match(line.strip()):
            generated_at = line.strip()
            break

    return {
        "branch": branch,
        "report_name": report_name,
        "academic_year": academic_year,
        "semester": semester,
        "course_department": course_department,
        "course_code": course_code,
        "course_title": course_title,
        "section": section,
        "lecturer_name": lecturer_name,
        "student_count_declared": student_count_declared,
        "generated_at": generated_at,
        "_warnings": warnings,
    }


def _parse_text_fallback(full_text: str, *, section: str, warnings: list[str]) -> list[dict[str, Any]]:
    warnings.append("Table extraction failed; used text fallback parser.")
    rows: list[dict[str, Any]] = []
    row_re = re.compile(
        r"^\s*(\d+)\s+(\S+)\s+(.+?)\s+Engineering\s+(\d+|)\s*([PF]|)\s*([A-Z][+-]?|)\s*$",
        re.IGNORECASE,
    )
    for line in full_text.splitlines():
        match = row_re.match(line.strip())
        if not match:
            continue
        sno, student_number_raw, name, marks_raw, result_raw, grade_raw = match.groups()
        rows.append(
            {
                "section": section,
                "sno": sno,
                "student_number": _normalize_student_number(student_number_raw),
                "student_name": _normalize_student_name(name),
                "department_name": "Engineering",
                "marks": _parse_marks(marks_raw),
                "result": _normalize_result(result_raw),
                "grade": _normalize_grade(grade_raw),
                "remarks": "",
            }
        )
    return rows


def parse_cims_mark_list_pdf(file_bytes: bytes) -> dict[str, Any]:
    """
    Parse a CIMS Mark List PDF into metadata and student rows.

    Raises ValueError when the PDF is empty, unreadable, or contains no CIMS rows.
    """
    full_text = _extract_pdf_text(file_bytes)
    metadata = _parse_metadata(full_text)
    warnings: list[str] = list(metadata.pop("_warnings", []))
    section = metadata.get("section") or ""

    rows = _parse_table_rows(file_bytes, section=section, warnings=warnings)
    parse_method = "table"

    if not rows:
        rows = _parse_text_fallback(full_text, section=section, warnings=warnings)
        parse_method = "text_fallback"

    cleaned_rows: list[dict[str, Any]] = []
    for row in rows:
        item = {key: value for key, value in row.items() if not key.startswith("_")}
        if row.get("_unparsed"):
            item["_unparsed"] = True
        cleaned_rows.append(item)

    if not cleaned_rows:
        raise ValueError("No CIMS mark list rows found in PDF.")

    if metadata.get("student_count_declared") and len(cleaned_rows) != metadata["student_count_declared"]:
        warnings.append(
            f"Parsed {len(cleaned_rows)} rows but PDF declared {metadata['student_count_declared']} students."
        )

    return {
        "metadata": metadata,
        "rows": cleaned_rows,
        "warnings": warnings,
        "parse_method": parse_method,
    }
