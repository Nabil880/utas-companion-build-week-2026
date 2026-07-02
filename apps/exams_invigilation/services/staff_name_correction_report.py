"""PDF staff-name correction report for invigilation cycles (INVIG-1V)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from io import StringIO

from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameMatch,
    PdfExtractionRun,
    StaffDutyChartRow,
)
from apps.exams_invigilation.services.staff_alias_services import is_fragment_quarantined_name
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key


@dataclass
class CorrectionReportRow:
    pdf_name: str
    db_name: str
    email: str


@dataclass
class CorrectionReportSection:
    title: str
    rows: list[CorrectionReportRow] = field(default_factory=list)


@dataclass
class StaffNameCorrectionReport:
    cycle_id: int
    cycle_title: str
    mapped_rows: list[CorrectionReportRow] = field(default_factory=list)
    suppressed_fragments: list[CorrectionReportRow] = field(default_factory=list)
    needs_manual_verification: list[CorrectionReportRow] = field(default_factory=list)


def _latest_run(cycle: InvigilationCycle) -> PdfExtractionRun | None:
    return cycle.extraction_runs.order_by("-run_number").first()


def _profile_for_raw_name(
    cycle: InvigilationCycle,
    raw_name: str,
    *,
    match_by_normalized: dict[str, InvigilationStaffNameMatch],
) -> tuple[str, str] | None:
    normalized = invigilator_identity_key(raw_name)
    record = match_by_normalized.get(normalized)
    if record and record.staff_profile_id:
        profile = record.staff_profile
        return profile.name, profile.email
    assignment = (
        InvigilationAssignment.objects.filter(cycle=cycle, staff_name_raw=raw_name)
        .exclude(staff_profile__isnull=True)
        .select_related("staff_profile")
        .first()
    )
    if assignment and assignment.staff_profile:
        return assignment.staff_profile.name, assignment.staff_profile.email
    return None


def _collect_distinct_raw_names(cycle: InvigilationCycle) -> list[str]:
    names: set[str] = set()
    for raw in InvigilationAssignment.objects.filter(cycle=cycle).exclude(staff_name_raw="").values_list(
        "staff_name_raw", flat=True
    ):
        names.add(raw.strip())
    latest_run = _latest_run(cycle)
    if latest_run:
        for raw in StaffDutyChartRow.objects.filter(extraction_run=latest_run).exclude(
            staff_name_raw=""
        ).values_list("staff_name_raw", flat=True):
            names.add(raw.strip())
    for raw in InvigilationStaffNameMatch.objects.filter(cycle=cycle).values_list("raw_name", flat=True):
        if raw:
            names.add(raw.strip())
    return sorted(names)


def build_staff_name_correction_report(cycle: InvigilationCycle) -> StaffNameCorrectionReport:
    report = StaffNameCorrectionReport(cycle_id=cycle.pk, cycle_title=cycle.display_title)
    match_by_normalized = {
        record.normalized_name: record
        for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle).select_related(
            "staff_profile"
        )
    }

    for raw_name in _collect_distinct_raw_names(cycle):
        record = match_by_normalized.get(invigilator_identity_key(raw_name))
        if is_fragment_quarantined_name(raw_name, record=record):
            report.suppressed_fragments.append(
                CorrectionReportRow(pdf_name=raw_name, db_name="—", email="—")
            )
            continue

        profile_info = _profile_for_raw_name(
            cycle, raw_name, match_by_normalized=match_by_normalized
        )
        if profile_info:
            db_name, email = profile_info
            report.mapped_rows.append(
                CorrectionReportRow(pdf_name=raw_name, db_name=db_name, email=email)
            )
            continue

        if record and record.status in {
            InvigilationStaffNameMatch.STATUS_PENDING,
            InvigilationStaffNameMatch.STATUS_AMBIGUOUS,
            InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
        }:
            report.needs_manual_verification.append(
                CorrectionReportRow(pdf_name=raw_name, db_name="—", email="—")
            )
            continue

        unmatched_assignment = InvigilationAssignment.objects.filter(
            cycle=cycle,
            staff_name_raw=raw_name,
            staff_profile__isnull=True,
        ).exists()
        if unmatched_assignment:
            report.needs_manual_verification.append(
                CorrectionReportRow(pdf_name=raw_name, db_name="—", email="—")
            )

    report.mapped_rows.sort(key=lambda row: (row.db_name.casefold(), row.pdf_name.casefold()))
    report.suppressed_fragments.sort(key=lambda row: row.pdf_name.casefold())
    report.needs_manual_verification.sort(key=lambda row: row.pdf_name.casefold())
    return report


def _write_section(
    writer: csv.writer,
    *,
    title: str,
    rows: list[CorrectionReportRow],
    numbered: bool = True,
) -> None:
    writer.writerow([title])
    if numbered:
        writer.writerow(["No.", "Staff name in invigilation duty PDF", "Correct staff name in UTAS Companion", "Email"])
    else:
        writer.writerow(["Staff name in invigilation duty PDF", "Correct staff name in UTAS Companion", "Email"])
    if not rows:
        writer.writerow(["—", "None", "", ""])
        return
    for index, row in enumerate(rows, start=1):
        if numbered:
            writer.writerow([index, row.pdf_name, row.db_name, row.email])
        else:
            writer.writerow([row.pdf_name, row.db_name, row.email])
    writer.writerow([])


def export_staff_name_correction_report_csv(cycle: InvigilationCycle) -> str:
    report = build_staff_name_correction_report(cycle)
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["PDF Staff Name Correction Report"])
    writer.writerow(["Cycle", report.cycle_title])
    writer.writerow([])
    _write_section(writer, title="Mapped staff names", rows=report.mapped_rows, numbered=True)
    _write_section(
        writer,
        title="Suppressed parser fragments",
        rows=report.suppressed_fragments,
        numbered=False,
    )
    _write_section(
        writer,
        title="Needs manual verification",
        rows=report.needs_manual_verification,
        numbered=False,
    )
    return buffer.getvalue()
