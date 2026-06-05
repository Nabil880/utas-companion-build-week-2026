"""
Server-side PDF reports for projection runs (ReportLab).

Used for advisor matrix (landscape) and registrar demand summaries.
"""

from __future__ import annotations

import io
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .projection_review_presentation import MatrixColumnDef, PROJECTION_CELL_YES


def _truncate(s: str, n: int = 40) -> str:
    s = (s or "").strip()
    if len(s) <= n:
        return s
    return s[: n - 1] + "…"


def build_advisor_matrix_pdf_bytes(*, presentation: dict[str, Any]) -> bytes:
    """Landscape PDF: run header + wide student × course matrix."""
    header = presentation["run_header"]
    meta_cols: list[MatrixColumnDef] = [
        c for c in presentation["metadata_columns"] if c.key != "student_detail_link"
    ]
    course_cols: list[MatrixColumnDef] = presentation["course_columns"]
    rows = presentation["rows"]

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title=f"Projection run {header['run_id']}",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ptitle",
        parent=styles["Heading1"],
        fontSize=14,
        leading=16,
        spaceAfter=6,
    )
    meta_style = ParagraphStyle(
        "pmeta",
        parent=styles["Normal"],
        fontSize=8,
        leading=10,
    )
    story = []
    spec = (header.get("specialization") or "").strip()
    spec_bit = f" · {spec}" if spec and spec != "—" else ""
    story.append(
        Paragraph(
            f"Course projection matrix · Run #{header['run_id']} · {header['target_term']}{spec_bit} · {header['advisor_name']}",
            title_style,
        )
    )
    gen = header.get("generated_at")
    gen_s = gen.strftime("%Y-%m-%d %H:%M") if gen else "—"
    policy = header.get("policy_version")
    policy_s = f"v{policy}" if policy is not None else "—"
    summary_line = (
        f"Generated: {gen_s} · Policy: {policy_s} · Curriculum: {header.get('curriculum_versions', '—')} · "
        f"Students: {header.get('student_count', 0)} · Predictions: {header.get('total_predictions', 0)} · "
        f"Students w/ warnings: {header.get('warning_student_count', 0)}"
    )
    if header.get("stale"):
        summary_line += " · STALE — regenerate before operational use."
    story.append(Paragraph(summary_line.replace("&", "&amp;"), meta_style))
    story.append(Spacer(1, 4 * mm))

    all_cols = meta_cols + course_cols
    table_data: list[list[str]] = [[c.label for c in all_cols]]

    for row in rows:
        cells: list[str] = []
        for col in all_cols:
            key = col.key
            val = row.get(key, "")
            if col.kind == "course":
                display = "Y" if val == PROJECTION_CELL_YES else ""
            else:
                display = _truncate(str(val) if val is not None else "", 36)
            cells.append(display)
        table_data.append(cells)

    n_meta = len(meta_cols)
    n_courses = len(course_cols)
    total_w = landscape(A4)[0] - 24 * mm
    meta_w_unit = 22 * mm
    rest = total_w - meta_w_unit * n_meta
    course_w = max(8 * mm, rest / n_courses) if n_courses else rest
    col_widths = [meta_w_unit] * n_meta + [course_w] * n_courses

    tbl = Table(table_data, colWidths=col_widths, repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1a2744")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 5.5),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#334466")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6fa")]),
            ]
        )
    )
    story.append(tbl)
    doc.build(story)
    return buffer.getvalue()


def build_registrar_demand_pdf_bytes(*, run_header: dict[str, Any], demand_rows: list[dict[str, Any]]) -> bytes:
    """Landscape PDF: course demand table with counts."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title="Registrar demand summary",
    )
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=styles["Heading1"], fontSize=14, leading=16)
    body = ParagraphStyle("body", parent=styles["Normal"], fontSize=8, leading=10)

    story = []
    story.append(
        Paragraph(
            f"Registrar demand summary · Run #{run_header['run_id']} · {run_header['target_term']} · {run_header['advisor_name']}",
            h1,
        )
    )
    gen = run_header.get("generated_at")
    pv = run_header.get("policy_version")
    pv_s = f"v{pv}" if pv is not None else "—"
    story.append(
        Paragraph(
            f"Generated: {gen.strftime('%Y-%m-%d %H:%M') if gen else '—'} · Policy: {pv_s} · "
            f"Curriculum: {run_header.get('curriculum_versions', '—')}",
            body,
        )
    )
    story.append(Spacer(1, 4 * mm))

    headers = [
        "Course",
        "Title",
        "Specialization",
        "Level",
        "Rec. semester",
        "Total",
        "Repeat",
        "First-time",
        "Warnings",
        "Notes",
    ]
    data = [headers]
    for r in demand_rows:
        data.append(
            [
                str(r["course_code"]),
                _truncate(str(r.get("course_title") or r.get("title") or ""), 48),
                _truncate(str(r.get("specialization") or ""), 24),
                str(r.get("level_stage") or "—"),
                str(r.get("recommended_semester") or "—"),
                str(r.get("projected_student_count", "")),
                str(r.get("predicted_repeat_count", "")),
                str(r.get("predicted_first_time_count", "")),
                str(r.get("warning_count", "")),
                _truncate(str(r.get("notes") or ""), 32),
            ]
        )

    col_widths = [22 * mm, 42 * mm, 28 * mm, 22 * mm, 22 * mm, 14 * mm, 14 * mm, 18 * mm, 16 * mm, 24 * mm]
    tbl = Table(data, colWidths=col_widths, repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1a2744")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#334466")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6fa")]),
            ]
        )
    )
    story.append(tbl)
    doc.build(story)
    return buffer.getvalue()
