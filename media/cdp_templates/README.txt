Put your approved CDP Word template here as:
  cdp_template.docx

(e.g. copy "DBMS CDP Sem 68 (2).docx" to cdp_template.docx)

Then run: python manage.py inspect_cdp_docx
and add the (table, row, cell) -> field mapping to CDP_TEMPLATE_CELL_MAP in apps/cdp_builder/cdp_docx.py.

See docs/cdp_docx_placeholders.md for context keys and setup.
