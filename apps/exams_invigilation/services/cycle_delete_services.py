from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth.models import AbstractBaseUser
from django.core.files.storage import default_storage
from django.db import transaction

from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.models import (
    ExamDuty,
    ExamSession,
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationDutyLedgerEntry,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
    PdfExtractionIssue,
    PdfExtractionRun,
    StaffDutyChartCell,
    StaffDutyChartRow,
)


@dataclass
class CycleDeleteCounts:
    extraction_runs: int = 0
    extraction_issues: int = 0
    exam_sessions: int = 0
    exam_duties: int = 0
    assignments: int = 0
    staff_name_matches: int = 0
    chart_rows: int = 0
    chart_cells: int = 0
    duty_ledger_entries: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "extraction_runs": self.extraction_runs,
            "extraction_issues": self.extraction_issues,
            "exam_sessions": self.exam_sessions,
            "exam_duties": self.exam_duties,
            "assignments": self.assignments,
            "staff_name_matches": self.staff_name_matches,
            "chart_rows": self.chart_rows,
            "chart_cells": self.chart_cells,
            "duty_ledger_entries": self.duty_ledger_entries,
        }


@dataclass
class CycleDeleteResult:
    ok: bool = False
    message: str = ""
    deleted_counts: CycleDeleteCounts = field(default_factory=CycleDeleteCounts)
    saved_corrections_preserved_count: int = 0
    source_cycle_corrections_cleared: int = 0


def count_cycle_delete_targets(cycle: InvigilationCycle) -> CycleDeleteCounts:
    return CycleDeleteCounts(
        extraction_runs=PdfExtractionRun.objects.filter(cycle=cycle).count(),
        extraction_issues=PdfExtractionIssue.objects.filter(extraction_run__cycle=cycle).count(),
        exam_sessions=ExamSession.objects.filter(cycle=cycle).count(),
        exam_duties=ExamDuty.objects.filter(cycle=cycle).count(),
        assignments=InvigilationAssignment.objects.filter(cycle=cycle).count(),
        staff_name_matches=InvigilationStaffNameMatch.objects.filter(cycle=cycle).count(),
        chart_rows=StaffDutyChartRow.objects.filter(extraction_run__cycle=cycle).count(),
        chart_cells=StaffDutyChartCell.objects.filter(chart_row__extraction_run__cycle=cycle).count(),
        duty_ledger_entries=InvigilationDutyLedgerEntry.objects.filter(cycle=cycle).count(),
    )


def _corrections_preserved_count(cycle: InvigilationCycle) -> int:
    return InvigilationStaffNameAlias.objects.filter(unit=cycle.unit, branch=cycle.branch).count()


def _source_cycle_corrections_count(cycle: InvigilationCycle) -> int:
    return InvigilationStaffNameAlias.objects.filter(source_cycle=cycle).count()


def _delete_pdf_file(pdf_path: str) -> None:
    if pdf_path and default_storage.exists(pdf_path):
        default_storage.delete(pdf_path)


@transaction.atomic
def delete_invigilation_cycle(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    reason: str = "",
) -> CycleDeleteResult:
    """Remove a cycle and all cycle-scoped duty data; preserve calibration and staff records."""
    deleted_counts = count_cycle_delete_targets(cycle)
    saved_corrections_preserved_count = _corrections_preserved_count(cycle)
    source_cycle_corrections_cleared = _source_cycle_corrections_count(cycle)

    snapshot = {
        "cycle_id": cycle.pk,
        "title": cycle.display_title,
        "unit": cycle.unit,
        "branch": cycle.branch,
        "academic_year": cycle.academic_year,
        "semester": cycle.semester,
        "exam_type": cycle.exam_type,
        "was_published": cycle.is_published,
        "reason": (reason or "").strip(),
        "deleted_counts": deleted_counts.as_dict(),
        "saved_corrections_preserved_count": saved_corrections_preserved_count,
        "source_cycle_corrections_cleared": source_cycle_corrections_cleared,
        "actor_username": getattr(user, "username", ""),
    }
    cycle_id = cycle.pk
    pdf_path = cycle.source_pdf.name if cycle.source_pdf else ""

    log_invigilation(
        user,
        "INVIGILATION_CYCLE_DELETED",
        "InvigilationCycle",
        cycle_id,
        after=snapshot,
    )

    cycle.delete()

    if pdf_path:
        transaction.on_commit(lambda path=pdf_path: _delete_pdf_file(path))

    return CycleDeleteResult(
        ok=True,
        deleted_counts=deleted_counts,
        saved_corrections_preserved_count=saved_corrections_preserved_count,
        source_cycle_corrections_cleared=source_cycle_corrections_cleared,
    )
