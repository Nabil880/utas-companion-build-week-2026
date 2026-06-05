"""
One-off maintenance: fix Student Marks Report DOCX template placeholders.

The bundled template had grade_count_a / grade_percent_a duplicated in every column;
docxtpl then rendered the same value 12 times.

Run from repo root:
  python scripts/patch_student_marks_docx_template.py

Optionally set STUDENT_MARKS_DOCX to override path.
"""
from __future__ import annotations

import io
import os
import sys
import zipfile
from pathlib import Path

COUNT_KEYS = [
    "grade_count_a",
    "grade_count_a_minus",
    "grade_count_b_plus",
    "grade_count_b",
    "grade_count_b_minus",
    "grade_count_c_plus",
    "grade_count_c",
    "grade_count_c_minus",
    "grade_count_d_plus",
    "grade_count_d",
    "grade_count_f",
    "grade_count_fw",
]
PERCENT_KEYS = [k.replace("grade_count_", "grade_percent_") for k in COUNT_KEYS]

def _sig_paragraphs_xml() -> str:
    """Minimal OOXML paragraphs with docxtpl placeholders (match reporting.build_student_marks_report_context sig_ctx)."""
    lines = [
        '<w:p><w:r><w:t xml:space="preserve">Approvals</w:t></w:r></w:p>',
        "<w:p>"
        '<w:r><w:t xml:space="preserve">{{ lecturer_signature_role }} — Name: </w:t></w:r>'
        "<w:r><w:t>{{ lecturer_signature_name }}</w:t></w:r>"
        '<w:r><w:t xml:space="preserve"> — Date: </w:t></w:r>'
        "<w:r><w:t>{{ lecturer_signature_date }}</w:t></w:r>"
        "</w:p>",
        "<w:p>"
        '<w:r><w:t xml:space="preserve">{{ ac_verifier_signature_role }} — Name: </w:t></w:r>'
        "<w:r><w:t>{{ ac_verifier_signature_name }}</w:t></w:r>"
        '<w:r><w:t xml:space="preserve"> — Date: </w:t></w:r>'
        "<w:r><w:t>{{ ac_verifier_signature_date }}</w:t></w:r>"
        "</w:p>",
        "<w:p>"
        '<w:r><w:t xml:space="preserve">{{ pc_signature_role }} — Name: </w:t></w:r>'
        "<w:r><w:t>{{ pc_signature_name }}</w:t></w:r>"
        '<w:r><w:t xml:space="preserve"> — Date: </w:t></w:r>'
        "<w:r><w:t>{{ pc_signature_date }}</w:t></w:r>"
        "</w:p>",
        "<w:p>"
        '<w:r><w:t xml:space="preserve">{{ hou_signature_role }} — Name: </w:t></w:r>'
        "<w:r><w:t>{{ hou_signature_name }}</w:t></w:r>"
        '<w:r><w:t xml:space="preserve"> — Date: </w:t></w:r>'
        "<w:r><w:t>{{ hou_signature_date }}</w:t></w:r>"
        "</w:p>",
    ]
    return "".join(lines)


def patch_document_xml(xml: str) -> str:
    n_a = xml.count("<w:t>grade_count_a</w:t>")
    n_p = xml.count("<w:t>grade_percent_a</w:t>")
    out = xml
    if n_a == 12 and n_p == 12:
        for key in COUNT_KEYS:
            out = out.replace("<w:t>grade_count_a</w:t>", f"<w:t>{key}</w:t>", 1)
        for key in PERCENT_KEYS:
            out = out.replace("<w:t>grade_percent_a</w:t>", f"<w:t>{key}</w:t>", 1)
    elif n_a != 0 or n_p != 0:
        print(f"Warning: expected 12 duplicate placeholders or 0 after patch; got count_a={n_a} count_p={n_p}", file=sys.stderr)

    # Idempotent: second run leaves approvals block unchanged
    if "ac_verifier_signature_name" not in out:
        insert = _sig_paragraphs_xml()
        pos = out.rfind("<w:sectPr")
        if pos == -1:
            raise RuntimeError("Could not find w:sectPr to insert approvals block")
        out = out[:pos] + insert + out[pos:]
    return out


def main() -> int:
    default = Path(__file__).resolve().parent.parent / "media" / "final_results" / "merged_report.docx.docx"
    path = Path(os.environ.get("STUDENT_MARKS_DOCX", str(default)))
    if not path.exists():
        print(f"Template not found: {path}", file=sys.stderr)
        return 1

    buf = path.read_bytes()
    zin = zipfile.ZipFile(io.BytesIO(buf), "r")
    out_buf = io.BytesIO()
    zout = zipfile.ZipFile(out_buf, "w", zipfile.ZIP_DEFLATED)
    for item in zin.infolist():
        data = zin.read(item.filename)
        if item.filename == "word/document.xml":
            text = data.decode("utf-8")
            text = patch_document_xml(text)
            data = text.encode("utf-8")
        zout.writestr(item, data)
    zout.close()
    zin.close()
    path.write_bytes(out_buf.getvalue())
    print(f"Patched {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
