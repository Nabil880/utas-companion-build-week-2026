"""
Inspect the CDP .docx template and print its structure (tables, rows, cells with text).
Use this to build the cell mapping so Generate Docx fills the template exactly.

1. Copy your template (e.g. DBMS CDP Sem 68 (2).docx) to media/cdp_templates/cdp_template.docx
2. Run: python manage.py inspect_cdp_docx
3. Share the output so the (table, row, cell) -> field mapping can be added to code.
"""
from pathlib import Path

from django.core.management.base import BaseCommand
from django.conf import settings

from docx import Document


def get_template_path():
    path = getattr(settings, "CDP_DOCX_TEMPLATE_PATH", "media/cdp_templates/cdp_template.docx")
    p = Path(path)
    if not p.is_absolute():
        p = Path(settings.BASE_DIR) / p
    return p


class Command(BaseCommand):
    help = "Inspect CDP docx template: print tables and cell contents for building the fill mapping."

    def add_arguments(self, parser):
        parser.add_argument(
            "path",
            nargs="?",
            default=None,
            help="Optional path to .docx file (default: CDP_DOCX_TEMPLATE_PATH).",
        )

    def handle(self, *args, **options):
        path_arg = options.get("path")
        if path_arg:
            path = Path(path_arg)
        else:
            path = get_template_path()
        if not path.exists():
            self.stdout.write(self.style.ERROR(f"Template not found: {path}"))
            self.stdout.write("Copy your template (e.g. DBMS CDP Sem 68 (2).docx) to media/cdp_templates/cdp_template.docx")
            return
        doc = Document(str(path))
        self.stdout.write(f"# Template: {path.name}\n")
        # Body paragraphs before any table
        for i, p in enumerate(doc.paragraphs):
            text = (p.text or "").strip()
            if text:
                self.stdout.write(f"Paragraph {i}: {repr(text[:80])}{'...' if len(text) > 80 else ''}")
        # Tables
        for ti, table in enumerate(doc.tables):
            rows = list(table.rows)
            self.stdout.write(f"\nTable {ti} ({len(rows)} rows, {len(rows[0].cells) if rows else 0} cols)")
            for ri, row in enumerate(rows):
                for ci, cell in enumerate(row.cells):
                    text = (cell.text or "").strip().replace("\n", " ")
                    if text:
                        self.stdout.write(f"  [{ti},{ri},{ci}]: {repr(text[:70])}{'...' if len(text) > 70 else ''}")
        # Headers (e.g. logo) - we don't modify these
        for si, section in enumerate(doc.sections):
            for pi, p in enumerate(section.header.paragraphs):
                if (p.text or "").strip():
                    self.stdout.write(f"\nHeader section {si} paragraph {pi}: {repr((p.text or '').strip()[:60])}")
        self.stdout.write("\nDone. Use (table_ix, row_ix, cell_ix) above to build CDP_TEMPLATE_CELL_MAP in cdp_docx.py")
