"""
Extract CDP form data from an uploaded Word document (.docx).
Used when staff upload their existing CDP template so the app can pre-fill the edit form
(course code/name, course description, objectives, CLOs, weekly theory/practical).
Faculty details and schedules are intentionally not extracted (they change every semester).
"""
import io
import re
from docx import Document

from .cdp_data import default_cdp_data


def _cell_text(cell):
    """Full text of a cell from all paragraphs."""
    return " ".join((p.text or "").strip() for p in cell.paragraphs).strip()


def _cell_text_with_newlines(cell):
    """Cell text preserving newlines (one per paragraph)."""
    parts = [(p.text or "").strip() for p in cell.paragraphs if (p.text or "").strip()]
    return "\n".join(parts)


def _normalize(s):
    """Normalize for label matching: lowercase, collapse whitespace."""
    if not s:
        return ""
    return " ".join(str(s).lower().split())


# Phrases that indicate a cell is a label, not a value (don't use as course_code, course_title, etc.)
_LABEL_PHRASES = (
    "course code", "course title", "credit hour", "academic year", "course level",
    "theory (hr/week)", "theory(hr/week)", "practical (hr/week)", "practical(hr/week)",
    "semester", "passing grade", "course type", "pre-requisite", "prerequisite",
    "contact hours", "tick all", "university requirement", "college requirement",
    "elective", "department requirement", "specialization",
)


def _looks_like_label(text):
    """True if text looks like a form label rather than a value."""
    if not text or len(text) > 200:
        return len(text) > 200
    n = _normalize(text)
    return any(phrase in n for phrase in _LABEL_PHRASES)


def _is_placeholder_value(text):
    """True if text is a placeholder like '—' or 'N/A' (treat as empty)."""
    if not text:
        return True
    t = text.strip()
    return t in ("—", "-", "N/A", "n/a", "NA", "None", "")


def _find_value_same_row(row_cells, after_label_ix):
    """Return text from the next non-empty cell after after_label_ix that does not look like a label."""
    for ci in range(after_label_ix + 1, len(row_cells)):
        t = _cell_text(row_cells[ci]).strip()
        if not t or _is_placeholder_value(t):
            continue
        if _normalize(t) == _normalize(_cell_text(row_cells[after_label_ix])):
            continue
        if _looks_like_label(t):
            continue
        return t
    return ""


def _find_value_next_row(table, row_ix, cell_ix=0):
    """Return text from table[row_ix+1][cell_ix] if exists and does not look like a label."""
    if row_ix + 1 >= len(table.rows):
        return ""
    t = _cell_text(table.rows[row_ix + 1].cells[cell_ix]).strip()
    if not t or _is_placeholder_value(t) or _looks_like_label(t):
        return ""
    return t


def _value_from_same_cell(text, label_phrase):
    """If text contains 'Label: value' or 'Label\\nvalue', return value. label_phrase e.g. 'course code'."""
    if not text:
        return ""
    # After colon: "Course Code: EGCO3120" or "Course Code : EGCO3120"
    for line in re.split(r"[\n\r]+", text):
        line = line.strip()
        n = _normalize(line)
        if label_phrase in n and ":" in line:
            after = line.split(":", 1)[1].strip()
            if after and not _looks_like_label(after) and not _is_placeholder_value(after):
                return after
    # Next line after label: "Course Code\nEGCO3120"
    lines = [ln.strip() for ln in re.split(r"[\n\r]+", text) if ln.strip()]
    for i, line in enumerate(lines):
        if label_phrase in _normalize(line) and i + 1 < len(lines):
            val = lines[i + 1].strip()
            if val and not _looks_like_label(val) and not _is_placeholder_value(val):
                return val
    return ""


def _parse_list_from_cell(text):
    """Split cell content into list of objectives/CLOs.

    Handles '1. First. 2. Second.' in one paragraph and also:
    - Strips boilerplate lead-in lines like:
      * 'This course should enable the students to:'
      * 'A student who satisfactorily completes the course should be able to:'
    - Drops footer/header noise lines such as 'Page | 2' and the UTAS footer.
    """
    if not text:
        return []
    # First, clean per-line: remove boilerplate and obvious footer/header lines.
    boilerplate_prefixes = (
        "this course should enable the students to",
        "a student who satisfactorily completes the course should be able to",
    )
    footer_phrases = (
        "page |",  # e.g. "Page | 2"
        "university of technology & applied sciences",
        "college of engineering and technology",
        "course delivery plan 2025- 2026",
    )
    cleaned_lines = []
    for raw_line in re.split(r"[\n\r]+", text):
        line = (raw_line or "").strip()
        if not line:
            continue
        n = _normalize(line)
        if any(n.startswith(bp) for bp in boilerplate_prefixes):
            # Skip boilerplate lead-in lines entirely.
            continue
        if any(fp in n for fp in footer_phrases):
            # Skip page/footer/header noise.
            continue
        cleaned_lines.append(line)
    text = "\n".join(cleaned_lines).strip()
    if not text:
        return []

    # Split by numbered items: "1. " or "2) " or "3. " so each objective/CLO is separate.
    parts = re.split(r"(?=\d+[\.\)]\s*)", text)
    out = []
    for p in parts:
        p = re.sub(r"^\d+[\.\)]\s*", "", p).strip()
        if p:
            out.append(p)
    if out:
        return out

    # Fallback: split by newlines and strip leading numbers/bullets.
    lines = [line.strip() for line in re.split(r"[\n\r]+", text) if line.strip()]
    for line in lines:
        line = re.sub(r"^[\d\.\)\-\*]+\s*", "", line).strip()
        if line:
            out.append(line)
    return out


def _weekly_header_indices(header_row):
    """
    Map weekly distribution header cells to field names based on their text.
    Returns a dict like {"topic": 0, "contact_hours": 1, "week_no": 2, ...}.
    """
    indices = {}
    for idx, cell in enumerate(header_row.cells):
        h = _normalize(_cell_text(cell))
        if not h:
            continue
        if "topics to be covered" in h or ("topics" in h and "covered" in h):
            indices["topic"] = idx
        elif "contact" in h and "hour" in h:
            indices["contact_hours"] = idx
        elif "time plan" in h or "week no" in h or "weekno" in h:
            indices["week_no"] = idx
        elif "coverage of learning outcomes" in h or ("learning outcomes" in h and "coverage" in h):
            indices["clos_covered"] = idx
        elif "coverage of graduate attributes" in h or ("graduate attributes" in h and "coverage" in h):
            indices["gas_covered"] = idx
        elif "methods for coverage of outcomes" in h or ("methods" in h and "coverage" in h):
            indices["methods"] = idx
        elif "assessment method" in h or "assessment methods" in h:
            indices["assessment_methods"] = idx
    return indices


def _extract_weekly_from_table(table, kind):
    """
    Extract weekly rows from a 'Weekly Distribution of the Topics (Theory/Practical)' table.
    kind = 'theory' or 'practical'.
    """
    rows = list(table.rows)
    if not rows:
        return []

    # Find the title row ("Weekly Distribution of the Topics (Theory/Practical)")
    title_row_idx = None
    for ri, row in enumerate(rows):
        if not row.cells:
            continue
        first = _normalize(_cell_text(row.cells[0]))
        if "weekly distribution" in first and kind in first and "practical" not in first if kind == "theory" else "practical" in first:
            title_row_idx = ri
            break
    if title_row_idx is None:
        return []

    header_idx = title_row_idx + 1
    if header_idx >= len(rows):
        return []

    header_row = rows[header_idx]
    col_indices = _weekly_header_indices(header_row)
    if "topic" not in col_indices:
        # Without at least a topic column, we can't meaningfully parse this table.
        return []

    weekly = []
    for rj in range(header_idx + 1, len(rows)):
        r = rows[rj]
        cells_r = r.cells
        if not cells_r:
            continue
        # Skip completely empty rows
        if not any(_cell_text(c).strip() for c in cells_r):
            continue
        topic_idx = col_indices.get("topic")
        topic_text = _cell_text(cells_r[topic_idx]).strip() if topic_idx is not None and topic_idx < len(cells_r) else ""
        if not topic_text:
            continue

        def _get(col_key):
            ci = col_indices.get(col_key)
            if ci is None or ci >= len(cells_r):
                return ""
            return _cell_text(cells_r[ci]).strip()

        weekly.append(
            {
                "topic": topic_text,
                "contact_hours": _get("contact_hours"),
                "week_no": _get("week_no"),
                "clos_covered": _get("clos_covered"),
                "gas_covered": _get("gas_covered"),
                "methods": _get("methods"),
                "assessment_methods": _get("assessment_methods"),
            }
        )

    return weekly


def extract_cdp_from_docx(file_bytes):
    """
    Parse an uploaded .docx and return (course_code, course_title, data_dict).
    data_dict matches default_cdp_data() keys; only extracted fields are set (rest from default).
    Raises ValueError if file is not a valid docx or critical extraction fails.
    """
    try:
        doc = Document(io.BytesIO(file_bytes))
    except Exception as e:
        raise ValueError(f"Invalid or corrupted document: {e}") from e

    data = default_cdp_data()
    course_code = ""
    course_title = ""

    # --- Fallback: scan body paragraphs for "Course Code" / "Course Title" and value (next para or after colon) ---
    paras = [p.text.strip() for p in doc.paragraphs if (p.text or "").strip()]
    for i, p in enumerate(paras):
        n = _normalize(p)
        if "course code" in n and not course_code:
            val = _value_from_same_cell(p, "course code")
            if not val and i + 1 < len(paras):
                cand = paras[i + 1].strip()
                if cand and not _looks_like_label(cand) and not _is_placeholder_value(cand):
                    val = cand
            if val:
                course_code = val.strip()
        if "course title" in n and not course_title:
            val = _value_from_same_cell(p, "course title")
            if not val and i + 1 < len(paras):
                cand = paras[i + 1].strip()
                if cand and not _looks_like_label(cand) and not _is_placeholder_value(cand):
                    val = cand
            if val:
                course_title = val.strip()

    # --- Scan all tables: collect (table_ix, row_ix, cell_ix, text) for labels we care about ---
    for ti, table in enumerate(doc.tables):
        rows = list(table.rows)
        if not rows:
            continue
        for ri, row in enumerate(rows):
            cells = row.cells
            for ci, cell in enumerate(cells):
                text = _cell_text(cell)
                text_multiline = _cell_text_with_newlines(cell)
                norm = _normalize(text)

                # Course info (Table 1 style: label in one cell, value in next or next row)
                # Also try value in same cell (after colon or next line)
                if "course code" in norm and not course_code:
                    val = (
                        _value_from_same_cell(text_multiline, "course code")
                        or _find_value_next_row(table, ri, ci)
                        or _find_value_same_row(cells, ci)
                    )
                    if val:
                        course_code = val.strip()
                if "course title" in norm and not course_title:
                    val = (
                        _value_from_same_cell(text_multiline, "course title")
                        or _find_value_next_row(table, ri, ci)
                        or _find_value_same_row(cells, ci)
                    )
                    if val:
                        course_title = val.strip()
                if "credit hour" in norm and not data.get("credit_hours"):
                    val = _find_value_next_row(table, ri, ci) or _find_value_same_row(cells, ci)
                    if val:
                        data["credit_hours"] = val.strip()
                if "theory (hr/week)" in norm or "theory(hr/week)" in norm:
                    val = _find_value_next_row(table, ri, ci) or _find_value_same_row(cells, ci)
                    if val:
                        data["contact_hours_theory"] = val.strip()
                if "practical (hr/week)" in norm or "practical(hr/week)" in norm:
                    val = _find_value_next_row(table, ri, ci) or _find_value_same_row(cells, ci)
                    if val:
                        data["contact_hours_practical"] = val.strip()
                if "passing grade" in norm:
                    val = _find_value_next_row(table, ri, ci) or _find_value_same_row(cells, ci)
                    if val:
                        data["passing_grade"] = val.strip()
                if "pre-requisite" in norm or "prerequisite" in norm:
                    val = _find_value_next_row(table, ri, ci) or _find_value_same_row(cells, ci)
                    if val:
                        data["prerequisites"] = val.strip()
                if "course level" in norm:
                    val = _find_value_next_row(table, ri, ci) or _find_value_same_row(cells, ci)
                    if val:
                        data["course_level"] = val.strip()

                # Course Description: often a 2x1 table (title row, content row)
                if "course description" in norm and not data.get("course_description"):
                    val = _find_value_next_row(table, ri, 0)
                    if not val and ci + 1 < len(cells):
                        val = _cell_text(cells[ci + 1]).strip()
                    if val:
                        data["course_description"] = val

                # Course Objectives / Course Learning Outcomes: 2x2 table (row0: two title cells, row1: two content cells)
                if "course objective" in norm and ri + 1 < len(table.rows):
                    next_cells = table.rows[ri + 1].cells
                    if len(next_cells) >= 1:
                        obj_text = _cell_text(next_cells[0]).strip()
                        if obj_text and not data.get("course_objectives"):
                            data["course_objectives"] = _parse_list_from_cell(obj_text)
                if "learning outcome" in norm and "course objective" not in norm and ri + 1 < len(table.rows):
                    next_cells = table.rows[ri + 1].cells
                    if len(next_cells) > ci:
                        clo_text = _cell_text(next_cells[ci]).strip()
                        if clo_text and not data.get("clos"):
                            data["clos"] = _parse_list_from_cell(clo_text)

        # --- Weekly Distribution (Theory / Practical): header-driven parsing ---
        weekly_t = _extract_weekly_from_table(table, "theory")
        if weekly_t and not data.get("weekly_theory"):
            data["weekly_theory"] = weekly_t
        weekly_p = _extract_weekly_from_table(table, "practical")
        if weekly_p and not data.get("weekly_practical"):
            data["weekly_practical"] = weekly_p

        # --- Assessment Plan: split into theory / practical, skip total rows ---
        # Look for header row with Assessment Components / Weightage % / Learning Outcomes Mapping
        if not data.get("assessments_theory") and not data.get("assessments_practical"):
            header_row_idx = None
            comp_idx = weight_idx = clo_idx = no_idx = None
            for ri, row in enumerate(rows):
                cells = row.cells
                if not cells:
                    continue
                texts = [_normalize(_cell_text(c)) for c in cells]
                if any("assessment components" in t for t in texts) and any("weightage" in t for t in texts):
                    header_row_idx = ri
                    for ci, t in enumerate(texts):
                        if t in ("no", "no.") or t.startswith("no."):
                            no_idx = ci
                        if "assessment components" in t:
                            comp_idx = ci
                        if "weightage" in t:
                            weight_idx = ci
                        if "learning outcomes mapping" in t or "learning outcome" in t:
                            clo_idx = ci
                    break
            if header_row_idx is not None and comp_idx is not None:
                theory = []
                practical = []
                section = "theory"  # start with theory rows
                for rj in range(header_row_idx + 1, len(rows)):
                    r = rows[rj]
                    cells = r.cells
                    if not cells:
                        continue
                    # Skip blank rows
                    if not any(_cell_text(c).strip() for c in cells):
                        continue
                    comp = _cell_text(cells[comp_idx]).strip() if comp_idx < len(cells) else ""
                    if not comp:
                        continue

                    label_norm = _normalize(comp)
                    # Total rows are markers, not components
                    if "total" in label_norm and "overall" in label_norm:
                        # Stop completely at Total (overall)
                        break
                    if "total" in label_norm and "theory" in label_norm:
                        # End of theory section; next components belong to practical
                        section = "practical"
                        continue
                    if "total" in label_norm and "practical" in label_norm:
                        # End of practical section
                        section = "done"
                        continue
                    if section not in ("theory", "practical"):
                        # After totals; ignore any further rows
                        continue

                    num = ""
                    if no_idx is not None and no_idx < len(cells):
                        num = _cell_text(cells[no_idx]).strip()
                    weight = _cell_text(cells[weight_idx]).strip() if weight_idx is not None and weight_idx < len(cells) else ""
                    clos = _cell_text(cells[clo_idx]).strip() if clo_idx is not None and clo_idx < len(cells) else ""
                    row_obj = {
                        "no": num or (len(theory) + 1 if section == "theory" else len(practical) + 1),
                        "component": comp,
                        "weightage_percent": weight,
                        "clos_covered": clos,
                    }
                    if section == "theory":
                        theory.append(row_obj)
                    elif section == "practical":
                        practical.append(row_obj)

                if theory:
                    data["assessments_theory"] = theory
                if practical:
                    data["assessments_practical"] = practical

        # --- References (often a 2-column table with Textbook, Book References, etc.) ---
        for ri, row in enumerate(rows):
            row_cells = row.cells
            if len(row_cells) < 2:
                continue
            label_raw = _cell_text_with_newlines(row_cells[0])
            label = _normalize(label_raw)
            value = _cell_text_with_newlines(row_cells[1]).strip()
            if not value:
                continue
            # Textbooks
            if "textbook" in label and not data.get("references_textbooks"):
                data["references_textbooks"] = value
            # Book references
            if "book" in label and "reference" in label and "textbook" not in label and not data.get("references_books"):
                data["references_books"] = value
            # Web / e-library
            if ("web" in label or "e-library" in label or "e library" in label or "website" in label) and not data.get("references_web"):
                data["references_web"] = value
            # Software
            if "software" in label and not data.get("references_software"):
                data["references_software"] = value
            # Hardware
            if "hardware" in label and not data.get("references_hardware"):
                data["references_hardware"] = value

    # If we found objectives in a combined block, try to split objectives vs CLOs from one cell
    if not data["course_objectives"] and data.get("clos"):
        pass  # keep as is
    if not data["clos"] and data.get("course_objectives"):
        # Some templates have one cell with both; we already parsed objectives
        pass

    # Use title as code fallback if we have one but not the other
    if not course_code and course_title:
        course_code = (course_title or "UNKNOWN")[:32]
    if not course_title and course_code:
        course_title = course_code

    return course_code, course_title, data
