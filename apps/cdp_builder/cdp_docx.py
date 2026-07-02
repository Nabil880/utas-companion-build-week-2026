"""
Generate a CDP Word document from the approved template.
The template (e.g. DBMS CDP Sem 68 (2).docx) is filled by cell mapping so the output
matches the template exactly (same tables, header/logo unchanged).
No placeholders; no fallback if template is missing.
"""

import io
from pathlib import Path

from django.conf import settings

from .docx_template_engine import (
    fill_docx_by_cell_map,
    get_template_path,
    replace_placeholders_in_document,
    _load_document_from_bytes,
    _set_cell_text,
    _set_cell_image,
    _set_paragraph_content_with_line_breaks,
)


# Max indices for list-style context keys (faculty_1_name, objective_1, etc.)
MAX_FACULTY = 5
MAX_OBJECTIVES = 15
MAX_CLOS = 15
MAX_WEEKLY_THEORY = 20
MAX_WEEKLY_PRACTICAL = 20
MAX_ASSESSMENTS_THEORY = 10
MAX_ASSESSMENTS_PRACTICAL = 10
# Prepared-by table + signoffs: slot 1 = owner; slots 2..N = additional signers (large cap for Word export).
MAX_PREPARED_BY = 100


def _parse_weightage_percent_int(val):
    """Parse weightage for row totals: accepts 20, '20', '20%', ' 20 % ', 20.5, etc."""
    if val is None:
        return 0
    if isinstance(val, bool):
        return 0
    if isinstance(val, (int, float)):
        return int(round(float(val)))
    s = str(val).strip()
    if not s:
        return 0
    s = s.rstrip("%").strip()
    try:
        return int(round(float(s)))
    except ValueError:
        return 0


# Cell mapping for CDP template: (table_ix, row_ix, cell_ix, context_key or ("image", key)).
# Optional 5th element = label for "Label: value" output.
#
# Per-faculty layout: For each faculty there should be a whole new Faculty Details table (Name, Room No.,
# Office Hours, Contact for Academic Inquiries) and next to it their Schedule of Course Lectures table.
# So template order can be: ... course info, then [Faculty 1 details table] [Faculty 1 schedule table],
# [Faculty 2 details table] [Faculty 2 schedule table], ... then course description, etc.
# When your template has those tables, run inspect_cdp_docx to get their table_ix, then add mappings
# e.g. (T_fac1, row, 0, "faculty_1_name"), (T_sched1, 1, 1, "schedule_1_section"), (T_fac2, row, 0, "faculty_2_name"), ...
# Context already has faculty_1_name, faculty_1_room_no, faculty_1_office_hours, faculty_1_email, schedule_1_*, schedule_2_*, schedule_3_*.
CDP_TEMPLATE_CELL_MAP = [
    # Table 1 – Course information (labels + checkboxes for semester & course type)
    (1, 0, 0, "course_code", "Course Code"),
    (1, 0, 1, "credit_hours", "Credit hours"),
    (1, 0, 3, "academic_year", "Academic Year"),
    (1, 0, 4, "course_level", "Course  Level"),
    (1, 1, 0, "course_title", "Course Title"),
    (1, 1, 2, "contact_hours_theory", "Theory (hr/week)"),
    (1, 1, 3, "semester_display"),  # full block with ☒/☐
    (1, 1, 4, "passing_grade", "Passing Grade"),
    (1, 2, 2, "contact_hours_practical", "Practical (hr/week)"),
    (1, 2, 3, "semester_display"),  # same semester in both rows (merged cell: only write once; if separate, both get value)
    (1, 3, 0, "prerequisites", "Course Pre-requisite(s)/ Co-requisite(s)"),
    (1, 3, 1, "course_type_display"),  # label + checkboxes (template has placeholder in 1,2,3,4; fill all so one shows)
    (1, 3, 2, "course_type_display"),
    (1, 3, 3, "course_type_display"),
    (1, 3, 4, "course_type_display"),
    # Table 2 & 3 – Faculty Details + Schedule of Course Lectures: use {{ faculty_and_schedule_block }} in template; generated per faculty
    # Table 4 – Course description: use {{ course_description_block }} in template (2x1 table: title + content)
    # Table 5 – Course objectives & CLOs: filled via {{ objectives_clos_block }} placeholder (2x2 table)
    # Table 7 – Weekly distribution (theory): filled via {{ weekly_theory_block }} placeholder
    # Table 8 – Weekly distribution (practical): filled via {{ weekly_practical_block }} placeholder
    # Table 9 – References
    (9, 1, 1, "references_textbooks"),
    (9, 2, 1, "references_books"),
    (9, 3, 1, "references_web"),
    (9, 4, 1, "references_software"),
    (9, 5, 1, "references_hardware"),
    # Table 10 – Assessment plan: filled via {{ assessment_plan_block }} placeholder (dynamic rows)
    # Table 11 – Prepared & agreed by: filled via {{ prepared_by_block }} placeholder (dynamic rows)
    # Table 12 – Approved by: filled via {{ approved_by_block }} placeholder
]


def _build_cdp_context_and_images(doc):
    """Build context dict (field -> text) and images dict (key -> bytes) from CDPDocument."""
    from .cdp_data import merge_data_with_doc

    if doc.data is None:
        doc.data = {}
    merge_data_with_doc(doc)
    data = doc.data

    def _s(v):
        return "" if v is None else str(v).strip()

    context = {
        "course_code": _s(doc.course_code),
        "course_title": _s(doc.course_title),
        "semester": _s(doc.semester),
        "academic_year": _s(doc.academic_year),
        "revision": _s(doc.revision),
        "status": "Approved",
        "credit_hours": _s(data.get("credit_hours")),
        "contact_hours_theory": _s(data.get("contact_hours_theory")),
        "contact_hours_practical": _s(data.get("contact_hours_practical")),
        "contact_hours_total": _s(data.get("contact_hours_total")),
        "passing_grade": _s(data.get("passing_grade")),
        "prerequisites": _s(data.get("prerequisites")),
        "semester_term": _s(data.get("semester_term")),
        "course_level": _s(data.get("course_level")),
        "course_description": _s(data.get("course_description")) or "—",
        "date_of_submission": _s(data.get("date_of_submission")),
        "references_textbooks": _s(data.get("references_textbooks")) or "—",
        "references_books": _s(data.get("references_books")) or "—",
        "references_web": _s(data.get("references_web")) or "—",
        "references_software": _s(data.get("references_software")) or "—",
        "references_hardware": _s(data.get("references_hardware")) or "—",
    }

    # Semester with checkboxes: ☒ for selected, ☐ for others.
    # doc.semester may still be the legacy creation-date string; prefer data.semester_term (Fall/Spring/Summer).
    def _resolve_semester_for_docx():
        term_norm = {
            "fall": "fall",
            "spring": "spring",
            "summer": "summer",
            "s1": "fall",
            "s2": "spring",
            "s3": "summer",
        }

        def from_string(v):
            if not v:
                return ""
            low = v.strip().lower()
            if low in term_norm:
                return term_norm[low]
            first = low.split()[0] if low else ""
            if first in term_norm:
                return term_norm[first]
            return ""

        st = from_string(_s(data.get("semester_term")))
        if st:
            return st
        st = from_string(_s(doc.semester))
        if st:
            return st
        raw = _s(doc.semester).strip()
        if raw in ("S1", "S2", "S3"):
            return {"S1": "fall", "S2": "spring", "S3": "summer"}[raw]
        return ""

    sem = _resolve_semester_for_docx()
    _fall = "☒" if sem == "fall" else "☐"
    _spring = "☒" if sem == "spring" else "☐"
    _summer = "☒" if sem == "summer" else "☐"
    context["semester_display"] = f"Semester:  {_fall} Fall\n                  {_spring} Spring \n                  {_summer} Summer"

    # Course type: label + checkboxes, 2 options per line
    from .course_roster import COURSE_TYPE_OPTIONS
    selected_types = [x.strip() for x in (data.get("course_type") or []) if x and isinstance(x, str)]
    course_type_lines = ["Course Type: (Tick all that applies)"]
    opts_formatted = [f"{'☒' if opt in selected_types else '☐'}  {opt}" for opt in COURSE_TYPE_OPTIONS]
    for i in range(0, len(opts_formatted), 2):
        pair = opts_formatted[i : i + 2]
        course_type_lines.append("      ".join(pair))  # fixed spacing so second option aligns
    context["course_type_block"] = "\n".join(course_type_lines)
    context["course_type_display"] = context["course_type_block"]  # same value for cell map (1,3,1)
    context["_clear"] = ""  # map cells to this to clear template content (no duplicate blocks)

    faculty = data.get("faculty") or []
    for i in range(1, MAX_FACULTY + 1):
        f = faculty[i - 1] if i <= len(faculty) else {}
        context[f"faculty_{i}_name"] = _s(f.get("name"))
        context[f"faculty_{i}_email"] = _s(f.get("email"))
        context[f"faculty_{i}_room_no"] = _s(f.get("room_no"))
        ext = _s(f.get("office_extension"))
        context[f"faculty_{i}_office_extension"] = ext
        context[f"faculty_{i}_office_extension_display"] = f"Office Telephone/Extension: {ext}" if ext else ""
        context[f"faculty_{i}_office_hours"] = _s(f.get("office_hours"))
        em = context[f"faculty_{i}_email"]
        context[f"faculty_{i}_email_display"] = f"Email Address: {em}" if em else ""

    objectives = data.get("course_objectives") or []
    for i in range(1, MAX_OBJECTIVES + 1):
        context[f"objective_{i}"] = objectives[i - 1] if i <= len(objectives) else ""

    clos = data.get("clos") or []
    for i in range(1, MAX_CLOS + 1):
        context[f"clo_{i}"] = clos[i - 1] if i <= len(clos) else ""

    for prefix, key, fields in [
        ("theory", "weekly_theory", ("topic", "contact_hours", "week_no", "clos_covered", "gas_covered", "methods", "assessment_methods")),
        ("practical", "weekly_practical", ("topic", "contact_hours", "week_no", "clos_covered", "gas_covered", "methods", "assessment_methods")),
    ]:
        rows = data.get(key) or []
        for i in range(1, (MAX_WEEKLY_THEORY if "theory" in key else MAX_WEEKLY_PRACTICAL) + 1):
            row = rows[i - 1] if i <= len(rows) else {}
            for f in fields:
                context[f"weekly_{prefix}_{i}_{f}"] = _s(row.get(f))

    # Block text for template cells that hold all objectives/CLOs in one cell
    context["objectives_block"] = "\n".join(f"{i}. {o}" for i, o in enumerate(objectives, 1)) if objectives else ""
    context["clos_block"] = "\n".join(f"{i}. {c}" for i, c in enumerate(clos, 1)) if clos else ""

    # Schedule: per-faculty first schedule slot (for templates with one Schedule table per faculty)
    for i in range(1, MAX_FACULTY + 1):
        schedule_row = {}
        if i <= len(faculty) and faculty[i - 1].get("schedule"):
            sched = faculty[i - 1]["schedule"]
            schedule_row = sched[0] if isinstance(sched, list) and sched else {}
        for key in ("section", "days", "time", "location", "tutorial_hours"):
            context[f"schedule_{i}_{key}"] = _s(schedule_row.get(key))

    for prefix, key in [("theory", "assessments_theory"), ("practical", "assessments_practical")]:
        rows = data.get(key) or []
        max_n = MAX_ASSESSMENTS_THEORY if "theory" in key else MAX_ASSESSMENTS_PRACTICAL
        for i in range(1, max_n + 1):
            row = rows[i - 1] if i <= len(rows) else {}
            context[f"assessment_{prefix}_{i}_component"] = _s(row.get("component"))
            context[f"assessment_{prefix}_{i}_weightage_percent"] = _s(row.get("weightage_percent"))
            context[f"assessment_{prefix}_{i}_clos_covered"] = _s(row.get("clos_covered"))

    from apps.accounts.models import StaffProfile

    prepared_by_extra = data.get("prepared_by") or []
    # prepared_1 = document owner (preparer); prepared_2.. = additional signers from data
    owner = doc.owner
    try:
        osp = StaffProfile.objects.get(user_id=owner.id)
        owner_name = _s(osp.name) or _s(owner.get_full_name()) or _s(owner.username)
        owner_branch = _s(osp.branch)
    except StaffProfile.DoesNotExist:
        owner_name = _s(owner.get_full_name()) or _s(owner.username)
        owner_branch = ""

    context["prepared_1_staff_name"] = owner_name
    context["prepared_1_branch"] = owner_branch

    for j in range(2, MAX_PREPARED_BY + 1):
        row = prepared_by_extra[j - 2] if j - 2 < len(prepared_by_extra) else {}
        context[f"prepared_{j}_staff_name"] = _s(row.get("staff_name"))
        context[f"prepared_{j}_branch"] = _s(row.get("branch"))

    # Dynamic "Prepared & Agreed by" block for placeholder {{ prepared_by_block }} (tab-separated table text)
    prepared_lines = ["S. No.\tFaculty Name\tBranch\tSignature"]
    so1 = doc.signoffs.filter(signoff_key="PREPARED_BY_1").select_related("signature_artifact").first()
    has1 = so1 and getattr(so1, "signature_artifact", None) and so1.signature_artifact and so1.signature_artifact.file
    prepared_lines.append(f"1.\t{owner_name}\t{owner_branch}\t{'[Signed]' if has1 else ''}")
    for idx, row in enumerate(prepared_by_extra, start=2):
        if idx > MAX_PREPARED_BY:
            break
        name = _s(row.get("staff_name"))
        branch = _s(row.get("branch"))
        signoff = doc.signoffs.filter(signoff_key=f"PREPARED_BY_{idx}").select_related("signature_artifact").first()
        has_sig = signoff and getattr(signoff, "signature_artifact", None) and signoff.signature_artifact and signoff.signature_artifact.file
        sig = "[Signed]" if has_sig else ""
        prepared_lines.append(f"{idx}.\t{name}\t{branch}\t{sig}")
    context["prepared_by_block"] = "\n".join(prepared_lines)

    pc_signoff = doc.signoffs.filter(signoff_key="PROGRAM_COORDINATOR_APPROVAL").select_related(
        "signed_by", "signed_by__staff_profile__role", "signature_artifact"
    ).first()
    context["approved_by_name"] = (
        (pc_signoff.signed_by.get_full_name() or pc_signoff.signed_by.username) if pc_signoff and pc_signoff.signed_by else ""
    )
    # Designation (role) from approver's StaffProfile, e.g. "Program Coordinator"
    profile = getattr(pc_signoff.signed_by, "staff_profile", None) if pc_signoff and pc_signoff.signed_by else None
    context["approved_by_designation"] = (profile.role.name if profile and getattr(profile, "role", None) else "") or "Program Coordinator (if applicable)"
    # Date when the CDP was approved (PC signed)
    if pc_signoff and getattr(pc_signoff, "signed_at", None):
        from django.utils import timezone
        dt = timezone.localtime(pc_signoff.signed_at)
        context["approved_by_date"] = dt.strftime("%d-%m-%Y")
    else:
        context["approved_by_date"] = ""

    images = {}
    for i in range(1, MAX_PREPARED_BY + 1):
        signoff = doc.signoffs.filter(signoff_key=f"PREPARED_BY_{i}").select_related("signature_artifact").first()
        if signoff and getattr(signoff, "signature_artifact", None) and signoff.signature_artifact and signoff.signature_artifact.file:
            try:
                signoff.signature_artifact.file.open("rb")
                images[f"signature_prepared_{i}"] = signoff.signature_artifact.file.read()
            except Exception:
                pass
            finally:
                try:
                    signoff.signature_artifact.file.close()
                except Exception:
                    pass
    if pc_signoff and getattr(pc_signoff, "signature_artifact", None) and pc_signoff.signature_artifact and pc_signoff.signature_artifact.file:
        try:
            pc_signoff.signature_artifact.file.open("rb")
            images["signature_approval"] = pc_signoff.signature_artifact.file.read()
        except Exception:
            pass
        finally:
            try:
                pc_signoff.signature_artifact.file.close()
            except Exception:
                pass

    return context, images


PREPARED_BY_PLACEHOLDER = "{{ prepared_by_block }}"
ASSESSMENT_PLAN_PLACEHOLDER = "{{ assessment_plan_block }}"
APPROVED_BY_PLACEHOLDER = "{{ approved_by_block }}"
FACULTY_SCHEDULE_PLACEHOLDER = "{{ faculty_and_schedule_block }}"
COURSE_DESCRIPTION_PLACEHOLDER = "{{ course_description_block }}"
WEEKLY_THEORY_PLACEHOLDER = "{{ weekly_theory_block }}"
OBJECTIVES_CLOS_PLACEHOLDER = "{{ objectives_clos_block }}"
WEEKLY_PRACTICAL_PLACEHOLDER = "{{ weekly_practical_block }}"

# Weekly theory/practical tables (same headers and column widths): 7 columns with relative widths (widest=Topics, Methods; thinnest=Contact, Week, CLOs, GAs; medium=Assessment)
# Header text will wrap to fit column widths.
WEEKLY_THEORY_HEADERS = [
    "Topics to be covered",
    "Contact Hours",
    "Time plan (Week no.)",
    "Coverage of Learning Outcomes",
    "Coverage of Graduate Attributes",
    "Methods for coverage of Outcomes",
    "Assessment Method(s) Activities",
]
# Column width proportions: Topics wide; Contact/Week thin; CLOs & GAs +15% then +10% each; Methods reduced by that amount; Assessment medium.
# Scaled to sum to WEEKLY_THEORY_TABLE_WIDTH_INCHES so the table uses full page content width.
# Index: 0 Topics, 1 Contact, 2 Time plan, 3 CLOs, 4 GAs, 5 Methods, 6 Assessment
WEEKLY_THEORY_COLUMN_WIDTHS_INCHES = (1.9, 0.41, 0.41, 0.519, 0.519, 1.433, 0.9)
# Full content width (e.g. letter 8.5" minus margins); table is scaled to this to avoid excessive wrapping.
WEEKLY_THEORY_TABLE_WIDTH_INCHES = 6.5


def _paragraph_text(paragraph):
    """Full text of a paragraph from all runs (handles placeholder split across runs)."""
    return "".join(r.text or "" for r in paragraph.runs)


def _cell_text(cell):
    """Full text of a cell from all paragraphs and runs (handles placeholder split across runs)."""
    parts = []
    for para in cell.paragraphs:
        for run in para.runs:
            if run.text:
                parts.append(run.text)
    return "".join(parts)


def _fill_course_type_block(word_doc, context):
    """Find the cell containing {{ course_type_block }}, clear it, set first paragraph to label + checkboxes (with line breaks)."""
    value = (context.get("course_type_block") or "Course Type: (Tick all that applies)").strip() or "Course Type: (Tick all that applies)"
    # Find by cell so we target the right cell (match even with extra spaces in placeholder)
    def cell_has_course_type_placeholder(c):
        t = _cell_text(c)
        return "course_type_block" in t and "{{" in t and "}}" in t
    for table in word_doc.tables:
        for row in table.rows:
            for cell in row.cells:
                if not cell_has_course_type_placeholder(cell):
                    continue
                # Clear every paragraph in this cell so only our content remains
                for para in cell.paragraphs:
                    for child in list(para._p):
                        para._p.remove(child)
                # Set first paragraph with line breaks
                if cell.paragraphs:
                    _set_paragraph_content_with_line_breaks(cell.paragraphs[0], value)
                return
    # Fallback: find by paragraph (e.g. in body)
    para, _ = _find_paragraph_by_placeholder(word_doc, "{{ course_type_block }}")
    if para is not None:
        _set_paragraph_content_with_line_breaks(para, value)


def _iter_cell_paragraphs_deep(cell):
    """Paragraphs in a table cell, including nested tables (Word often nests placeholders here)."""
    for p in cell.paragraphs:
        yield p
    for table in cell.tables:
        for row in table.rows:
            for c in row.cells:
                yield from _iter_cell_paragraphs_deep(c)


def _iter_all_body_paragraphs(doc):
    """Every body paragraph: top-level plus all table cells, recursively."""
    for para in doc.paragraphs:
        yield para
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                yield from _iter_cell_paragraphs_deep(cell)


def _find_paragraph_by_placeholder(doc, placeholder_text):
    """Find paragraph containing placeholder_text. Return (paragraph, parent_elm) or (None, None)."""
    for para in _iter_all_body_paragraphs(doc):
        if placeholder_text in _paragraph_text(para):
            parent = para._p.getparent()
            if parent is not None:
                return para, parent
    return None, None


def _find_prepared_by_paragraph(doc):
    """Find paragraph containing the prepared_by_block placeholder."""
    return _find_paragraph_by_placeholder(doc, PREPARED_BY_PLACEHOLDER)


def _find_prepared_by_table(doc):
    """Return (table, row_ix, cell_ix) for the cell containing the placeholder, or (None, None, None)."""
    for table in doc.tables:
        for ri, row in enumerate(table.rows):
            for ci, cell in enumerate(row.cells):
                if PREPARED_BY_PLACEHOLDER in _cell_text(cell):
                    return table, ri, ci
    return None, None, None


# Nested Faculty/Schedule tables: use slightly less than 100% width so the right border is visible (not clipped by cell edge).
NESTED_TABLE_WIDTH_PCT = 96

def _set_nested_table_width_pct(tbl, pct=None):
    """Set table preferred width to pct% of container (e.g. 96) so right border is visible. Creates tblW if missing."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    if pct is None:
        pct = NESTED_TABLE_WIDTH_PCT
    tbl_elm = tbl._tbl
    tblPr = getattr(tbl_elm, "tblPr", None)
    if tblPr is None:
        tblPr = OxmlElement("w:tblPr")
        tbl_elm.insert(0, tblPr)
    tblW = tblPr.find(qn("w:tblW"))
    if tblW is None:
        tblW = OxmlElement("w:tblW")
        tblPr.append(tblW)
    tblW.set(qn("w:type"), "pct")
    tblW.set(qn("w:w"), str(int(pct * 50)))  # 100% = 5000 (fiftieths of a percent)


def _set_table_borders_none(tbl):
    """Remove table borders (e.g. for wrapper tables that only contain nested tables)."""
    from docx.oxml.ns import qn
    tblPr = tbl._tbl.tblPr
    if tblPr is not None:
        for el in list(tblPr.findall(qn("w:tblBorders"))):
            tblPr.remove(el)


def _set_right_border_on_rightmost_cells(tbl, sz=12, color="000000"):
    """Set explicit right border on each cell in the rightmost column so the table outline shows (nested tables often miss the right edge)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    for row in tbl.rows:
        cells = row.cells
        if not cells:
            continue
        right_cell = cells[-1]
        tcPr = right_cell._tc.get_or_add_tcPr()
        tcBorders = tcPr.find(qn("w:tcBorders"))
        if tcBorders is None:
            tcBorders = OxmlElement("w:tcBorders")
            tcPr.append(tcBorders)
        for el in list(tcBorders.findall(qn("w:right"))):
            tcBorders.remove(el)
        b = OxmlElement("w:right")
        b.set(qn("w:val"), "single")
        b.set(qn("w:sz"), str(sz))
        b.set(qn("w:color"), color)
        tcBorders.append(b)


def _set_table_borders(tbl, sz=4, outer_sz=12, color="000000"):
    """Set table borders: outer edges (top, left, bottom, right) use outer_sz; inner grid uses sz (1/8 pt)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tblPr = tbl._tbl.tblPr
    for el in list(tblPr.findall(qn("w:tblBorders"))):
        tblPr.remove(el)
    borders = OxmlElement("w:tblBorders")
    outer_edges = ("top", "left", "bottom", "right")
    inner_edges = ("insideH", "insideV")
    for edge in outer_edges:
        b = OxmlElement("w:" + edge)
        b.set(qn("w:val"), "single")
        b.set(qn("w:sz"), str(outer_sz))
        b.set(qn("w:color"), color)
        borders.append(b)
    for edge in inner_edges:
        b = OxmlElement("w:" + edge)
        b.set(qn("w:val"), "single")
        b.set(qn("w:sz"), str(sz))
        b.set(qn("w:color"), color)
        borders.append(b)
    tblPr.append(borders)


def _set_cell_shading(cell, fill_hex):
    """Set cell background fill (fill_hex = 6-char hex without #, e.g. 'DDD9C3')."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tcPr = cell._tc.get_or_add_tcPr()
    for el in list(tcPr.findall(qn("w:shd"))):
        tcPr.remove(el)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill_hex.upper().lstrip("#"))
    tcPr.append(shd)


def _format_prepared_by_table(tbl):
    """Apply borders to the whole table; merge title row into one cell and set its shading + bold."""
    if not tbl.rows:
        return
    first_row = tbl.rows[0]
    # Merge first row's 4 cells into 1 by merging underlying tc elements (row.cells
    # yields the same Cell multiple times for grid_span, so we must use tc_lst)
    tr = first_row._tr
    while len(tr.tc_lst) > 1:
        tr.tc_lst[0].merge(tr.tc_lst[1])
    if first_row.cells:
        try:
            _set_cell_shading(first_row.cells[0], "DDD9C3")
        except Exception:
            pass
    try:
        _set_table_borders(tbl)
    except Exception:
        pass


def _s_faculty(v):
    """Safe string for faculty/schedule values."""
    return "" if v is None else str(v).strip()


def _format_faculty_details_table(tbl):
    """Merge title row into one cell, apply shading and borders (same as other title tables). Set width to <100% so right border shows."""
    if not tbl.rows:
        return
    first_row = tbl.rows[0]
    tr = first_row._tr
    while len(tr.tc_lst) > 1:
        tr.tc_lst[0].merge(tr.tc_lst[1])
    if first_row.cells:
        try:
            _set_cell_shading(first_row.cells[0], "DDD9C3")
        except Exception:
            pass
    try:
        _set_nested_table_width_pct(tbl)
        _set_table_borders(tbl)
        _set_right_border_on_rightmost_cells(tbl)
    except Exception:
        pass


def _fill_faculty_details_table_inner(tbl, faculty_dict):
    """Fill a single Faculty Details table: 5 rows x 2 cols. Row 0 = title (merged), rows 1-4 = Name, Room No., Office Hours, Contact (Office Tel + Email)."""
    rows = tbl.rows
    if len(rows) < 5:
        return
    _set_cell_text(rows[0].cells[0], "Faculty Details", force_bold=True)
    name = _s_faculty(faculty_dict.get("name"))
    room = _s_faculty(faculty_dict.get("room_no"))
    hours = _s_faculty(faculty_dict.get("office_hours"))
    ext = _s_faculty(faculty_dict.get("office_extension"))
    email = _s_faculty(faculty_dict.get("email"))
    contact_lines = []
    if ext:
        contact_lines.append(f"Office Telephone/Extension: {ext}")
    if email:
        contact_lines.append(f"Email Address: {email}")
    contact_val = "\n".join(contact_lines) if contact_lines else ""
    _set_cell_text(rows[1].cells[0], "Name", force_bold=True)
    _set_cell_text(rows[1].cells[1], name, preserve_bold=False)
    _set_cell_text(rows[2].cells[0], "Room No.", force_bold=True)
    _set_cell_text(rows[2].cells[1], room, preserve_bold=False)
    _set_cell_text(rows[3].cells[0], "Office Hours", force_bold=True)
    _set_cell_text(rows[3].cells[1], hours, preserve_bold=False)
    _set_cell_text(rows[4].cells[0], "Contact for Academic Inquiries", force_bold=True)
    _set_cell_text(rows[4].cells[1], contact_val, preserve_bold=False)
    _format_faculty_details_table(tbl)


def _format_schedule_table(tbl):
    """Merge title row into one cell, apply borders. Set width to <100% so right border shows."""
    if not tbl.rows:
        return
    first_row = tbl.rows[0]
    tr = first_row._tr
    while len(tr.tc_lst) > 1:
        tr.tc_lst[0].merge(tr.tc_lst[1])
    if first_row.cells:
        try:
            _set_cell_shading(first_row.cells[0], "DDD9C3")
        except Exception:
            pass
    try:
        _set_nested_table_width_pct(tbl)
        _set_table_borders(tbl)
        _set_right_border_on_rightmost_cells(tbl)
    except Exception:
        pass


def _fill_schedule_table_inner(tbl, schedule_rows):
    """Fill Schedule of Course Lectures table: title row (merged), header row Section|Day(s)|Time|Location|Tutorial Hours, then data rows."""
    rows = tbl.rows
    if len(rows) < 2:
        return
    _set_cell_text(rows[0].cells[0], "Schedule of Course Lectures", force_bold=True)
    header_row = rows[1]
    headers = ["Section", "Day(s)", "Time", "Location", "Tutorial Hours"]
    for c, h in enumerate(headers):
        if c < len(header_row.cells):
            _set_cell_text(header_row.cells[c], h, force_bold=True)
    for ri, row_data in enumerate(schedule_rows):
        row_ix = 2 + ri
        if row_ix >= len(rows):
            break
        r = rows[row_ix]
        cells = r.cells
        if len(cells) < 5:
            continue
        _set_cell_text(cells[0], _s_faculty(row_data.get("section")), preserve_bold=False)
        _set_cell_text(cells[1], _s_faculty(row_data.get("days")), preserve_bold=False)
        _set_cell_text(cells[2], _s_faculty(row_data.get("time")), preserve_bold=False)
        _set_cell_text(cells[3], _s_faculty(row_data.get("location")), preserve_bold=False)
        _set_cell_text(cells[4], _s_faculty(row_data.get("tutorial_hours")), preserve_bold=False)
    _format_schedule_table(tbl)


# Side-by-side layout: each faculty gets one wrapper table (1 row x 2 cols). Left cell = Faculty Details, right cell = Schedule. Column widths so first table ends ~half page with margin.
FACULTY_SCHEDULE_WRAPPER_COL_WIDTH_INCHES = (3.15, 3.15)  # left (Faculty Details), right (Schedule); ~0.2" gap between
FACULTY_SCHEDULE_CELL_MARGIN_TWIPS = 72  # ~0.05" margin between the two tables (in twentieths of a point)


def _set_cell_margin(cell, right_twips=None, left_twips=None):
    """Set cell margin (right and/or left) in twips (1/20 of a point)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tcPr = cell._tc.get_or_add_tcPr()
    for el in list(tcPr.findall(qn("w:tcMar"))):
        tcPr.remove(el)
    tcMar = OxmlElement("w:tcMar")
    if right_twips is not None:
        m = OxmlElement("w:right")
        m.set(qn("w:w"), str(right_twips))
        m.set(qn("w:type"), "dxa")
        tcMar.append(m)
    if left_twips is not None:
        m = OxmlElement("w:left")
        m.set(qn("w:w"), str(left_twips))
        m.set(qn("w:type"), "dxa")
        tcMar.append(m)
    if len(tcMar) > 0:
        tcPr.append(tcMar)


def _fill_faculty_and_schedule_block(word_doc, cdp_document):
    """
    Find {{ faculty_and_schedule_block }} and replace with one wrapper table per faculty.
    Each wrapper is 1 row x 2 cols: left cell = Faculty Details table, right cell = Schedule table (side by side).
    """
    from docx.oxml.ns import qn
    from docx.oxml.table import CT_Tbl
    from docx.table import Table
    from docx.shared import Inches

    para, parent_elm = _find_paragraph_by_placeholder(word_doc, FACULTY_SCHEDULE_PLACEHOLDER)
    if para is None or parent_elm is None:
        return

    data = (cdp_document.data or {})
    faculty_list = data.get("faculty") or []
    if not faculty_list:
        faculty_list = [{}]

    width = getattr(word_doc, "_block_width", None) or Inches(6.5)
    body_elm = word_doc._element.body
    # One wrapper table (1 row, 2 cols) per faculty so Faculty Details and Schedule sit side by side
    wrapper_elements = []
    for _ in faculty_list:
        wrapper_elm = CT_Tbl.new_tbl(1, 2, width)
        wrapper_elements.append(wrapper_elm)

    if parent_elm.tag == qn("w:body") or parent_elm == body_elm:
        idx = list(parent_elm).index(para._p)
        for i, wrapper_elm in enumerate(wrapper_elements):
            parent_elm.insert(idx + i, wrapper_elm)
        parent_elm.remove(para._p)
        # Fill each wrapper: set column widths, add nested tables in the two cells, add cell margins
        margin = FACULTY_SCHEDULE_CELL_MARGIN_TWIPS
        for i, wrapper_elm in enumerate(wrapper_elements):
            wrapper_table = Table(wrapper_elm, word_doc._body)
            wrapper_table.autofit = False
            _set_table_borders_none(wrapper_table)
            _set_table_column_widths(wrapper_table, list(FACULTY_SCHEDULE_WRAPPER_COL_WIDTH_INCHES))
            cell0 = wrapper_table.rows[0].cells[0]
            cell1 = wrapper_table.rows[0].cells[1]
            _set_cell_margin(cell0, right_twips=margin)
            _set_cell_margin(cell1, left_twips=margin)
            f = faculty_list[i] if isinstance(faculty_list[i], dict) else {}
            schedule_rows = f.get("schedule") or []
            if not isinstance(schedule_rows, list):
                schedule_rows = []
            schedule_rows = schedule_rows[:20]
            nested_fac = cell0.add_table(5, 2)
            _fill_faculty_details_table_inner(nested_fac, f)
            sched_rows = 2 + max(1, len(schedule_rows))
            nested_sched = cell1.add_table(sched_rows, 5)
            _fill_schedule_table_inner(nested_sched, schedule_rows if schedule_rows else [{}])
        return

    if parent_elm.tag == qn("w:tc"):
        for table in word_doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell._tc is parent_elm:
                        tc = cell._tc
                        for child in list(tc):
                            tc.remove(child)
                        # Nested: one wrapper (1x2) per faculty, each cell has Faculty Details + Schedule
                        for i, faculty_dict in enumerate(faculty_list):
                            f = faculty_dict if isinstance(faculty_dict, dict) else {}
                            schedule_rows = f.get("schedule") or []
                            if not isinstance(schedule_rows, list):
                                schedule_rows = []
                            schedule_rows = schedule_rows[:20]
                            wrapper = cell.add_table(1, 2)
                            wrapper.autofit = False
                            _set_table_borders_none(wrapper)
                            _set_table_column_widths(wrapper, list(FACULTY_SCHEDULE_WRAPPER_COL_WIDTH_INCHES))
                            c0, c1 = wrapper.rows[0].cells[0], wrapper.rows[0].cells[1]
                            _set_cell_margin(c0, right_twips=FACULTY_SCHEDULE_CELL_MARGIN_TWIPS)
                            _set_cell_margin(c1, left_twips=FACULTY_SCHEDULE_CELL_MARGIN_TWIPS)
                            nested_fac = c0.add_table(5, 2)
                            _fill_faculty_details_table_inner(nested_fac, f)
                            sched_rows = 2 + max(1, len(schedule_rows))
                            nested_sched = c1.add_table(sched_rows, 5)
                            _fill_schedule_table_inner(nested_sched, schedule_rows if schedule_rows else [{}])
                        return


def _fill_prepared_by_table_inner(tbl, context, images, staff_count, title_row_ix=0, header_row_ix=1, first_data_row_ix=2):
    """Fill or build a 'Prepared & Agreed by' table: title row (bold), header row (4 cells, bold), data rows, final row 'Date of Submission:' + merged date cell (centered, bold)."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    rows = tbl.rows
    if len(rows) <= header_row_ix:
        return
    header_row = rows[header_row_ix]
    if len(header_row.cells) < 4:
        return
    # Title row (optional): first cell "Prepared & Agreed by:" (bold)
    if title_row_ix < len(rows) and len(rows[title_row_ix].cells) > 0:
        _set_cell_text(rows[title_row_ix].cells[0], "Prepared & Agreed by:", force_bold=True)
    # Header row: S. No., Faculty Name, Branch, Signature (bold)
    headers = ["S. No.", "Faculty Name", "Branch", "Signature"]
    for c in range(4):
        _set_cell_text(header_row.cells[c], headers[c], force_bold=True)
    # Data rows + one final row for Date of Submission
    date_row_ix = first_data_row_ix + staff_count
    while len(rows) <= date_row_ix:
        tbl.add_row()
        rows = tbl.rows
    # Data rows (not bold)
    for i in range(1, staff_count + 1):
        r = rows[first_data_row_ix + i - 1]
        cells = r.cells
        if len(cells) < 4:
            continue
        _set_cell_text(cells[0], "%d." % i, preserve_bold=False)
        _set_cell_text(cells[1], context.get("prepared_%d_staff_name" % i, "") or "", preserve_bold=False)
        _set_cell_text(cells[2], context.get("prepared_%d_branch" % i, "") or "", preserve_bold=False)
        if images.get("signature_prepared_%d" % i):
            _set_cell_image(cells[3], images["signature_prepared_%d" % i])
        else:
            _set_cell_text(cells[3], "", preserve_bold=False)
    # Final row: "Date of Submission:" in first cell; merged cell (3 cols) with date, centered and bold
    date_row = rows[date_row_ix]
    if len(date_row.cells) >= 4:
        _set_cell_text(date_row.cells[0], "Date of Submission:", force_bold=True)
        # Merge last 3 cells first, then set date in the merged cell so content is not lost
        tr = date_row._tr
        while len(tr.tc_lst) > 2:
            tr.tc_lst[1].merge(tr.tc_lst[2])
        # Use submission date from context, or same as Approved by date, or today when generating preview
        date_val = (context.get("date_of_submission") or "").strip()
        if not date_val:
            date_val = (context.get("approved_by_date") or "").strip()
        if not date_val:
            from datetime import date
            date_val = date.today().strftime("%d/%m/%Y")
        merged_cell = date_row.cells[1]
        _set_cell_text(merged_cell, date_val, force_bold=True)
        for para in merged_cell.paragraphs:
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _format_prepared_by_table(tbl)


def _fill_prepared_by_table(doc, context, images):
    """
    Find {{ prepared_by_block }} and replace it with a proper "Prepared & Agreed by" table
    (title row bold, header row 4 cells bold, data rows with signature images).
    Supports: (1) placeholder in a **paragraph** in the document body (e.g. empty line above Approved by)
              -> replace that paragraph with a new table built from scratch;
    (2) placeholder inside a table cell -> fill that table or add a nested table.
    """
    from docx.oxml.ns import qn
    from docx.oxml.table import CT_Tbl
    from docx.table import Table
    from docx.shared import Inches

    staff_count = 0
    for i in range(1, MAX_PREPARED_BY + 1):
        if context.get("prepared_%d_staff_name" % i) or context.get("prepared_%d_branch" % i):
            staff_count += 1
    if staff_count == 0:
        staff_count = 1

    # Prefer: placeholder in a standalone paragraph (e.g. empty line above Approved by table)
    para, parent_elm = _find_prepared_by_paragraph(doc)
    if para is not None and parent_elm is not None:
        body_elm = doc._element.body
        if parent_elm.tag == qn("w:body") or parent_elm == body_elm:
            # Placeholder is in a body paragraph -> replace with table (add {{ start_new_page }} above in template if you want a page break)
            width = getattr(doc, "_block_width", None) or Inches(6)
            tbl_elm = CT_Tbl.new_tbl(3 + staff_count, 4, width)
            idx = list(parent_elm).index(para._p)
            parent_elm.insert(idx, tbl_elm)
            parent_elm.remove(para._p)
            # Wrap so we can use Table API to fill cells
            new_table = Table(tbl_elm, doc._body)
            _fill_prepared_by_table_inner(new_table, context, images, staff_count, title_row_ix=0, header_row_ix=1, first_data_row_ix=2)
            return
        if parent_elm.tag == qn("w:tc"):
            # Placeholder is inside a table cell -> replace cell content with nested table
            for table in doc.tables:
                for row in table.rows:
                    for cell in row.cells:
                        if cell._tc is parent_elm:
                            tc = cell._tc
                            for child in list(tc):
                                tc.remove(child)
                            nested = cell.add_table(3 + staff_count, 4)
                            _fill_prepared_by_table_inner(nested, context, images, staff_count, title_row_ix=0, header_row_ix=1, first_data_row_ix=2)
                            return

    # Fallback: placeholder inside a table cell (found by cell text)
    table, placeholder_row_ix, placeholder_cell_ix = _find_prepared_by_table(doc)
    if table is None:
        return

    row = table.rows[placeholder_row_ix]
    cells = row.cells

    if len(cells) >= 4:
        if placeholder_row_ix >= 2 and len(table.rows) >= 3 and len(table.rows[1].cells) >= 4:
            _fill_prepared_by_table_inner(table, context, images, staff_count, title_row_ix=0, header_row_ix=1, first_data_row_ix=2)
        return
    else:
        cell = cells[0]
        tc = cell._tc
        for child in list(tc):
            tc.remove(child)
        nested = cell.add_table(3 + staff_count, 4)
        _fill_prepared_by_table_inner(nested, context, images, staff_count, title_row_ix=0, header_row_ix=1, first_data_row_ix=2)


def _assessment_plan_row_count(data, *, include_practical: bool = True):
    """Return number of rows for the dynamic Assessment Plan table."""
    theory = data.get("assessments_theory") or []
    practical = data.get("assessments_practical") or [] if include_practical else []
    n_t, n_p = len(theory), len(practical)
    return 1 + 1 + n_t + 1 + n_p + (1 if n_p else 0) + 1  # title + header + theory + total_t + practical + total_p + total_overall


def _fill_assessment_plan_table_inner(tbl, data, *, include_practical: bool = True):
    """Fill the Assessment Plan table: title row (merged, styled), header, theory rows, total theory, practical rows, total practical, total overall."""
    def _s(v):
        return "" if v is None else str(v).strip()

    theory = data.get("assessments_theory") or []
    practical = data.get("assessments_practical") or [] if include_practical else []
    total_theory = sum(_parse_weightage_percent_int(r.get("weightage_percent")) for r in theory)
    total_practical = sum(_parse_weightage_percent_int(r.get("weightage_percent")) for r in practical)

    rows = tbl.rows
    if len(rows) < 2:
        return

    # Row 0: title "Assessment Plan" (will merge and style in _format_assessment_plan_table)
    _set_cell_text(rows[0].cells[0], "Assessment Plan", force_bold=True)

    # Row 1: header
    headers = ["No.", "Assessment Components", "Weightage %", "Learning Outcomes Mapping"]
    for c, h in enumerate(headers):
        if c < len(rows[1].cells):
            _set_cell_text(rows[1].cells[c], h, force_bold=True)

    ri = 2
    # Theory component rows
    for i, row in enumerate(theory):
        if ri >= len(rows):
            break
        r = rows[ri]
        if len(r.cells) >= 4:
            _set_cell_text(r.cells[0], str(i + 1), preserve_bold=False)
            _set_cell_text(r.cells[1], _s(row.get("component")), preserve_bold=False)
            _set_cell_text(r.cells[2], _s(row.get("weightage_percent")), preserve_bold=False)
            _set_cell_text(r.cells[3], _s(row.get("clos_covered")), preserve_bold=False)
        ri += 1

    # Total (theory) row (label and weightage bold)
    if ri >= len(rows):
        return
    r = rows[ri]
    if len(r.cells) >= 4:
        _set_cell_text(r.cells[0], "Total (theory)", force_bold=True)
        _set_cell_text(r.cells[1], "", preserve_bold=False)
        _set_cell_text(r.cells[2], str(total_theory), force_bold=True)
        _set_cell_text(r.cells[3], "", preserve_bold=False)
        if len(r._tr.tc_lst) >= 2:
            r._tr.tc_lst[0].merge(r._tr.tc_lst[1])
    ri += 1

    # Practical component rows
    if include_practical:
        for i, row in enumerate(practical):
            if ri >= len(rows):
                break
            r = rows[ri]
            if len(r.cells) >= 4:
                _set_cell_text(r.cells[0], str(i + 1), preserve_bold=False)
                _set_cell_text(r.cells[1], _s(row.get("component")), preserve_bold=False)
                _set_cell_text(r.cells[2], _s(row.get("weightage_percent")), preserve_bold=False)
                _set_cell_text(r.cells[3], _s(row.get("clos_covered")), preserve_bold=False)
            ri += 1

        # Total (practical) row (only if there are practical components; label and weightage bold)
        if practical:
            if ri >= len(rows):
                return
            r = rows[ri]
            if len(r.cells) >= 4:
                _set_cell_text(r.cells[0], "Total (practical)", force_bold=True)
                _set_cell_text(r.cells[1], "", preserve_bold=False)
                _set_cell_text(r.cells[2], str(total_practical), force_bold=True)
                _set_cell_text(r.cells[3], "", preserve_bold=False)
                if len(r._tr.tc_lst) >= 2:
                    r._tr.tc_lst[0].merge(r._tr.tc_lst[1])
            ri += 1

    # Total (overall) row (label and weightage bold)
    if ri >= len(rows):
        return
    r = rows[ri]
    if len(r.cells) >= 4:
        _set_cell_text(r.cells[0], "Total (overall)", force_bold=True)
        _set_cell_text(r.cells[1], "", preserve_bold=False)
        _set_cell_text(r.cells[2], "100", force_bold=True)
        _set_cell_text(r.cells[3], "", preserve_bold=False)
        if len(r._tr.tc_lst) >= 2:
            r._tr.tc_lst[0].merge(r._tr.tc_lst[1])

    _format_assessment_plan_table(tbl)


def _format_assessment_plan_table(tbl):
    """Merge title row into one cell, apply shading and borders (same as Prepared & Agreed by)."""
    if not tbl.rows:
        return
    first_row = tbl.rows[0]
    tr = first_row._tr
    while len(tr.tc_lst) > 1:
        tr.tc_lst[0].merge(tr.tc_lst[1])
    if first_row.cells:
        try:
            _set_cell_shading(first_row.cells[0], "DDD9C3")
        except Exception:
            pass
    try:
        _set_table_borders(tbl)
    except Exception:
        pass


def _remove_placeholder_paragraph(doc, placeholder_text):
    """Remove a body/table placeholder paragraph when a dynamic block is not applicable."""
    para, parent_elm = _find_paragraph_by_placeholder(doc, placeholder_text)
    if para is None or parent_elm is None:
        return
    parent_elm.remove(para._p)


def _fill_assessment_plan_table(word_doc, context, cdp_document, *, include_practical: bool = True):
    """Find {{ assessment_plan_block }} and replace with a dynamic Assessment Plan table.
    word_doc is the python-docx Document; cdp_document is the CDPDocument model with .data.
    """
    from docx.oxml.ns import qn
    from docx.oxml.table import CT_Tbl
    from docx.table import Table
    from docx.shared import Inches

    data = getattr(cdp_document, "data", None) or {}
    row_count = _assessment_plan_row_count(data, include_practical=include_practical)
    if row_count < 4:
        row_count = 4

    para, parent_elm = _find_paragraph_by_placeholder(word_doc, ASSESSMENT_PLAN_PLACEHOLDER)
    if para is None or parent_elm is None:
        return

    body_elm = word_doc._element.body
    if parent_elm.tag == qn("w:body") or parent_elm == body_elm:
        width = getattr(word_doc, "_block_width", None) or Inches(6)
        tbl_elm = CT_Tbl.new_tbl(row_count, 4, width)
        idx = list(parent_elm).index(para._p)
        parent_elm.insert(idx, tbl_elm)
        parent_elm.remove(para._p)
        new_table = Table(tbl_elm, word_doc._body)
        _fill_assessment_plan_table_inner(new_table, data, include_practical=include_practical)
        return

    if parent_elm.tag == qn("w:tc"):
        for table in word_doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell._tc is parent_elm:
                        tc = cell._tc
                        for child in list(tc):
                            tc.remove(child)
                        nested = cell.add_table(row_count, 4)
                        _fill_assessment_plan_table_inner(nested, data, include_practical=include_practical)
                        return


def _fill_approved_by_table_inner(tbl, context, images):
    """Fill Approved by table: title row 'Approved by:', header row (Designation, Name, Date, Signature), data row."""
    rows = tbl.rows
    if len(rows) < 3:
        return
    # Row 0: title (will merge and style in _format_approved_by_table)
    _set_cell_text(rows[0].cells[0], "Approved by:", force_bold=True)
    # Row 1: headers – Designation | Name | Date | Signature
    _set_cell_text(rows[1].cells[0], "Designation", force_bold=True)
    _set_cell_text(rows[1].cells[1], "Name", force_bold=True)
    _set_cell_text(rows[1].cells[2], "Date", force_bold=True)
    _set_cell_text(rows[1].cells[3], "Signature", force_bold=True)
    # Row 2: data – designation | name | date | signature image
    designation = (context.get("approved_by_designation") or "").strip()
    name = (context.get("approved_by_name") or "").strip()
    date_str = (context.get("approved_by_date") or "").strip()
    _set_cell_text(rows[2].cells[0], designation, preserve_bold=False)
    _set_cell_text(rows[2].cells[1], name, preserve_bold=False)
    _set_cell_text(rows[2].cells[2], date_str, preserve_bold=False)
    if images.get("signature_approval"):
        _set_cell_image(rows[2].cells[3], images["signature_approval"])
    else:
        _set_cell_text(rows[2].cells[3], "", preserve_bold=False)
    _format_approved_by_table(tbl)


def _format_approved_by_table(tbl):
    """Merge title row into one cell, apply shading and borders (same as Prepared & Agreed by)."""
    if not tbl.rows:
        return
    first_row = tbl.rows[0]
    tr = first_row._tr
    while len(tr.tc_lst) > 1:
        tr.tc_lst[0].merge(tr.tc_lst[1])
    if first_row.cells:
        try:
            _set_cell_shading(first_row.cells[0], "DDD9C3")
        except Exception:
            pass
    try:
        _set_table_borders(tbl)
    except Exception:
        pass


def _fill_approved_by_table(word_doc, context, images):
    """Find {{ approved_by_block }} and replace with Approved by table (title + header + name + signature)."""
    from docx.oxml.ns import qn
    from docx.oxml.table import CT_Tbl
    from docx.table import Table
    from docx.shared import Inches

    para, parent_elm = _find_paragraph_by_placeholder(word_doc, APPROVED_BY_PLACEHOLDER)
    if para is None or parent_elm is None:
        return

    row_count = 3  # title + header + data
    width = getattr(word_doc, "_block_width", None) or Inches(6)
    tbl_elm = CT_Tbl.new_tbl(row_count, 4, width)

    body_elm = word_doc._element.body
    if parent_elm.tag == qn("w:body") or parent_elm == body_elm:
        idx = list(parent_elm).index(para._p)
        parent_elm.insert(idx, tbl_elm)
        parent_elm.remove(para._p)
        new_table = Table(tbl_elm, word_doc._body)
        _fill_approved_by_table_inner(new_table, context, images)
        return

    if parent_elm.tag == qn("w:tc"):
        for table in word_doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell._tc is parent_elm:
                        tc = cell._tc
                        for child in list(tc):
                            tc.remove(child)
                        nested = cell.add_table(row_count, 4)
                        _fill_approved_by_table_inner(nested, context, images)
                        return


def _fill_course_description_table_inner(tbl, context):
    """Fill 2x1 Course Description table: row 0 = title (bold, styled), row 1 = description text."""
    rows = tbl.rows
    if len(rows) < 2:
        return
    _set_cell_text(rows[0].cells[0], "Course Description", force_bold=True)
    desc = (context.get("course_description") or "").strip() or "—"
    _set_cell_text(rows[1].cells[0], desc, preserve_bold=False)
    # Style title row like other blocks
    if rows[0].cells:
        try:
            _set_cell_shading(rows[0].cells[0], "DDD9C3")
        except Exception:
            pass
    try:
        _set_table_borders(tbl)
    except Exception:
        pass


def _fill_course_description_block(word_doc, context):
    """Find {{ course_description_block }} and replace with 2x1 table: Course Description (title) + content."""
    from docx.oxml.ns import qn
    from docx.oxml.table import CT_Tbl
    from docx.table import Table
    from docx.shared import Inches

    para, parent_elm = _find_paragraph_by_placeholder(word_doc, COURSE_DESCRIPTION_PLACEHOLDER)
    if para is None or parent_elm is None:
        return

    row_count = 2
    num_cols = 1
    width = getattr(word_doc, "_block_width", None) or Inches(6)
    tbl_elm = CT_Tbl.new_tbl(row_count, num_cols, width)

    body_elm = word_doc._element.body
    if parent_elm.tag == qn("w:body") or parent_elm == body_elm:
        idx = list(parent_elm).index(para._p)
        parent_elm.insert(idx, tbl_elm)
        parent_elm.remove(para._p)
        new_table = Table(tbl_elm, word_doc._body)
        _fill_course_description_table_inner(new_table, context)
        return

    if parent_elm.tag == qn("w:tc"):
        for table in word_doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell._tc is parent_elm:
                        tc = cell._tc
                        for child in list(tc):
                            tc.remove(child)
                        nested = cell.add_table(row_count, num_cols)
                        _fill_course_description_table_inner(nested, context)
                        return


def _fill_objectives_clos_table_inner(tbl, context):
    """Fill 2x2 table: row 0 titles 'Course Objectives' | 'Course Learning Outcomes', row 1 content."""
    rows = tbl.rows
    if len(rows) < 2:
        return
    objectives = (context.get("objectives_block") or "").strip()
    clos = (context.get("clos_block") or "").strip()
    _set_cell_text(rows[0].cells[0], "Course Objectives", force_bold=True)
    _set_cell_text(rows[0].cells[1], "Course Learning Outcomes", force_bold=True)
    _set_cell_text(rows[1].cells[0], objectives, preserve_bold=False)
    _set_cell_text(rows[1].cells[1], clos, preserve_bold=False)
    _format_objectives_clos_table(tbl)


def _format_objectives_clos_table(tbl):
    """Apply title cell styling (shading #DDD9C3) to both row 0 cells and table borders."""
    if not tbl.rows:
        return
    first_row = tbl.rows[0]
    for cell in first_row.cells:
        try:
            _set_cell_shading(cell, "DDD9C3")
        except Exception:
            pass
    try:
        _set_table_borders(tbl)
    except Exception:
        pass


def _fill_objectives_clos_table(word_doc, context, images):
    """Find {{ objectives_clos_block }} and replace with 2x2 Course Objectives | Course Learning Outcomes table."""
    from docx.oxml.ns import qn
    from docx.oxml.table import CT_Tbl
    from docx.table import Table
    from docx.shared import Inches

    para, parent_elm = _find_paragraph_by_placeholder(word_doc, OBJECTIVES_CLOS_PLACEHOLDER)
    if para is None or parent_elm is None:
        return

    row_count = 2
    num_cols = 2
    width = getattr(word_doc, "_block_width", None) or Inches(6)
    tbl_elm = CT_Tbl.new_tbl(row_count, num_cols, width)

    body_elm = word_doc._element.body
    if parent_elm.tag == qn("w:body") or parent_elm == body_elm:
        idx = list(parent_elm).index(para._p)
        parent_elm.insert(idx, tbl_elm)
        parent_elm.remove(para._p)
        new_table = Table(tbl_elm, word_doc._body)
        _fill_objectives_clos_table_inner(new_table, context)
        return

    if parent_elm.tag == qn("w:tc"):
        for table in word_doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell._tc is parent_elm:
                        tc = cell._tc
                        for child in list(tc):
                            tc.remove(child)
                        nested = cell.add_table(row_count, num_cols)
                        _fill_objectives_clos_table_inner(nested, context)
                        return


def _weekly_theory_row_count(data):
    """Return number of rows for the dynamic Weekly Theory table (title + header + data rows)."""
    theory = data.get("weekly_theory") or []
    return 1 + 1 + max(1, len(theory))


def _set_table_column_widths(tbl, widths_inches):
    """Set each table column width (in inches). widths_inches is a sequence of float."""
    from docx.shared import Inches
    widths = list(widths_inches)
    for i, w in enumerate(widths):
        if i < len(tbl.columns):
            tbl.columns[i].width = Inches(w)
    return widths


def _set_weekly_theory_cell_widths(tbl, widths_inches):
    """Set each cell's preferred width so Word respects column distribution (fixed layout)."""
    from docx.shared import Inches
    widths = list(widths_inches)
    if not widths:
        return
    total_w = sum(widths)
    for row in tbl.rows:
        cells = row.cells
        if len(cells) == 1:
            # Merged row (e.g. title): single cell gets full width
            cells[0].width = Inches(total_w)
        else:
            for c, cell in enumerate(cells):
                if c < len(widths):
                    cell.width = Inches(widths[c])


def _fill_weekly_theory_table_inner(tbl, data):
    """Fill Weekly Distribution (Theory) table: title row, 7-column header, then one row per topic."""
    def _s(v):
        return "" if v is None else str(v).strip()

    theory = data.get("weekly_theory") or []
    rows = tbl.rows
    if len(rows) < 2:
        return

    # Row 0: title (will merge and style in _format_weekly_distribution_table)
    _set_cell_text(rows[0].cells[0], "Weekly Distribution of the Topics (Theory)", force_bold=True)

    # Row 1: 7 column headers (wrap to fit column widths)
    header_row = rows[1]
    for c, header_text in enumerate(WEEKLY_THEORY_HEADERS):
        if c < len(header_row.cells):
            _set_cell_text(header_row.cells[c], header_text, force_bold=True)

    # Data rows: topic, contact_hours, week_no, clos_covered, gas_covered, methods, assessment_methods
    for ri, row_data in enumerate(theory):
        row_ix = 2 + ri
        if row_ix >= len(rows):
            break
        r = rows[row_ix]
        cells = r.cells
        if len(cells) < 7:
            continue
        _set_cell_text(cells[0], _s(row_data.get("topic")), preserve_bold=False)
        _set_cell_text(cells[1], _s(row_data.get("contact_hours")), preserve_bold=False)
        _set_cell_text(cells[2], _s(row_data.get("week_no")), preserve_bold=False)
        _set_cell_text(cells[3], _s(row_data.get("clos_covered")), preserve_bold=False)
        _set_cell_text(cells[4], _s(row_data.get("gas_covered")), preserve_bold=False)
        _set_cell_text(cells[5], _s(row_data.get("methods")), preserve_bold=False)
        _set_cell_text(cells[6], _s(row_data.get("assessment_methods")), preserve_bold=False)

    # Merge title row and apply styling first, then set column/cell widths with fixed layout
    _format_weekly_distribution_table(tbl)
    widths = _weekly_theory_scaled_widths()
    _set_table_column_widths(tbl, widths)
    tbl.autofit = False
    _set_weekly_theory_cell_widths(tbl, widths)


def _fill_weekly_practical_table_inner(tbl, data):
    """Fill Weekly Distribution (Practical) table: same structure as theory, title and data from weekly_practical."""
    def _s(v):
        return "" if v is None else str(v).strip()

    practical = data.get("weekly_practical") or []
    rows = tbl.rows
    if len(rows) < 2:
        return

    # Row 0: title (will merge and style in _format_weekly_distribution_table)
    _set_cell_text(rows[0].cells[0], "Weekly Distribution of the Topics (Practical)", force_bold=True)

    # Row 1: same 7 column headers as theory
    header_row = rows[1]
    for c, header_text in enumerate(WEEKLY_THEORY_HEADERS):
        if c < len(header_row.cells):
            _set_cell_text(header_row.cells[c], header_text, force_bold=True)

    # Data rows: same fields as theory
    for ri, row_data in enumerate(practical):
        row_ix = 2 + ri
        if row_ix >= len(rows):
            break
        r = rows[row_ix]
        cells = r.cells
        if len(cells) < 7:
            continue
        _set_cell_text(cells[0], _s(row_data.get("topic")), preserve_bold=False)
        _set_cell_text(cells[1], _s(row_data.get("contact_hours")), preserve_bold=False)
        _set_cell_text(cells[2], _s(row_data.get("week_no")), preserve_bold=False)
        _set_cell_text(cells[3], _s(row_data.get("clos_covered")), preserve_bold=False)
        _set_cell_text(cells[4], _s(row_data.get("gas_covered")), preserve_bold=False)
        _set_cell_text(cells[5], _s(row_data.get("methods")), preserve_bold=False)
        _set_cell_text(cells[6], _s(row_data.get("assessment_methods")), preserve_bold=False)

    _format_weekly_distribution_table(tbl)
    widths = _weekly_theory_scaled_widths()
    _set_table_column_widths(tbl, widths)
    tbl.autofit = False
    _set_weekly_theory_cell_widths(tbl, widths)


def _format_weekly_distribution_table(tbl):
    """Merge title row into one cell, apply shading and borders (shared by theory and practical tables)."""
    if not tbl.rows:
        return
    first_row = tbl.rows[0]
    tr = first_row._tr
    while len(tr.tc_lst) > 1:
        tr.tc_lst[0].merge(tr.tc_lst[1])
    if first_row.cells:
        try:
            _set_cell_shading(first_row.cells[0], "DDD9C3")
        except Exception:
            pass
    try:
        _set_table_borders(tbl)
    except Exception:
        pass


def _weekly_theory_scaled_widths():
    """Column widths scaled so they sum to WEEKLY_THEORY_TABLE_WIDTH_INCHES (full page content width)."""
    total = sum(WEEKLY_THEORY_COLUMN_WIDTHS_INCHES)
    if total <= 0:
        return list(WEEKLY_THEORY_COLUMN_WIDTHS_INCHES)
    scale = WEEKLY_THEORY_TABLE_WIDTH_INCHES / total
    return [w * scale for w in WEEKLY_THEORY_COLUMN_WIDTHS_INCHES]


# Page breaks: put {{ start_new_page }} in its own paragraph in the template where you want a new page.
# That paragraph is set page_break_before and cleared (handled in replace_placeholders_in_document).


def _set_table_preferred_width_pct(tbl_elm, pct=100):
    """Set table preferred width to a percentage of the text extent (e.g. 100% = full page content width).
    tbl_elm: the w:tbl (CT_Tbl) element. OOXML uses fiftieths of a percent, so 100% = 5000."""
    from docx.oxml.ns import qn
    tblPr = getattr(tbl_elm, "tblPr", None)
    if tblPr is None:
        return
    tblW = tblPr.find(qn("w:tblW"))
    if tblW is not None:
        tblW.set(qn("w:type"), "pct")
        tblW.set(qn("w:w"), str(int(pct * 50)))  # 100% -> 5000 (fiftieths of a percent)


def _fill_weekly_theory_table(word_doc, context, cdp_document):
    """Find {{ weekly_theory_block }} and replace with dynamic Weekly Distribution (Theory) table."""
    from docx.oxml.ns import qn
    from docx.oxml.table import CT_Tbl
    from docx.table import Table
    from docx.shared import Inches

    data = getattr(cdp_document, "data", None) or {}
    theory = data.get("weekly_theory") or []
    row_count = 1 + 1 + max(1, len(theory))  # title + header + at least one data row
    num_cols = 7

    para, parent_elm = _find_paragraph_by_placeholder(word_doc, WEEKLY_THEORY_PLACEHOLDER)
    if para is None or parent_elm is None:
        return

    # Set preferred width to 100% of text extent so the table uses full page width
    width = Inches(WEEKLY_THEORY_TABLE_WIDTH_INCHES)
    tbl_elm = CT_Tbl.new_tbl(row_count, num_cols, width)
    _set_table_preferred_width_pct(tbl_elm, pct=100)

    body_elm = word_doc._element.body
    if parent_elm.tag == qn("w:body") or parent_elm == body_elm:
        idx = list(parent_elm).index(para._p)
        parent_elm.insert(idx, tbl_elm)
        parent_elm.remove(para._p)
        new_table = Table(tbl_elm, word_doc._body)
        _fill_weekly_theory_table_inner(new_table, data)
        return

    if parent_elm.tag == qn("w:tc"):
        for table in word_doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell._tc is parent_elm:
                        tc = cell._tc
                        for child in list(tc):
                            tc.remove(child)
                        nested = cell.add_table(row_count, num_cols)
                        _set_table_preferred_width_pct(nested._tbl, pct=100)
                        _fill_weekly_theory_table_inner(nested, data)
                        return


def _fill_weekly_practical_table(word_doc, context, cdp_document):
    """Find {{ weekly_practical_block }} and replace with dynamic Weekly Distribution (Practical) table."""
    from docx.oxml.ns import qn
    from docx.oxml.table import CT_Tbl
    from docx.table import Table
    from docx.shared import Inches

    data = getattr(cdp_document, "data", None) or {}
    practical = data.get("weekly_practical") or []
    row_count = 1 + 1 + max(1, len(practical))
    num_cols = 7

    para, parent_elm = _find_paragraph_by_placeholder(word_doc, WEEKLY_PRACTICAL_PLACEHOLDER)
    if para is None or parent_elm is None:
        return

    width = Inches(WEEKLY_THEORY_TABLE_WIDTH_INCHES)
    tbl_elm = CT_Tbl.new_tbl(row_count, num_cols, width)
    _set_table_preferred_width_pct(tbl_elm, pct=100)

    body_elm = word_doc._element.body
    if parent_elm.tag == qn("w:body") or parent_elm == body_elm:
        idx = list(parent_elm).index(para._p)
        parent_elm.insert(idx, tbl_elm)
        parent_elm.remove(para._p)
        new_table = Table(tbl_elm, word_doc._body)
        _fill_weekly_practical_table_inner(new_table, data)
        return

    if parent_elm.tag == qn("w:tc"):
        for table in word_doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell._tc is parent_elm:
                        tc = cell._tc
                        for child in list(tc):
                            tc.remove(child)
                        nested = cell.add_table(row_count, num_cols)
                        _set_table_preferred_width_pct(nested._tbl, pct=100)
                        _fill_weekly_practical_table_inner(nested, data)
                        return


def build_cdp_docx(doc):
    """
    Build a Word document from the CDP template. Returns bytes.
    Template is required; output matches the template layout (tables filled by cell map).
    """
    template_path = get_template_path(settings.CDP_DOCX_TEMPLATE_PATH, settings.BASE_DIR)
    if not template_path.exists():
        raise FileNotFoundError(
            f"CDP template not found at {template_path}. "
            "Copy your template (e.g. DBMS CDP Sem 68 (2).docx) to media/cdp_templates/cdp_template.docx"
        )
    if not CDP_TEMPLATE_CELL_MAP:
        raise ValueError(
            "CDP template cell mapping is empty. Run: python manage.py inspect_cdp_docx "
            "then add the (table, row, cell) -> field mapping to CDP_TEMPLATE_CELL_MAP in apps/cdp_builder/cdp_docx.py"
        )
    context, images = _build_cdp_context_and_images(doc)
    doc_bytes = fill_docx_by_cell_map(template_path, context, images, CDP_TEMPLATE_CELL_MAP)
    # Load and build the "Prepared & Agreed by" and Assessment Plan tables, then any remaining placeholders
    word_doc = _load_document_from_bytes(doc_bytes)
    _fill_course_type_block(word_doc, context)
    _fill_faculty_and_schedule_block(word_doc, doc)
    _fill_course_description_block(word_doc, context)
    _fill_prepared_by_table(word_doc, context, images)
    _fill_objectives_clos_table(word_doc, context, images)
    _fill_weekly_theory_table(word_doc, context, cdp_document=doc)
    from apps.cdp_builder.cdp_practical_lab import cdp_requires_practical_lab_component

    include_practical = cdp_requires_practical_lab_component(doc)
    if include_practical:
        _fill_weekly_practical_table(word_doc, context, cdp_document=doc)
    else:
        _remove_placeholder_paragraph(word_doc, WEEKLY_PRACTICAL_PLACEHOLDER)
    _fill_assessment_plan_table(word_doc, context, cdp_document=doc, include_practical=include_practical)
    _fill_approved_by_table(word_doc, context, images)
    replace_placeholders_in_document(word_doc, context, images=None)
    buffer = io.BytesIO()
    word_doc.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()
