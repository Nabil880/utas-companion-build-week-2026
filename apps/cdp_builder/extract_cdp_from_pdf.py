"""
Extract CDP form data from a PDF version of the CDP template.

This is a best-effort text-based extractor intended for PDFs that were
exported from the standard UTAS CDP Word template (same structure as the
`.docx` extractor expects). It does **not** try to OCR scanned images.

We focus on reliably extracting:
- course_code
- course_title
- core course info fields (credit hours, level, passing grade, prerequisites)
- course_description
- course_objectives
- course learning outcomes (CLOs)

Weekly theory/practical tables and detailed schedules are left empty for
PDFs (staff can adjust those manually), because table structure survives
much more cleanly in `.docx` than in PDFs.
"""

from __future__ import annotations

import io
import re
from typing import Tuple

import pdfplumber

from .cdp_data import default_cdp_data


def _normalize(s: str) -> str:
    """Normalize for label matching: lowercase, collapse whitespace."""
    if not s:
        return ""
    return " ".join(str(s).lower().split())


def _extract_text_from_pdf(file_bytes: bytes) -> str:
    """Return all text from the PDF, joined with newlines."""
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            parts = []
            for page in pdf.pages:
                txt = page.extract_text() or ""
                if txt:
                    parts.append(txt)
    except Exception as e:  # pragma: no cover - defensive
        raise ValueError(f"Invalid or unsupported PDF: {e}") from e
    return "\n".join(parts)


def _find_after_label(lines, label_variants, max_lookahead: int = 1) -> str:
    """
    Find a value that appears on the same line after a label, or on the next line.

    label_variants: iterable of strings like ["course code", "course code:"]
    """
    label_norms = [_normalize(l) for l in label_variants]
    for idx, line in enumerate(lines):
        norm = _normalize(line)
        for lv in label_norms:
            if lv and lv in norm:
                # Try after colon on same line
                m = re.search(r":\s*(.+)$", line)
                if m:
                    return m.group(1).strip()
                # Otherwise, look at following line(s)
                for j in range(1, max_lookahead + 1):
                    if idx + j < len(lines):
                        cand = lines[idx + j].strip()
                        if cand:
                            return cand
    return ""


def _extract_block_between(lines, start_label: str, end_labels) -> str:
    """
    Extract a multi-line block between a start label and the next occurrence
    of any end label. Labels are matched by normalized containment.
    """
    start_norm = _normalize(start_label)
    end_norms = [_normalize(e) for e in end_labels]

    start_idx = None
    for i, line in enumerate(lines):
        if start_norm in _normalize(line):
            start_idx = i + 1
            break
    if start_idx is None:
        return ""

    collected = []
    for line in lines[start_idx:]:
        ln = _normalize(line)
        if any(en in ln for en in end_norms):
            break
        if line.strip():
            collected.append(line.rstrip())
    return "\n".join(collected).strip()


def _parse_numbered_list(block: str) -> list[str]:
    """
    Parse a block of text that looks like a numbered list:
    '1. foo  2. bar' or each on its own line.
    """
    if not block:
        return []
    items: list[str] = []
    # First split into lines, then split numbered items within each line.
    for raw_line in block.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Split on pattern 'n.' where n is 1–2 digits.
        parts = re.split(r"\s*(?:\d{1,2}\.)\s+", line)
        for part in parts:
            p = part.strip()
            if p:
                items.append(p)
    return items


def extract_cdp_from_pdf(file_bytes: bytes) -> Tuple[str, str, dict]:
    """
    Parse an uploaded PDF CDP and return (course_code, course_title, data_dict).

    data_dict matches default_cdp_data() keys; only extracted fields are set
    (rest come from default). Raises ValueError if critical extraction fails.
    """
    full_text = _extract_text_from_pdf(file_bytes)
    if not full_text.strip():
        raise ValueError("PDF appears to contain no extractable text.")

    lines = [ln.rstrip() for ln in full_text.splitlines() if ln.strip()]

    data = default_cdp_data()
    course_code = ""
    course_title = ""

    # --- Course code / title / basic info ---
    course_code = _find_after_label(lines, ["Course Code", "Course Code:"]) or ""
    course_title = _find_after_label(lines, ["Course Title", "Course Title:"]) or ""
    credit_hours = _find_after_label(lines, ["Credit hours", "Credit hours:"])
    if credit_hours:
        data["credit_hours"] = credit_hours
    passing_grade = _find_after_label(lines, ["Passing Grade", "Passing Grade:"])
    if passing_grade:
        data["passing_grade"] = passing_grade
    course_level = _find_after_label(lines, ["Course Level", "Course  Level", "Course level"])
    if course_level:
        data["course_level"] = course_level
    prerequisites = _find_after_label(lines, ["Course Pre-requisite(s)/ Co-requisite(s)", "Course Pre-requisite", "Course prerequisite"])
    if prerequisites:
        data["prerequisites"] = prerequisites

    # Contact hours (theory / practical) – they often appear after those labels
    theory = _find_after_label(lines, ["Theory (hr/week)", "Theory (hr/week):", "Theory (hr/week) :"])
    if theory:
        data["contact_hours_theory"] = theory
    practical = _find_after_label(lines, ["Practical (hr/week)", "Practical (hr/week):", "Practical (hr/week) :"])
    if practical:
        data["contact_hours_practical"] = practical

    # --- Course Description block ---
    desc_block = _extract_block_between(
        lines,
        "Course Description",
        [
            "Course Objectives",
            "Course Learning Outcomes",
            "Weekly Distribution of the Topics",
            "Weekly Distribution of the Topics (Theory)",
        ],
    )
    if desc_block:
        data["course_description"] = desc_block

    # --- Objectives and CLOs blocks (as numbered lists) ---
    objectives_block = _extract_block_between(
        lines,
        "Course Objectives",
        [
            "Course Learning Outcomes",
            "Weekly Distribution of the Topics",
            "Weekly Distribution of the Topics (Theory)",
        ],
    )
    if objectives_block:
        data["course_objectives"] = _parse_numbered_list(objectives_block)

    clos_block = _extract_block_between(
        lines,
        "Course Learning Outcomes",
        [
            "Weekly Distribution of the Topics",
            "Weekly Distribution of the Topics (Theory)",
            "Weekly Distribution of the Topics (Practical)",
            "Reference/Resource Materials",
        ],
    )
    if clos_block:
        data["clos"] = _parse_numbered_list(clos_block)

    # We deliberately do not attempt to parse weekly theory/practical tables
    # or faculty/schedule details from PDF, because layout is much harder to
    # reconstruct reliably from text-only extraction.

    return course_code.strip(), course_title.strip(), data

