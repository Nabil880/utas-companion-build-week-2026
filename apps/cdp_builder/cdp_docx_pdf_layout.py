"""
PDF export tweaks for CDP (LibreOffice can render nested side-by-side tables too narrowly).

`build_cdp_docx` output is unchanged for .docx download. Only the PDF pipeline calls
`apply_pdf_faculty_schedule_layout`: keep Faculty Details | Schedule **side by side**, and
force full-width table markup + fixed layout + per-cell widths so LibreOffice expands them.
"""

from __future__ import annotations

import io
import logging

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from apps.cdp_builder.cdp_docx import (
    _set_nested_table_width_pct,
    _set_table_column_widths,
    _set_weekly_theory_cell_widths,
)

logger = logging.getLogger(__name__)

# PDF-only: wider side-by-side columns than docx build (3.15+3.15). LibreOffice scales to page.
_PDF_WRAPPER_COL_INCHES = (5.0, 5.0)

# Faculty Details nested table (PDF): first column = field labels (Name, Room No., …).
# Base label width was 0.88"; add 1" to that column; remainder goes to the value column.
_FACULTY_DETAILS_LABEL_COL_INCHES = 0.88 + 1.0


def _ensure_table_width_pct(tbl, pct: int = 100) -> None:
    """Ensure w:tblW exists (LibreOffice often needs this; cdp's helper only updates if present)."""
    tbl_elm = tbl._tbl
    tbl_pr = tbl_elm.tblPr
    if tbl_pr is None:
        tbl_pr = OxmlElement("w:tblPr")
        tbl_elm.insert(0, tbl_pr)
    tbl_w = tbl_pr.find(qn("w:tblW"))
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:type"), "pct")
    tbl_w.set(qn("w:w"), str(int(pct * 50)))


def _set_table_width_dxa(tbl, width_dxa: int) -> None:
    """Absolute table width in DXA (twips); helps LibreOffice honor width vs pct-only."""
    tbl_elm = tbl._tbl
    tbl_pr = tbl_elm.tblPr
    if tbl_pr is None:
        tbl_pr = OxmlElement("w:tblPr")
        tbl_elm.insert(0, tbl_pr)
    tbl_w = tbl_pr.find(qn("w:tblW"))
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:type"), "dxa")
    tbl_w.set(qn("w:w"), str(int(width_dxa)))


def _cell_text(cell) -> str:
    parts: list[str] = []
    for para in cell.paragraphs:
        for run in para.runs:
            if run.text:
                parts.append(run.text)
    return "".join(parts)


def _row0_combined_text(table) -> str:
    if not table.rows:
        return ""
    return "".join(_cell_text(c) for c in table.rows[0].cells)


def _is_faculty_schedule_wrapper(table) -> bool:
    """1×2 wrapper: left = Faculty Details nested, right = Schedule of Course Lectures nested."""
    if len(table.rows) != 1:
        return False
    cells = table.rows[0].cells
    if len(cells) != 2:
        return False
    c0, c1 = cells[0], cells[1]
    if not c0.tables or not c1.tables:
        return False
    fac = c0.tables[0]
    sched = c1.tables[0]
    t0 = _row0_combined_text(fac)
    t1 = _row0_combined_text(sched)
    return (
        "Faculty Details" in t0
        and "Schedule" in t1
        and "Lectures" in t1
    )


def _widen_faculty_schedule_wrapper_for_pdf(wrapper) -> None:
    """Keep 1×2 layout; maximize width for LibreOffice PDF."""
    row = wrapper.rows[0]
    c0, c1 = row.cells[0], row.cells[1]
    if not c0.tables or not c1.tables:
        return
    fac = c0.tables[0]
    sched = c1.tables[0]

    w0, w1 = _PDF_WRAPPER_COL_INCHES
    total_in = w0 + w1

    wrapper.autofit = False
    _set_table_column_widths(wrapper, [w0, w1])
    _ensure_table_width_pct(wrapper, 100)
    # Absolute width in DXA (1" = 1440 twips) — LO often respects this with fixed columns.
    _set_table_width_dxa(wrapper, int(round(total_in * 1440)))

    half = w0
    fac.autofit = False
    sched.autofit = False
    _set_nested_table_width_pct(fac, 100)
    _set_nested_table_width_pct(sched, 100)
    _ensure_table_width_pct(fac, 100)
    _ensure_table_width_pct(sched, 100)
    _set_table_width_dxa(fac, int(round(half * 1440)))
    _set_table_width_dxa(sched, int(round(half * 1440)))

    if len(fac.columns) >= 2:
        # Label column +1" vs old 0.88"; leave at least 0.5" for the value column.
        fac_label = min(_FACULTY_DETAILS_LABEL_COL_INCHES, half - 0.5)
        fac_w = [fac_label, half - fac_label]
        _set_table_column_widths(fac, fac_w)
        _set_weekly_theory_cell_widths(fac, fac_w)
    if len(sched.columns) >= 5:
        parts = (0.14, 0.16, 0.16, 0.22, 0.32)
        sched_w = [half * p for p in parts]
        _set_table_column_widths(sched, sched_w)
        _set_weekly_theory_cell_widths(sched, sched_w)


def apply_pdf_faculty_schedule_layout(docx_bytes: bytes) -> bytes:
    """
    Adjust CDP docx bytes before LibreOffice PDF conversion only.
    Does not run for .docx download.
    """
    try:
        doc = Document(io.BytesIO(docx_bytes))
    except Exception as e:
        logger.warning("apply_pdf_faculty_schedule_layout: could not open docx: %s", e)
        return docx_bytes

    for tbl in list(doc.tables):
        if not _is_faculty_schedule_wrapper(tbl):
            continue
        try:
            _widen_faculty_schedule_wrapper_for_pdf(tbl)
        except Exception as e:
            logger.warning("apply_pdf_faculty_schedule_layout: could not widen wrapper: %s", e)

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
