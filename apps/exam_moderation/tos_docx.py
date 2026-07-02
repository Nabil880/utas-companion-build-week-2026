"""
DOCX export for the Exam Moderation Table of Specifications (ToS) (Step 4).

Uses apps.cdp_builder.docx_template_engine.fill_docx_template with {{ key }} placeholders.
"""

from __future__ import annotations

import io

from django.conf import settings
from django.utils.formats import date_format

from apps.cdp_builder.docx_template_engine import get_template_path, replace_placeholders_in_document

from .footer_context import build_exam_moderation_footer_context
from .models import ExamModerationRequest
from .moderation_form_header import creator_branch_display


def _get_tos_rows_padded(tos_preview):
    """Return 10 rows for ToS table (CLO1–CLO10), filling with empty dicts if missing."""
    empty = {
        "cloNo": "",
        "cloText": "",
        "weightagePct": "",
        "weightedMarks": "",
        "actualAllottedMarks": "",
        "lotsMarks": "",
        "hotsMarks": "",
    }
    if tos_preview and isinstance(tos_preview, dict) and isinstance(tos_preview.get("rows"), list):
        by_num = {r.get("cloNo", ""): r for r in tos_preview["rows"]}
        return [by_num.get(f"CLO{i}") or {**empty, "cloNo": f"CLO{i}"} for i in range(1, 11)]
    return [{**empty, "cloNo": f"CLO{i}"} for i in range(1, 11)]


def _fmt_date(d) -> str:
    if not d:
        return ""
    return date_format(d, format="j M Y")


def _read_artifact_bytes(artifact) -> bytes | None:
    if not artifact or not artifact.file:
        return None
    artifact.file.open("rb")
    try:
        return artifact.file.read()
    finally:
        artifact.file.close()


def _designation_and_name(user, default_designation: str) -> tuple[str, str]:
    """
    Display designation comes from StaffProfile.designation (job title), not Role.
    Role is used for permissions and may not match the user's job title.
    """
    if not user:
        return default_designation, ""
    profile = getattr(user, "staff_profile", None)
    designation = (
        (profile.designation if profile and getattr(profile, "designation", None) else "") or ""
    ).strip()
    if not designation:
        designation = default_designation
    name = ""
    if profile and getattr(profile, "name", None):
        name = (profile.name or "").strip()
    if not name:
        name = (user.get_full_name() or user.username or "").strip()
    return designation, name


def _exam_marks(req: ExamModerationRequest) -> str:
    if req.template_used_for == "MID":
        return str(req.mid_sem_exam_marks)
    return str(req.final_exam_marks)


def _tos_table_block(req: ExamModerationRequest) -> str:
    """
    Human-readable ToS table block suitable for a single DOCX placeholder.
    If you want a true Word table, put per-cell placeholders in the template instead.
    """
    preview = req.tos_snapshot or {}
    rows = _get_tos_rows_padded(preview)
    lines = []
    lines.append("CLO | Weightage% | Weighted Marks | Actual Allotted Marks | LOT | HOT | CLO Text")
    for r in rows:
        clo = (r.get("cloNo") or "").replace("CLO", "").strip()
        lines.append(
            f"{clo} | {r.get('weightagePct','')} | {r.get('weightedMarks','')} | {r.get('actualAllottedMarks','')} | {r.get('lotsMarks','')} | {r.get('hotsMarks','')} | {r.get('cloText','')}"
        )
    cs = preview.get("cognitiveSummary") if isinstance(preview, dict) else None
    if cs:
        lines.append("")
        lines.append(f"TOTAL MARKS: {cs.get('totalMarks','')}")
        lines.append(f"LOTS: {cs.get('lotsMarks','')} ({cs.get('lotsRatio','')}%)")
        lines.append(f"HOTS: {cs.get('hotsMarks','')} ({cs.get('hotsRatio','')}%)")
    return "\n".join(lines)


def _normalize_placeholder_text(text: str) -> str:
    return " ".join((text or "").split())


def _iter_cell_paragraphs_deep(cell):
    """Paragraphs in a table cell, including nested tables."""
    for p in cell.paragraphs:
        yield p
    for table in cell.tables:
        for row in table.rows:
            for c in row.cells:
                yield from _iter_cell_paragraphs_deep(c)


def _iter_document_paragraphs_deep(doc):
    """
    Yield paragraphs in the main document body, including paragraphs inside tables (nested).
    (No header/footer scanning needed for ToS export.)
    """
    for p in doc.paragraphs:
        yield p
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                yield from _iter_cell_paragraphs_deep(cell)


def _find_paragraphs_matching_placeholder_anywhere(doc, placeholder_key: str):
    """Find paragraphs whose text is exactly '{{ placeholder_key }}' (whitespace-insensitive)."""
    target = _normalize_placeholder_text(f"{{{{ {placeholder_key} }}}}")
    return [p for p in _iter_document_paragraphs_deep(doc) if _normalize_placeholder_text(p.text) == target]


def _set_cell_text(
    cell,
    text: str,
    *,
    bold: bool = False,
    align_center: bool = False,
    font_color_hex: str | None = None,
):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import RGBColor

    for para in cell.paragraphs:
        for child in list(para._p):
            para._p.remove(child)
    para = cell.paragraphs[0] if cell.paragraphs else cell.add_paragraph()
    run = para.add_run(str(text or ""))
    run.bold = bool(bold)
    if font_color_hex:
        try:
            run.font.color.rgb = RGBColor.from_string(font_color_hex.lstrip("#").upper())
        except Exception:
            pass
    if align_center:
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER


def _shade_cell(cell, hex_color: str):
    """
    Apply solid fill shading to a table cell.
    hex_color: e.g. '747474' (no leading #).
    """
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    # Remove any existing shading so later calls override cleanly.
    try:
        existing = tc_pr.findall(qn("w:shd"))
        for el in existing:
            tc_pr.remove(el)
    except Exception:
        pass
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), (hex_color or "").lstrip("#"))
    tc_pr.append(shd)


def _pct_1dp(value) -> str:
    """Match the app's `|pct` filter: 0–1 -> 0.0–100.0 with 1 decimal."""
    if value is None or value == "":
        return ""
    try:
        return f"{float(value) * 100:.1f}"
    except (TypeError, ValueError):
        return ""


def _fmt_num(value) -> str:
    """Human-ish number formatting for ToS cells (avoid 13.0 -> 13.0, keep ints)."""
    if value is None or value == "":
        return ""
    try:
        f = float(value)
    except (TypeError, ValueError):
        s = str(value).strip()
        return s
    if f.is_integer():
        return str(int(f))
    return str(f)


def _is_row_effectively_empty(r: dict) -> bool:
    text = (r.get("cloText") or "").strip()
    if text:
        return False
    for k in ("weightagePct", "weightedMarks", "actualAllottedMarks", "lotsMarks", "hotsMarks"):
        v = r.get(k)
        if v not in (None, "", 0, 0.0):
            try:
                if float(v) != 0.0:
                    return False
            except Exception:
                return False
    return True


def _insert_tos_table_at_placeholder(doc, req: ExamModerationRequest, placeholder_key: str = "tos_table") -> None:
    """
    Replace a paragraph containing only {{ tos_table }} with a real Word table that matches
    the ToS layout shown in the app (header + 10 CLO rows + totals/ratios).
    """
    matches = _find_paragraphs_matching_placeholder_anywhere(doc, placeholder_key)
    if not matches:
        return

    preview = req.tos_snapshot or {}
    padded_rows = _get_tos_rows_padded(preview)
    # Trim trailing empty CLO rows so we don't show 8/9/10 if they have no data (matches app expectation).
    last_nonempty = -1
    for i, r in enumerate(padded_rows):
        if not _is_row_effectively_empty(r):
            last_nonempty = i
    rows = padded_rows[: last_nonempty + 1] if last_nonempty >= 0 else []
    cs = preview.get("cognitiveSummary") if isinstance(preview, dict) else None

    # 2 header rows + N CLO rows + 3 footer rows (TOTAL + ratios)
    header_rows = 2
    footer_rows = 3
    n_rows = header_rows + len(rows) + footer_rows
    n_cols = 7

    table = doc.add_table(rows=n_rows, cols=n_cols)
    try:
        table.style = "Table Grid"
    except Exception:
        pass
    # Light yellow fill for all non-header cells (headers/LOT/HOT/footer labels will override later).
    LIGHT_YELLOW = "FFF2CC"
    for row in table.rows:
        for cell in row.cells:
            _shade_cell(cell, LIGHT_YELLOW)

    # Header row 1
    HEADER_GREY = "adadad"
    headers = [
        "CLO No.",
        "Course Learning Outcome",
        "% Weightage",
        "Weighted Marks",
        "Actual Allotted Marks",
        "Level of difficulty",
        "",
    ]
    for c, text in enumerate(headers):
        _set_cell_text(table.rows[0].cells[c], text, bold=True, align_center=True)
        _shade_cell(table.rows[0].cells[c], HEADER_GREY)

    # Merge header cells to match the app:
    # - First 5 columns span two header rows (vertical merge).
    # - "Level of difficulty" spans LOT+HOT (horizontal merge).
    merged_header_cells = []
    for c in range(0, 5):
        merged = table.rows[0].cells[c].merge(table.rows[1].cells[c])
        merged_header_cells.append(merged)
    merged_level = table.rows[0].cells[5].merge(table.rows[0].cells[6])
    # Re-apply header text to the merged top-left cells (merging can clear/reflow content).
    for c, text in enumerate(headers[:5]):
        cell = merged_header_cells[c] if c < len(merged_header_cells) else table.rows[0].cells[c]
        _set_cell_text(cell, text, bold=True, align_center=True)
        _shade_cell(cell, HEADER_GREY)
    _set_cell_text(merged_level, "Level of difficulty", bold=True, align_center=True)
    _shade_cell(merged_level, HEADER_GREY)

    # Header row 2
    subheaders = ["", "", "", "", "", "LOT", "HOT"]
    for c, text in enumerate(subheaders):
        # Columns 0-4 are vertically merged into the first header row; don't touch them here
        # or we'd wipe the merged header text.
        if c < 5:
            continue
        _set_cell_text(table.rows[1].cells[c], text, bold=True, align_center=True)
        # Match app colors:
        # - LOT header: #2a6b8a (blue)
        # - HOT header: #a63d3d (red)
        _shade_cell(table.rows[1].cells[c], "2a6b8a" if c == 5 else "a63d3d")

    # CLO rows
    for i, r in enumerate(rows):
        tr = table.rows[header_rows + i]
        clo_no = (r.get("cloNo") or "").strip()
        clo_short = clo_no.replace("CLO", "").strip() if clo_no else ""
        _set_cell_text(tr.cells[0], clo_short, align_center=True)
        _set_cell_text(tr.cells[1], (r.get("cloText") or "").strip())
        w = _pct_1dp(r.get("weightagePct"))
        _set_cell_text(tr.cells[2], (w + "%") if w else "", align_center=True)
        _set_cell_text(tr.cells[3], _fmt_num(r.get("weightedMarks")), align_center=True)
        _set_cell_text(tr.cells[4], _fmt_num(r.get("actualAllottedMarks")), align_center=True)
        _set_cell_text(tr.cells[5], _fmt_num(r.get("lotsMarks")), align_center=True)
        _set_cell_text(tr.cells[6], _fmt_num(r.get("hotsMarks")), align_center=True)

    # Footer rows, matching the app (tfoot in edit.html)
    base = header_rows + len(rows)

    total_marks = cs.get("totalMarks", "") if cs else ""
    lots_marks = cs.get("lotsMarks", "") if cs else ""
    hots_marks = cs.get("hotsMarks", "") if cs else ""
    lots_ratio = cs.get("lotsRatio", "") if cs else ""
    hots_ratio = cs.get("hotsRatio", "") if cs else ""
    target_lots_ratio = cs.get("targetLotsRatio", "") if cs else ""
    target_hots_ratio = cs.get("targetHotsRatio", "") if cs else ""

    # Row 1: TOTAL
    r_total = table.rows[base].cells
    # merge col0..col1 for "T O T A L"
    r_total[0].merge(r_total[1])
    _set_cell_text(r_total[0], "T O T A L", bold=True)
    _shade_cell(r_total[0], HEADER_GREY)
    _set_cell_text(r_total[2], "100%", align_center=True)
    _set_cell_text(r_total[3], _fmt_num(total_marks), align_center=True)
    _set_cell_text(r_total[4], _fmt_num(total_marks), align_center=True)
    _set_cell_text(r_total[5], _fmt_num(lots_marks), align_center=True)
    _set_cell_text(r_total[6], _fmt_num(hots_marks), align_center=True)

    # Row 2: Ratio of LOT & HOT
    r_ratio = table.rows[base + 1].cells
    r_ratio[0].merge(r_ratio[4])
    _set_cell_text(r_ratio[0], "Ratio of LOT & HOT")
    _shade_cell(r_ratio[0], HEADER_GREY)
    lr = _pct_1dp(lots_ratio)
    hr = _pct_1dp(hots_ratio)
    _set_cell_text(r_ratio[5], (lr + "%") if lr else "", align_center=True, bold=True, font_color_hex="FFFFFF")
    _shade_cell(r_ratio[5], "2a6b8a")
    _set_cell_text(r_ratio[6], (hr + "%") if hr else "", align_center=True, bold=True, font_color_hex="FFFFFF")
    _shade_cell(r_ratio[6], "a63d3d")

    # Row 3: Percentage of LOT & HOT Based on Level
    r_target = table.rows[base + 2].cells
    r_target[0].merge(r_target[4])
    _set_cell_text(r_target[0], "Percentage of LOT & HOT Based on Level")
    _shade_cell(r_target[0], HEADER_GREY)
    tlr = _pct_1dp(target_lots_ratio)
    thr = _pct_1dp(target_hots_ratio)
    _set_cell_text(r_target[5], (tlr + "%") if tlr else "", align_center=True, bold=True, font_color_hex="FFFFFF")
    _shade_cell(r_target[5], "2a6b8a")
    _set_cell_text(r_target[6], (thr + "%") if thr else "", align_center=True, bold=True, font_color_hex="FFFFFF")
    _shade_cell(r_target[6], "a63d3d")

    placeholder_para = matches[0]
    placeholder_para._p.addnext(table._tbl)
    placeholder_para._p.getparent().remove(placeholder_para._p)


def build_tos_docx_context(req: ExamModerationRequest) -> tuple[dict[str, str], dict[str, bytes]]:
    preview = req.tos_snapshot or {}
    prep_desig, prep_name = _designation_and_name(req.owner, "Course coordinator")
    mod_desig, mod_name = _designation_and_name(req.moderator, "Course moderator")
    pc_desig, pc_name = _designation_and_name(req.program_coordinator, "Program coordinator")

    # Some ToS templates reuse placeholders from the Step 5 header / Moderation Form export.
    # Provide compatible keys so templates don't leak raw {{ placeholders }}.
    dept = ""
    if getattr(req, "source_course_id", None):
        try:
            dept = (req.source_course.department or "").strip()
        except Exception:
            dept = ""
    if not dept:
        code = (req.course_code or "").strip()
        if code:
            try:
                from apps.catalog.models import Course

                dept = (
                    Course.objects.filter(code=code)
                    .values_list("department", flat=True)
                    .first()
                    or ""
                ).strip()
            except Exception:
                dept = ""

    text: dict[str, str] = {
        "branch": creator_branch_display(req),
        "semester": (req.semester or "").strip(),
        "semester_step5": (req.semester or "").strip(),
        "academic_year": (req.academic_year or "").strip(),
        "department": dept,
        "section": (req.unit or "").strip(),
        "course_code": (req.course_code or "").strip(),
        "course_title": (req.course_title or "").strip(),
        "nature_of_course": (req.nature_of_course or "").strip(),
        "level": (req.level or "").strip(),
        "template_used_for": (req.template_used_for or "").strip(),
        "exam_marks": _exam_marks(req),
        "date_of_examination": _fmt_date(getattr(req, "date_of_examination", None)),
        "tos_table_block": _tos_table_block(req),
        "prepared_by_designation": prep_desig,
        "prepared_by_name": prep_name,
        "moderated_by_designation": mod_desig,
        "moderated_by_name": mod_name,
        "approved_by_designation": pc_desig,
        "approved_by_name": pc_name,
        "tos_pc_signed_at": _fmt_date(req.tos_pc_signed_at),
    }
    # Optional: include totals in separate placeholders if needed later
    cs = preview.get("cognitiveSummary") if isinstance(preview, dict) else None
    if cs:
        text["tos_total_marks"] = str(cs.get("totalMarks", "") or "")
        text["tos_lots_marks"] = str(cs.get("lotsMarks", "") or "")
        text["tos_hots_marks"] = str(cs.get("hotsMarks", "") or "")
        text["tos_lots_ratio"] = str(cs.get("lotsRatio", "") or "")
        text["tos_hots_ratio"] = str(cs.get("hotsRatio", "") or "")

    text.update(build_exam_moderation_footer_context(req, report_code="TOS"))

    images: dict[str, bytes] = {}
    prep = _read_artifact_bytes(req.tos_prepared_by_signature)
    if prep:
        images["sig_tos_prepared_by"] = prep
    mod = _read_artifact_bytes(req.tos_moderated_by_signature)
    if mod:
        images["sig_tos_moderated_by"] = mod
    pc = _read_artifact_bytes(req.tos_approved_by_pc_signature)
    if pc:
        images["sig_tos_approved_by"] = pc
    return text, images


def generate_tos_docx_bytes(req: ExamModerationRequest) -> bytes:
    path = get_template_path(
        settings.EXAM_MODERATION_TOS_DOCX_TEMPLATE_PATH,
        settings.BASE_DIR,
    )
    if not path.exists():
        raise FileNotFoundError(str(path))
    text, images = build_tos_docx_context(req)

    from docx import Document

    doc = Document(str(path))
    replace_placeholders_in_document(doc, text, images)
    # Prefer {{ tos_table }} (real table). Fall back to {{ tos_table_block }} for older templates.
    _insert_tos_table_at_placeholder(doc, req, placeholder_key="tos_table")
    _insert_tos_table_at_placeholder(doc, req, placeholder_key="tos_table_block")

    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()

