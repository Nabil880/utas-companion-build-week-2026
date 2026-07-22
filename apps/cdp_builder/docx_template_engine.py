"""
Reusable engine for filling .docx templates with placeholders.
Use for CDP and future form exports so generated documents match approved templates.

- Text placeholders: {{ name }} replaced by context[name] (spaces inside {{ }} optional).
- Image placeholders: {{ signature_prepared_1 }}, {{ signature_approval }}, etc. replaced by
  inline images from the images dict (value = bytes). One image placeholder per paragraph.
"""

import io
import re
from pathlib import Path


def _add_runs_with_bold_markup(paragraph, text: str, *, default_bold: bool = False):
    """
    Add runs to paragraph, supporting **bold** inline markup.
    - '**text**' becomes a bold run.
    - Newlines are handled by caller (use _set_paragraph_content_with_line_breaks).
    """
    if not text:
        return
    # Split on bold markers, keeping them.
    parts = re.split(r"(\*\*.+?\*\*)", text)
    for part in parts:
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) >= 4:
            run = paragraph.add_run(part[2:-2])
            run.bold = True
        else:
            run = paragraph.add_run(part)
            if default_bold:
                run.bold = True


def _iter_cell_paragraphs_deep(cell):
    """Paragraphs in a table cell, including nested tables."""
    for p in cell.paragraphs:
        yield p
    for table in cell.tables:
        for row in table.rows:
            for c in row.cells:
                yield from _iter_cell_paragraphs_deep(c)


def _iter_block_container(container):
    """Paragraphs in document body, header, or footer: top-level + all table cells (nested)."""
    for p in container.paragraphs:
        yield p
    for table in container.tables:
        for row in table.rows:
            for cell in row.cells:
                yield from _iter_cell_paragraphs_deep(cell)


def _iter_paragraphs(doc):
    """Yield all paragraphs in body, nested tables, headers, footers, and tables inside headers/footers."""
    yield from _iter_block_container(doc)
    for section in doc.sections:
        yield from _iter_block_container(section.header)
        yield from _iter_block_container(section.footer)


def _placeholder_regex(key):
    """Match {{ key }} with optional spaces after {{ and before }}."""
    return re.compile(r"\{\{\s*" + re.escape(key) + r"\s*\}\}")


def _paragraph_contains_any_image_placeholder(full_text: str, images) -> bool:
    """True if this paragraph still contains a key that will be filled as an inline image."""
    if not images:
        return False
    for key in images:
        if _placeholder_regex(key).search(full_text):
            return True
    return False


def _replace_span_in_paragraph_runs(paragraph, start_char: int, end_char: int, replacement: str) -> None:
    """
    Replace full_text[start_char:end_char] with replacement by merging affected runs
    into the first run. Preserves character formatting on the merged run (python-docx).
    """
    runs = list(paragraph.runs)
    if not runs:
        return
    total_len = sum(len(r.text) for r in runs)
    if start_char < 0 or end_char > total_len or start_char >= end_char:
        return

    pos = 0
    sr = ls = er = le = None
    for i, r in enumerate(runs):
        ln = len(r.text)
        seg_end = pos + ln
        if sr is None and seg_end > start_char:
            sr = i
            ls = start_char - pos
        if seg_end >= end_char:
            er = i
            le = end_char - pos
            break
        pos = seg_end
    else:
        er = len(runs) - 1
        le = len(runs[er].text)

    prefix = runs[sr].text[:ls]
    suffix = runs[er].text[le:]
    runs[sr].text = prefix + replacement + suffix
    for j in range(sr + 1, er + 1):
        runs[j].text = ""


def _replace_text_placeholders_preserving_runs(paragraph, context, images) -> bool:
    """
    Replace {{ key }} substrings by editing run text so Word run formatting (font, size,
    colour, bold, italic) is kept on the inserted value when the placeholder shares those runs.

    Returns True if any replacement was made.
    """
    images = images or {}
    text_items = [(k, v) for k, v in context.items() if k not in images]
    replaced_any = False
    for key, value in sorted(text_items, key=lambda kv: len(kv[0]), reverse=True):
        val = str(value if value is not None else "")
        rx = _placeholder_regex(key)
        while True:
            full_text = "".join(r.text for r in paragraph.runs)
            m = rx.search(full_text)
            if not m:
                break
            _replace_span_in_paragraph_runs(paragraph, m.start(), m.end(), val)
            replaced_any = True
    return replaced_any


def _clear_paragraph_runs_preserve_props(paragraph):
    """
    Clear paragraph runs while preserving paragraph properties (alignment, style, etc.).
    Word stores these in w:pPr; removing it causes formatting like centering/bold styles to be lost.
    """
    p = paragraph._p
    ppr = p.pPr  # may be None
    for child in list(p):
        if ppr is not None and child is ppr:
            continue
        p.remove(child)


def _set_paragraph_content(paragraph, text, *, default_bold: bool = False):
    """Set paragraph to text while preserving paragraph formatting."""
    _clear_paragraph_runs_preserve_props(paragraph)
    if text:
        _add_runs_with_bold_markup(paragraph, text, default_bold=default_bold)


def _set_paragraph_content_with_line_breaks(paragraph, text, *, default_bold: bool = False):
    """Set paragraph content so each line is followed by a Word line break (so first line is not lost)."""
    from docx.enum.text import WD_BREAK
    _clear_paragraph_runs_preserve_props(paragraph)
    if not text:
        return
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if i > 0:
            paragraph.add_run().add_break(WD_BREAK.LINE)
        _add_runs_with_bold_markup(paragraph, line, default_bold=default_bold)


# Placeholder you can put anywhere in the template to force a new page: use a paragraph containing
# only {{ start_new_page }} (whitespace allowed). That paragraph is replaced with an explicit page break.
START_NEW_PAGE_PLACEHOLDER = "{{ start_new_page }}"
COURSE_TYPE_BLOCK_PLACEHOLDER = "{{ course_type_block }}"


def _normalize_placeholder_text(text):
    """Collapse whitespace so we can match placeholders even with extra spaces/newlines."""
    return " ".join((text or "").split())


def _replace_in_paragraph(paragraph, context, images, image_widths=None):
    """
    Replace {{ key }} in this paragraph with context.get(key, '').
    Placeholders may be {{key}} or {{ key }}; spacing inside the braces is flexible.
    If the paragraph contains an image placeholder (key in images), replace that
    placeholder with an inline image and leave other text.
    If the paragraph contains only {{ start_new_page }}, replace with an explicit page break run.
    Only modifies the paragraph if it actually contained a placeholder (avoids wiping logo/images).
    """
    full_text = "".join(r.text for r in paragraph.runs)
    # If template paragraph was bold, keep new text bold by default.
    default_bold = False
    try:
        bold_runs = [r.bold for r in paragraph.runs if (r.text or "").strip()]
        default_bold = any(b is True for b in bold_runs)
    except Exception:
        default_bold = False
    normalized = _normalize_placeholder_text(full_text)
    # Course type block: replace with label + checkboxes (with line breaks); always show at least the label
    if (
        _placeholder_regex("course_type_block").search(full_text)
        or COURSE_TYPE_BLOCK_PLACEHOLDER in full_text
        or normalized == COURSE_TYPE_BLOCK_PLACEHOLDER
    ):
        value = (context.get("course_type_block") or "Course Type: (Tick all that applies)").strip()
        if not value:
            value = "Course Type: (Tick all that applies)"
        _set_paragraph_content_with_line_breaks(paragraph, value, default_bold=default_bold)
        return
    if re.fullmatch(r"\s*\{\{\s*start_new_page\s*\}\}\s*", full_text or "", flags=re.DOTALL) or normalized == START_NEW_PAGE_PLACEHOLDER:
        # Clear paragraph and insert an explicit page break (more reliable than page_break_before)
        from docx.enum.text import WD_BREAK
        _clear_paragraph_runs_preserve_props(paragraph)
        run = paragraph.add_run()
        run.add_break(WD_BREAK.PAGE)
        return
    had_placeholder = False
    images = images or {}
    image_widths = image_widths or {}

    # Replace text placeholders (longer keys first so e.g. pc_coverage_remarks before pc_coverage).
    # When this paragraph has no image placeholders, edit runs in place so template fonts/styles
    # on placeholders are preserved on the filled values.
    text_items = [(k, v) for k, v in context.items() if k not in images]
    if not _paragraph_contains_any_image_placeholder(full_text, images):
        _replace_text_placeholders_preserving_runs(paragraph, context, images)
        return

    for key, value in sorted(text_items, key=lambda kv: len(kv[0]), reverse=True):
        rx = _placeholder_regex(key)
        if rx.search(full_text):
            full_text = rx.sub(str(value or ""), full_text)
            had_placeholder = True

    # Replace image placeholders (support multiple in one paragraph, e.g. dual signatures)
    image_matches = []
    for key in images:
        for m in _placeholder_regex(key).finditer(full_text):
            image_matches.append((m.start(), m.end(), key))
    if image_matches:
        image_matches.sort(key=lambda item: item[0])
        _clear_paragraph_runs_preserve_props(paragraph)
        pos = 0
        from docx.shared import Inches
        for start, end, key in image_matches:
            if start > pos:
                segment = full_text[pos:start]
                if segment:
                    paragraph.add_run(segment)
            image_bytes = images.get(key) or b""
            if image_bytes:
                try:
                    stream = io.BytesIO(image_bytes)
                    run = paragraph.add_run()
                    width = image_widths.get(key) or Inches(2)
                    run.add_picture(stream, width=width)
                except Exception:
                    paragraph.add_run(" [Signature] ")
            pos = end
        if pos < len(full_text):
            trailing = full_text[pos:]
            if trailing:
                paragraph.add_run(trailing)
        return

    # Only set paragraph content if we actually replaced a placeholder (preserves logo/other content)
    if had_placeholder:
        if "\n" in full_text:
            _set_paragraph_content_with_line_breaks(paragraph, full_text, default_bold=default_bold)
        else:
            _set_paragraph_content(paragraph, full_text, default_bold=default_bold)


def _load_document(path):
    from docx import Document
    return Document(str(path))


def _load_document_from_bytes(data):
    """Load a Document from bytes (e.g. after fill_docx_by_cell_map)."""
    from docx import Document
    return Document(io.BytesIO(data))


def replace_placeholders_in_docx(doc_bytes, context, images=None, image_widths=None):
    """
    Load a .docx from bytes, replace all {{ key }} with context[key] (and insert
    images for keys in images), then return the modified document as bytes.
    Use after fill_docx_by_cell_map to support placeholders like {{ prepared_by_block }}.
    """
    doc = _load_document_from_bytes(doc_bytes)
    replace_placeholders_in_document(doc, context, images, image_widths=image_widths)
    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


def replace_placeholders_in_document(doc, context, images=None, image_widths=None):
    """Replace all {{ key }} in the document with context[key]. Modifies doc in place."""
    images = images or {}
    for paragraph in _iter_paragraphs(doc):
        _replace_in_paragraph(paragraph, context, images, image_widths=image_widths)


def fill_docx_template(template_path, context, images=None):
    """
    Load a .docx from template_path, replace all {{ key }} with context[key],
    and insert images for keys in images. Returns document bytes.

    template_path: pathlib.Path or str (file must exist).
    context: dict of placeholder_name -> str (or number). Use "" for empty.
    images: dict of placeholder_name -> bytes (image data). Those keys should
            appear in the template as {{ placeholder_name }} in their own paragraph
            (or with surrounding text; the placeholder is removed and image inserted).
    """
    path = Path(template_path)
    if not path.exists():
        raise FileNotFoundError(f"Template not found: {path}")
    doc = _load_document(path)
    images = images or {}

    for paragraph in _iter_paragraphs(doc):
        _replace_in_paragraph(paragraph, context, images)

    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


def get_template_path(relative_or_absolute_path, base_dir):
    """Resolve template path: if relative, join with base_dir."""
    p = Path(relative_or_absolute_path)
    if p.is_absolute():
        return p
    return Path(base_dir) / p


def _set_cell_label_value(cell, label, value):
    """Set cell to 'Label' (bold) + separator + value. Label is always a separate run so it is never lost.
    If label already contains ': ', only a space is added after it; otherwise ': ' is added.
    Value can contain newlines; they are output as Word line breaks."""
    if not cell.paragraphs:
        return
    for para in cell.paragraphs:
        for child in list(para._p):
            para._p.remove(child)
    lbl = (label or "").strip()
    if lbl:
        sep = " " if ": " in lbl else ": "
        run_bold = cell.paragraphs[0].add_run(lbl + sep)
        run_bold.bold = True
    val = str(value).strip() if value else ""
    if val:
        from docx.enum.text import WD_BREAK
        para = cell.paragraphs[0]
        for i, line in enumerate(val.split("\n")):
            if i > 0:
                para.add_run().add_break(WD_BREAK.LINE)
            run = para.add_run(line)
            run.bold = False


def _set_cell_text(cell, text, preserve_bold=False, force_bold=False):
    """Set cell content to the given text. Clears all paragraphs in the cell so no template leftover remains.
    Newlines in text are output as Word line breaks so multi-line content (e.g. label + checkboxes) displays correctly.
    If preserve_bold is True, the new run keeps the bold state of the first run that was in the cell.
    If force_bold is True, the new run is set to bold (e.g. for headers)."""
    if not cell.paragraphs:
        return
    bold = False
    if force_bold:
        bold = True
    elif preserve_bold and cell.paragraphs[0].runs:
        try:
            bold = cell.paragraphs[0].runs[0].bold
            if bold is None:
                bold = False
        except Exception:
            pass
    # Clear every paragraph in the cell (template may have multiple paragraphs/lines)
    for para in cell.paragraphs:
        for child in list(para._p):
            para._p.remove(child)
    s = str(text) if text else ""
    if not s:
        return
    # Use Word line breaks so multi-line content (e.g. label then checkboxes) displays correctly
    from docx.enum.text import WD_BREAK
    para = cell.paragraphs[0]
    lines = s.split("\n")
    for i, line in enumerate(lines):
        if i > 0:
            para.add_run().add_break(WD_BREAK.LINE)
        run = para.add_run(line)
        if bold and i == 0:
            run.bold = True


def _set_cell_image(cell, image_bytes):
    """Replace the first paragraph of a cell with an inline image."""
    if not cell.paragraphs:
        return
    from docx.shared import Inches
    p = cell.paragraphs[0]._p
    for child in list(p):
        p.remove(child)
    try:
        run = cell.paragraphs[0].add_run()
        run.add_picture(io.BytesIO(image_bytes), width=Inches(2))
    except Exception:
        cell.paragraphs[0].add_run(" [Signature] ")


def fill_docx_by_cell_map(template_path, context, images, cell_map):
    """
    Load a .docx template and fill cells according to cell_map. No placeholders.
    Keeps header/footer and all layout; only the specified cells are updated.

    cell_map: list of (table_ix, row_ix, cell_ix, key) or (table_ix, row_ix, cell_ix, key, label).
      key = string -> set cell text to context[key]. If label is provided (5-tuple), use "label: value".
      key = ("image", name) -> set cell to image from images[name].
    """
    path = Path(template_path)
    if not path.exists():
        raise FileNotFoundError(f"Template not found: {path}. Put your CDP template (e.g. DBMS CDP Sem 68 (2).docx) at CDP_DOCX_TEMPLATE_PATH.")
    doc = _load_document(path)
    images = images or {}
    tables = doc.tables
    for item in cell_map:
        if len(item) < 4:
            continue
        ti, ri, ci, key = item[0], item[1], item[2], item[3]
        label = item[4] if len(item) >= 5 else None
        if ti >= len(tables):
            continue
        table = tables[ti]
        if ri >= len(table.rows):
            continue
        row = table.rows[ri]
        if ci >= len(row.cells):
            continue
        cell = row.cells[ci]
        if isinstance(key, (list, tuple)) and len(key) == 2 and key[0] == "image":
            img_key = key[1]
            if img_key in images and images[img_key]:
                _set_cell_image(cell, images[img_key])
        else:
            val = context.get(key, "")
            if val is None:
                val = ""
            text = str(val).strip()
            if label:
                _set_cell_label_value(cell, label, text)
            else:
                force_bold_first_line = key == "course_type_display"
                _set_cell_text(cell, text, preserve_bold=False, force_bold=force_bold_first_line)
    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()
