"""Tests for placeholder replacement preserving Word run formatting."""

from __future__ import annotations

import io
import tempfile
from pathlib import Path

from django.test import SimpleTestCase
from docx import Document

from apps.cdp_builder.docx_template_engine import fill_docx_template


class DocxTemplateEngineFormattingTests(SimpleTestCase):
    def test_placeholder_replacement_keeps_bold_when_placeholder_run_is_bold(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "tpl.docx"
            doc = Document()
            p = doc.add_paragraph()
            p.add_run("Hello ")
            r = p.add_run("{{ recipient_name }}")
            r.bold = True
            p.add_run(" tail")
            doc.save(tmp)
            out = fill_docx_template(tmp, {"recipient_name": "Jamie"})
            doc2 = Document(io.BytesIO(out))

            full = "".join(r.text for r in doc2.paragraphs[0].runs)
            self.assertIn("Jamie", full)
            bold_run_texts = [r.text for r in doc2.paragraphs[0].runs if r.bold is True]
            self.assertTrue(any("Jamie" in t for t in bold_run_texts))
