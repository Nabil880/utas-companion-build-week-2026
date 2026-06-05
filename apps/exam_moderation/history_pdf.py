"""
PDF export for Exam Moderation History — tabular report matching the history page filters.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from django.utils.dateformat import format as date_format
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _truncate(value: str, max_len: int) -> str:
    s = (value or "").strip()
    if len(s) <= max_len:
        return s
    return s[: max_len - 1] + "…"


def _user_label(user) -> str:
    if not user:
        return "—"
    full = (user.get_full_name() or "").strip()
    if full:
        return _truncate(full, 48)
    return _truncate((user.username or "").strip(), 48)


def _approved_display(dt) -> str:
    if not dt:
        return "—"
    return date_format(dt, "d M Y, g:i A")


def moderation_history_pdf_data_rows(queryset) -> list[list[str]]:
    """
    Table body rows for the PDF (and for unit tests). One row per moderation request.
    """
    rows: list[list[str]] = []
    for req in queryset:
        rows.append(
            [
                req.academic_year or "—",
                req.semester or "—",
                (req.course_code or "").strip(),
                _truncate(req.course_title or "", 42),
                (req.template_used_for or "").strip(),
                _user_label(req.created_by),
                _user_label(req.moderator),
                _user_label(req.program_coordinator),
                _approved_display(getattr(req, "approved_at", None)),
                _truncate(req.get_status_display(), 24),
            ]
        )
    return rows


HEADER = [
    "Academic Year",
    "Semester",
    "Course Code",
    "Course Title",
    "Exam Type",
    "Course Coordinator /\nInitiator",
    "Moderator",
    "Program Coordinator /\nPC",
    "Approval /\nFinalized Date",
    "Status",
]


def _filter_summary_lines(filters: dict[str, str]) -> list[str]:
    def label(k: str, name: str) -> str:
        v = (filters.get(k) or "").strip()
        return f"{name}: {v if v else 'All'}"

    return [
        label("academic_year", "Academic Year"),
        label("semester", "Semester"),
        label("exam_type", "Exam Type"),
        label("course_q", "Course Code"),
    ]


def build_moderation_history_pdf_bytes(
    *,
    filters: dict[str, str],
    data_rows: list[list[str]],
) -> bytes:
    """
    Build PDF bytes. When ``data_rows`` is empty, emit title, filter summary, and an empty-state message.
    """
    buf = BytesIO()
    page = landscape(A4)
    doc = SimpleDocTemplate(
        buf,
        pagesize=page,
        leftMargin=0.45 * inch,
        rightMargin=0.45 * inch,
        topMargin=0.5 * inch,
        bottomMargin=0.5 * inch,
        title="Exam Moderation History",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        name="EMHTitle",
        parent=styles["Heading1"],
        fontSize=14,
        spaceAfter=6,
    )
    sub_style = ParagraphStyle(
        name="EMHSub",
        parent=styles["Normal"],
        fontSize=9,
        textColor=colors.HexColor("#444444"),
        spaceAfter=10,
    )
    small = ParagraphStyle(name="EMHSmall", parent=styles["Normal"], fontSize=8, leading=10)

    story: list[Any] = [
        Paragraph("Exam Moderation History", title_style),
        Paragraph("Approved exam moderation records within your access scope.", sub_style),
    ]
    for line in _filter_summary_lines(filters):
        story.append(Paragraph(line.replace("&", "&amp;"), small))
    story.append(Spacer(1, 10))

    if not data_rows:
        story.append(
            Paragraph(
                "No approved exam moderation records found for the selected filters.",
                styles["Normal"],
            )
        )
        doc.build(story)
        return buf.getvalue()

    avail_w = page[0] - doc.leftMargin - doc.rightMargin
    col_weights = [0.8, 0.5, 0.75, 1.35, 0.55, 1.05, 1.0, 1.05, 1.05, 0.9]
    scale = avail_w / sum(col_weights)
    col_widths = [w * scale for w in col_weights]

    header_cells = [Paragraph(h.replace("\n", "<br/>"), small) for h in HEADER]
    body = [header_cells]
    for row in data_rows:
        body.append([Paragraph(_escape_cell(c), small) for c in row])

    t = Table(body, colWidths=col_widths, repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 7),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eaeaf0")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#222222")),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fafafa")]),
            ]
        )
    )
    story.append(t)
    doc.build(story)
    return buf.getvalue()


def _escape_cell(text: str) -> str:
    s = text or ""
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br/>")
    )
