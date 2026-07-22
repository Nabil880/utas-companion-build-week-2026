from __future__ import annotations

import io


def _initials(name: str) -> str:
    parts = [p.strip() for p in (name or "").replace("-", " ").split() if p.strip()]
    if not parts:
        return ""

    # Oman naming convention: tribal/family name often appears as "Al <Tribe>" at the end.
    # For initials, we omit the trailing "Al <Word>" pair (e.g., "Al Toubi").
    if len(parts) >= 2 and parts[-2].lower() == "al":
        parts = parts[:-2]
        if not parts:
            return ""

    if len(parts) == 1:
        return parts[0][:2].upper()

    # Prefer up to the first three given-name initials.
    letters = [p[0].upper() for p in parts[:3] if p]
    return "".join(letters)


def stamp_exam_paper_initials(
    pdf_bytes: bytes,
    *,
    moderator_name: str,
    program_coordinator_name: str,
) -> bytes:
    """
    Return a new PDF with initials stamped in the footer:
    - Page 1: moderator initials near left footer label, PC initials near right footer label.
    - Page 2+: moderator initials near right footer label.
    """
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.units import inch
    from reportlab.pdfgen import canvas

    mod_init = _initials(moderator_name)
    pc_init = _initials(program_coordinator_name)

    reader = PdfReader(io.BytesIO(pdf_bytes))
    writer = PdfWriter()

    for i, page in enumerate(reader.pages):
        width = float(page.mediabox.width)
        height = float(page.mediabox.height)

        overlay_buf = io.BytesIO()
        c = canvas.Canvas(overlay_buf, pagesize=(width, height))
        # Slightly larger so it matches typical footer templates.
        c.setFont("Helvetica", 11)

        # Positioning:
        # Many templates already print the labels ("Moderator Initial:", "PC Initial:")
        # on the footer. We stamp only the initials near where the blanks typically are.
        y_cover = 0.45 * inch
        y_rest = 0.53 * inch

        # Cover page: mod initials on left, PC initials on right.
        if i == 0:
            # After "Moderator Initial:" label. Tuned to sit closer to the left blank
            # (cover page has two footer fields).
            c.drawString(5.30 * inch, y_cover, mod_init)
            # Right footer: write PC initials right-aligned near the margin.
            c.drawRightString(width - 1.00 * inch, y_cover, pc_init)
        else:
            # Subsequent pages: stamp moderator initials on the right footer.
            c.drawRightString(width - 1.00 * inch, y_rest, mod_init)
        c.showPage()
        c.save()

        overlay_reader = PdfReader(io.BytesIO(overlay_buf.getvalue()))
        page.merge_page(overlay_reader.pages[0])
        writer.add_page(page)

    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
