from __future__ import annotations

import io

from apps.final_results.calculations import (
    calculate_offering_results,
    get_active_theory_components,
    row_has_lab_gaps,
)
from apps.final_results.reporting import report_metadata_defaults
from apps.final_results.services import ensure_assessment_scheme


def _safe_slug(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in (value or ""))
    return cleaned.strip("_") or "final_results"


def _disp(value) -> str:
    return "—" if value is None else str(value)


def build_student_marks_list_docx_dataset(offering) -> dict:
    """Rows and header fields for the student-facing marks list DOCX."""
    scheme = ensure_assessment_scheme(offering)
    active_theory = get_active_theory_components(scheme)
    lab_enabled = bool(scheme.get("lab_enabled")) and bool(
        ((scheme.get("components") or {}).get("lab") or {}).get("enabled")
    )
    test1_enabled = any(c.key == "test1" for c in active_theory)
    mid_enabled = any(c.key == "mid" for c in active_theory)

    result_rows = calculate_offering_results(offering)
    result_by_id = {r.roster_entry.id: r for r in result_rows}
    theory_labels = {component.label for component in active_theory}
    meta = report_metadata_defaults(offering)

    roster = list(
        offering.roster_entries.select_related("theory_marks", "lab_marks")
        .order_by("section_number", "student_number", "id")
    )

    rows: list[dict] = []
    for idx, roster_entry in enumerate(roster, start=1):
        theory_marks = getattr(roster_entry, "theory_marks", None)
        computed = result_by_id.get(roster_entry.id)

        test1_value = (
            _disp(getattr(theory_marks, "test1_mark", None) if theory_marks else None)
            if test1_enabled
            else "—"
        )
        mid_value = (
            _disp(getattr(theory_marks, "mid_mark", None) if theory_marks else None)
            if mid_enabled
            else "—"
        )

        if lab_enabled:
            if computed is not None and not row_has_lab_gaps(computed, theory_labels):
                lab_total_value = str(computed.lab_total)
            else:
                lab_total_value = "—"
        else:
            lab_total_value = "—"

        if computed is not None and computed.is_ready:
            total_value = str(computed.final_total)
        else:
            total_value = "—"

        rows.append(
            {
                "s_no": idx,
                "section": roster_entry.section_number or "—",
                "student_id": roster_entry.student_number,
                "student_name": roster_entry.student_name,
                "test1": test1_value,
                "mid": mid_value,
                "lab_total": lab_total_value,
                "total": total_value,
            }
        )

    return {
        "course_title": offering.course.title or "",
        "course_code": offering.course.code or "",
        "section_label": meta["section_label"] or "—",
        "semester": offering.semester or "",
        "academic_year": offering.academic_year or "",
        "semester_label_display": meta["semester_label_display"] or offering.semester or "—",
        "academic_year_display": meta["academic_year_display"] or offering.academic_year or "—",
        "lab_enabled": lab_enabled,
        "rows": rows,
    }


def student_marks_list_docx_filename(offering) -> str:
    meta = report_metadata_defaults(offering)
    section_raw = (meta.get("section_label") or "").strip() or "1"
    section_slug = _safe_slug(section_raw)
    if not section_slug.lower().startswith("section"):
        section_slug = f"Section{section_slug}"
    title_slug = _safe_slug(offering.course.title or offering.course.code)
    semester_slug = _safe_slug(offering.semester)
    year_part = (offering.academic_year or "").split("-", 1)[0].strip()
    year_slug = _safe_slug(year_part or offering.academic_year)
    return f"{title_slug}_{section_slug}_{semester_slug}_{year_slug}_Student_Marks.docx"


def render_student_marks_list_docx(dataset: dict) -> bytes:
    try:
        from docx import Document
    except ImportError as e:
        raise ImportError(
            "Student marks list DOCX export requires python-docx. Add python-docx to requirements and rebuild."
        ) from e

    doc = Document()
    doc.add_heading("Student marks list", level=1)

    course_line = dataset["course_title"]
    if dataset.get("course_code"):
        course_line = f"{dataset['course_code']} — {course_line}"
    doc.add_paragraph(f"Course: {course_line}")
    doc.add_paragraph(f"Section: {dataset['section_label']}")
    doc.add_paragraph(
        f"Semester: {dataset['semester_label_display']} · Academic year: {dataset['academic_year_display']}"
    )

    headers = [
        "S No",
        "Section",
        "Student ID",
        "Student Name",
        "Test 1 / Assignment",
        "Mid",
        "Lab Total",
        "Total",
    ]
    table = doc.add_table(rows=1 + len(dataset["rows"]), cols=len(headers))
    table.style = "Table Grid"

    header_cells = table.rows[0].cells
    for col_idx, label in enumerate(headers):
        header_cells[col_idx].text = label

    for row_idx, row in enumerate(dataset["rows"], start=1):
        cells = table.rows[row_idx].cells
        values = [
            str(row["s_no"]),
            str(row["section"]),
            str(row["student_id"]),
            str(row["student_name"]),
            str(row["test1"]),
            str(row["mid"]),
            str(row["lab_total"]),
            str(row["total"]),
        ]
        for col_idx, value in enumerate(values):
            cells[col_idx].text = value

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
