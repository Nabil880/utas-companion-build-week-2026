from __future__ import annotations

import csv
from dataclasses import dataclass
from io import StringIO

from django.template.loader import render_to_string
from django.utils import timezone

from apps.final_results.calculations import (
    ROUNDING_POLICY_LABEL,
    calculate_offering_results,
    get_active_theory_components,
    summarize_result_distribution,
)
from apps.final_results.reporting import build_merged_report_context
from apps.final_results.services import ensure_assessment_scheme
from apps.final_results.student_marks_list_docx import (
    build_student_marks_list_docx_dataset,
    render_student_marks_list_docx,
    student_marks_list_docx_filename,
)


THEORY_MARKS_ENTRY_EXPORT_KIND = "theory_marks_entry"
MERGED_REPORT_EXPORT_KIND = "merged_report"
STUDENT_MARKS_LIST_EXPORT_KIND = "student_marks_list"

EXPORT_FORMAT_CSV = "csv"
EXPORT_FORMAT_HTML = "html"
EXPORT_FORMAT_DOCX = "docx"

ARTIFACT_TYPE_THEORY_MARKS_ENTRY_CSV = "FINAL_RESULTS_THEORY_MARKS_ENTRY_CSV"
ARTIFACT_TYPE_MERGED_REPORT_HTML = "FINAL_RESULTS_MERGED_REPORT_HTML"
ARTIFACT_TYPE_STUDENT_MARKS_LIST_DOCX = "FINAL_RESULTS_STUDENT_MARKS_LIST_DOCX"


@dataclass(frozen=True)
class FinalResultsExport:
    kind: str
    filename: str
    content_type: str
    artifact_type: str
    body: bytes


def _safe_slug(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in (value or ""))
    return cleaned.strip("_") or "final_results"


def _export_basename(offering) -> str:
    return "_".join(
        [
            _safe_slug(offering.course.code),
            _safe_slug(offering.semester),
            _safe_slug(offering.academic_year),
        ]
    )


def build_offering_export_dataset(offering) -> dict:
    scheme = ensure_assessment_scheme(offering)
    active_theory_components = get_active_theory_components(scheme)
    result_rows = calculate_offering_results(offering)
    roster = list(
        offering.roster_entries.select_related("theory_marks")
        .order_by("section_number", "student_number", "id")
    )
    result_by_roster_id = {row.roster_entry.id: row for row in result_rows}

    rows: list[dict] = []
    for roster_entry in roster:
        theory_marks = getattr(roster_entry, "theory_marks", None)
        result = result_by_roster_id.get(roster_entry.id)
        component_values: list[dict] = []
        for component in active_theory_components:
            value = getattr(theory_marks, component.field_name, None) if theory_marks else None
            component_values.append(
                {
                    "label": component.label,
                    "field_name": component.field_name,
                    "value": "" if value is None else str(value),
                }
            )
        rows.append(
            {
                "roster_entry": roster_entry,
                "component_values": component_values,
                "result": result,
            }
        )

    return {
        "offering": offering,
        "scheme": scheme,
        "active_theory_components": active_theory_components,
        "rows": rows,
        "distribution": summarize_result_distribution(result_rows),
        "merged_report": build_merged_report_context(offering, summarize_result_distribution(result_rows)),
        "generated_at": timezone.localtime(),
        "rounding_policy_label": ROUNDING_POLICY_LABEL,
    }


def build_theory_marks_entry_export(offering) -> FinalResultsExport:
    dataset = build_offering_export_dataset(offering)
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(["Course code", offering.course.code])
    writer.writerow(["Course title", offering.course.title])
    writer.writerow(["Semester", offering.semester])
    writer.writerow(["Academic year", offering.academic_year])
    writer.writerow(["Course type", f"Type {dataset['scheme'].get('course_type', {}).get('type_no') or '—'}"])
    writer.writerow(["Generated at", dataset["generated_at"].strftime("%Y-%m-%d %H:%M:%S")])
    writer.writerow(["Rounding policy", dataset["rounding_policy_label"]])
    writer.writerow([])

    header = ["S No", "Sec.No", "STUDENT ID", "Student's Name"]
    header.extend(component.label for component in dataset["active_theory_components"])
    header.extend(["Lab total", "Final total", "Final grade"])
    writer.writerow(header)

    for index, row in enumerate(dataset["rows"], start=1):
        result = row["result"]
        values = [
            index,
            row["roster_entry"].section_number or "",
            row["roster_entry"].student_number,
            row["roster_entry"].student_name,
        ]
        values.extend(component["value"] for component in row["component_values"])
        values.extend(
            [
                "" if result is None else str(result.lab_total),
                "" if result is None or not result.is_ready else str(result.final_total),
                "" if result is None else result.final_grade,
            ]
        )
        writer.writerow(values)

    body = out.getvalue().encode("utf-8-sig")
    basename = _export_basename(offering)
    return FinalResultsExport(
        kind=THEORY_MARKS_ENTRY_EXPORT_KIND,
        filename=f"{basename}_theory_marks_entry.csv",
        content_type="text/csv; charset=utf-8",
        artifact_type=ARTIFACT_TYPE_THEORY_MARKS_ENTRY_CSV,
        body=body,
    )


def build_merged_report_export(offering) -> FinalResultsExport:
    dataset = build_offering_export_dataset(offering)
    html = render_to_string(
        "final_results/exports/merged_report.html",
        {
            **dataset,
            "title": f"STUDENT MARKS REPORT · {offering.course.code}",
        },
    )
    basename = _export_basename(offering)
    return FinalResultsExport(
        kind=MERGED_REPORT_EXPORT_KIND,
        filename=f"{basename}_merged_report.html",
        content_type="text/html; charset=utf-8",
        artifact_type=ARTIFACT_TYPE_MERGED_REPORT_HTML,
        body=html.encode("utf-8"),
    )


def build_student_marks_list_export(offering) -> FinalResultsExport:
    dataset = build_student_marks_list_docx_dataset(offering)
    body = render_student_marks_list_docx(dataset)
    return FinalResultsExport(
        kind=STUDENT_MARKS_LIST_EXPORT_KIND,
        filename=student_marks_list_docx_filename(offering),
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        artifact_type=ARTIFACT_TYPE_STUDENT_MARKS_LIST_DOCX,
        body=body,
    )
