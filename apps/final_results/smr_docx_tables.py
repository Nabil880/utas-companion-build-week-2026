"""
Official Student Marks Report DOCX table helpers (CGA-SMR-DOCX-2).

Uses a paragraph marker + post-render replacement because docxtpl subdocs require
docxcompose, which is not installed in this project. For ``{{p smr_student_marks_table}}``,
docxtpl leaves the marker as raw body text; we splice native table OOXML into document.xml.
"""
from __future__ import annotations

import io
from typing import Any

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import RGBColor, Twips

# Rendered into the template via {{p smr_student_marks_table}}; replaced after docxtpl render.
SMR_STUDENT_MARKS_TABLE_MARKER = "[[UTAS_SMR_STUDENT_MARKS_TABLE]]"

SMR_STUDENT_MARKS_HEADER_FILL = "156082"
SMR_STUDENT_MARKS_STRIPE_FILL = "C1E4F5"
SMR_STUDENT_MARKS_BODY_FILL = "FFFFFF"

SMR_STUDENT_MARKS_TABLE_HEADERS: tuple[str, ...] = (
    "S No",
    "Section",
    "Student ID",
    "Student Name",
    "Test 1/Assignment",
    "Mid",
    "Final Exam",
    "Lab Total",
    "Total",
    "Grade",
    "Status",
)

# Landscape SMR text width (~10 in); Student Name column absorbs extra space.
SMR_STUDENT_MARKS_TABLE_WIDTH_DXA = 14400
SMR_STUDENT_MARKS_COLUMN_WIDTHS_DXA: tuple[int, ...] = (
    650,  # S No
    750,  # Section
    1200,  # Student ID
    4000,  # Student Name
    1050,  # Test 1/Assignment
    900,  # Mid
    1000,  # Final Exam
    1000,  # Lab Total
    900,  # Total
    700,  # Grade
    2250,  # Status
)

SMR_STUDENT_MARKS_TABLE_FIELD_KEYS: tuple[str, ...] = (
    "s_no",
    "section",
    "student_id",
    "student_name",
    "test1",
    "mid",
    "final_exam",
    "lab_total",
    "total",
    "grade",
    "status",
)


def build_smr_student_marks_docx_rows(offering, *, result_rows: list | None = None) -> list[dict[str, str]]:
    """
    Fixed-column student marks rows for the official SMR DOCX table.

    Reuses ``build_student_marks_report_marks_table`` (same path as the offering page).
    """
    from apps.final_results.reporting import build_student_marks_report_marks_table

    table = build_student_marks_report_marks_table(offering, result_rows=result_rows)
    docx_rows: list[dict[str, str]] = []
    for item in table.get("rows") or []:
        fields = item.get("fields") or {}
        docx_rows.append(
            {
                "s_no": str(fields.get("s_no", "")),
                "section": str(fields.get("section", "—")),
                "student_id": str(fields.get("student_id", "")),
                "student_name": str(fields.get("student_name", "")),
                "test1": str(fields.get("test1", "—")),
                "mid": str(fields.get("mid", "—")),
                "final_exam": str(fields.get("final_exam", "—")),
                "lab_total": str(fields.get("lab_total", "—")),
                "total": str(fields.get("total", "—")),
                "grade": str(fields.get("grade", "—")),
                "status": str(fields.get("status", "")),
            }
        )
    return docx_rows


def _set_cell_fill(cell, fill_hex: str) -> None:
    """Apply solid background fill to a table cell (hex without ``#``)."""
    fill = fill_hex.lstrip("#").upper()
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def _set_cell_text(
    cell,
    text: str,
    *,
    bold: bool = False,
    color_rgb: RGBColor | None = None,
) -> None:
    cell.text = ""
    run = cell.paragraphs[0].add_run(text)
    if bold:
        run.bold = True
    if color_rgb is not None:
        run.font.color.rgb = color_rgb


def _apply_student_marks_table_layout(table) -> None:
    table.autofit = False
    table.allow_autofit = False
    table.width = Twips(SMR_STUDENT_MARKS_TABLE_WIDTH_DXA)
    for col_idx, width_dxa in enumerate(SMR_STUDENT_MARKS_COLUMN_WIDTHS_DXA):
        for cell in table.columns[col_idx].cells:
            cell.width = Twips(width_dxa)


def _build_student_marks_table_element(doc, rows: list[dict[str, str]]):
    row_count = 1 + len(rows)
    col_count = len(SMR_STUDENT_MARKS_TABLE_HEADERS)
    table = doc.add_table(rows=row_count, cols=col_count)
    table.style = "Table Grid"
    _apply_student_marks_table_layout(table)

    header_cells = table.rows[0].cells
    for col_idx, label in enumerate(SMR_STUDENT_MARKS_TABLE_HEADERS):
        cell = header_cells[col_idx]
        _set_cell_fill(cell, SMR_STUDENT_MARKS_HEADER_FILL)
        _set_cell_text(cell, label, bold=True, color_rgb=RGBColor(255, 255, 255))

    for row_idx, row_data in enumerate(rows, start=1):
        stripe_fill = SMR_STUDENT_MARKS_STRIPE_FILL if row_idx % 2 == 0 else SMR_STUDENT_MARKS_BODY_FILL
        cells = table.rows[row_idx].cells
        for col_idx, key in enumerate(SMR_STUDENT_MARKS_TABLE_FIELD_KEYS):
            cell = cells[col_idx]
            _set_cell_fill(cell, stripe_fill)
            _set_cell_text(cell, str(row_data.get(key, "—")))

    return table._tbl


def inject_smr_student_marks_table(doc, rows: list[dict[str, str]]) -> bool:
    """
    Replace the paragraph containing ``SMR_STUDENT_MARKS_TABLE_MARKER`` with a native Word table.

    Returns True when the marker was found and replaced.
    """
    for paragraph in doc.paragraphs:
        if SMR_STUDENT_MARKS_TABLE_MARKER in (paragraph.text or ""):
            p_element = paragraph._element
            parent = p_element.getparent()
            tbl_element = _build_student_marks_table_element(doc, rows)
            parent.insert(parent.index(p_element), tbl_element)
            parent.remove(p_element)
            return True
    return False


def _student_marks_table_tbl_xml(rows: list[dict[str, str]]) -> str:
    tmp = Document()
    return _build_student_marks_table_element(tmp, rows).xml


def _inject_smr_table_via_document_xml(docx_bytes: bytes, rows: list[dict[str, str]]) -> bytes:
    """Replace a bare ``{{p }}`` marker left in document.xml by docxtpl."""
    import zipfile

    tbl_xml = _student_marks_table_tbl_xml(rows)
    zin = zipfile.ZipFile(io.BytesIO(docx_bytes), "r")
    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "word/document.xml":
                xml = data.decode("utf-8")
                if SMR_STUDENT_MARKS_TABLE_MARKER in xml:
                    xml = xml.replace(SMR_STUDENT_MARKS_TABLE_MARKER, tbl_xml)
                data = xml.encode("utf-8")
            zout.writestr(item.filename, data, compress_type=zipfile.ZIP_DEFLATED)
    return out_buf.getvalue()


def _docx_document_xml_contains_marker(docx_bytes: bytes) -> bool:
    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
            xml = zf.read("word/document.xml")
    except Exception:
        return False
    return SMR_STUDENT_MARKS_TABLE_MARKER.encode("utf-8") in xml


def post_render_inject_smr_student_marks_table(docx_bytes: bytes, rows: list[dict[str, str]]) -> bytes:
    """Open rendered DOCX bytes, inject the student marks table, return updated bytes."""
    from docx import Document

    if not _docx_document_xml_contains_marker(docx_bytes):
        return docx_bytes

    doc = Document(io.BytesIO(docx_bytes))
    if inject_smr_student_marks_table(doc, rows):
        out = io.BytesIO()
        doc.save(out)
        body = out.getvalue()
        if not _docx_document_xml_contains_marker(body):
            return body

    return _inject_smr_table_via_document_xml(docx_bytes, rows)


def smr_component_averages_chart_rows_for_docx(chart: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Filter/order component-average rows for the official DOCX chart."""
    if not chart:
        return []
    order = ("Test 1/Assignment", "Mid", "Final Exam", "Lab average")
    by_label = {str(r.get("label") or ""): r for r in (chart.get("rows") or [])}
    return [by_label[label] for label in order if label in by_label]
