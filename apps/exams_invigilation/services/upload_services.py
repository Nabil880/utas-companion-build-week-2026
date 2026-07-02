from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.models import (
    ExamDuty,
    ExamSession,
    InvigilationAssignment,
    InvigilationCycle,
    PdfExtractionIssue,
    PdfExtractionRun,
    StaffDutyChartCell,
    StaffDutyChartRow,
)
from apps.exams_invigilation.services.ledger_persistence_services import persist_duty_ledger_for_extraction
from apps.exams_invigilation.parser.duty_code_classifier import CLASS_REGULAR_EXAM_INDEX, normalize_duty_code
from apps.exams_invigilation.parser.pdf_invigilation_parser import parse_invigilation_pdf
from apps.exams_invigilation import permissions as perm


@dataclass
class UploadResult:
    ok: bool
    error_message: str = ""


@dataclass
class ExtractionResult:
    ok: bool
    run: PdfExtractionRun | None = None
    error_message: str = ""


def _clear_draft_schedule(cycle: InvigilationCycle) -> None:
    InvigilationAssignment.objects.filter(cycle=cycle, status=InvigilationAssignment.STATUS_DRAFT).delete()
    StaffDutyChartRow.objects.filter(extraction_run__cycle=cycle).delete()
    ExamDuty.objects.filter(cycle=cycle).delete()
    ExamSession.objects.filter(cycle=cycle).delete()


def _persist_chart_data(
    *,
    extraction_run: PdfExtractionRun,
    parse_result,
    duty_by_index: dict[str, ExamDuty],
) -> dict:
    chart_result = parse_result.chart_result
    reconciliation = parse_result.reconciliation_result
    if not chart_result:
        return {}

    chart_row_models: dict[str, StaffDutyChartRow] = {}
    linked_count = 0
    for row in chart_result.rows:
        model = StaffDutyChartRow.objects.create(
            extraction_run=extraction_run,
            serial_number=row.serial_number,
            staff_name_raw=row.staff_name_raw,
            mobile_number=row.mobile_number,
            remarks=row.remarks,
            duty_count=row.duty_count,
            staff_profile_id=row.staff_profile_id,
            match_status=row.match_status,
            source_page=row.source_page,
            raw_row_json=row.raw_row_json,
        )
        chart_row_models[row.serial_number] = model
        for cell in row.cells:
            linked_duty = None
            if cell.code_classification == CLASS_REGULAR_EXAM_INDEX:
                duties = duty_by_index.get(cell.duty_code_normalized, [])
                if duties:
                    linked_duty = duties[0]
                    linked_count += 1
            StaffDutyChartCell.objects.create(
                chart_row=model,
                column_index=cell.column_index,
                date_label=cell.date_label,
                session_label=cell.session_label,
                duty_code_raw=cell.duty_code_raw,
                duty_code_normalized=cell.duty_code_normalized,
                code_classification=cell.code_classification,
                linked_exam_duty=linked_duty,
            )

    chart_summary = {
        "chart_found": chart_result.chart_found,
        "chart_row_count": len(chart_result.rows),
        "chart_cell_count": chart_result.duty_cell_count,
        "linked_cell_count": linked_count,
        "source_pages": chart_result.source_pages,
    }
    reconciliation_summary = reconciliation.summary if reconciliation else {}
    if reconciliation and reconciliation.suggestions:
        reconciliation_summary = {
            **reconciliation_summary,
            "chart_suggestions": reconciliation.suggestions,
        }
    if parse_result.recovery_summary:
        reconciliation_summary = {
            **reconciliation_summary,
            "index_recovery": parse_result.recovery_summary,
        }
    if parse_result.merge_summary:
        reconciliation_summary = {
            **reconciliation_summary,
            "duty_merge": parse_result.merge_summary,
        }
    if parse_result.special_session_summary:
        reconciliation_summary = {
            **reconciliation_summary,
            "special_sessions": parse_result.special_session_summary,
        }
    if parse_result.index_map_summary:
        reconciliation_summary = {
            **reconciliation_summary,
            "index_map": parse_result.index_map_summary,
        }
    supplemental = getattr(parse_result, "supplemental_duty_result", None)
    if supplemental:
        reconciliation_summary = {
            **reconciliation_summary,
            "supplemental_duty_parse": {
                "standby_entries": len([e for e in supplemental.entries if e.duty_type == "STANDBY"]),
                "srd_entries": len([e for e in supplemental.entries if e.duty_type == "SRD"]),
                "standby_sections_found": supplemental.standby_sections_found > 0,
                "srd_sections_found": supplemental.srd_sections_found > 0,
            },
        }
    return {"chart_summary": chart_summary, "reconciliation_summary": reconciliation_summary}


@transaction.atomic
def upload_source_pdf(*, user: AbstractBaseUser, cycle: InvigilationCycle, uploaded_file) -> UploadResult:
    if not perm.cycle_is_mutable(cycle):
        return UploadResult(ok=False, error_message="This cycle can no longer accept PDF uploads.")
    if not uploaded_file:
        return UploadResult(ok=False, error_message="Choose a PDF file to upload.")

    original_name = Path(getattr(uploaded_file, "name", "schedule.pdf")).name
    if not original_name.lower().endswith(".pdf"):
        return UploadResult(ok=False, error_message="The uploaded file must be a PDF.")

    if cycle.source_pdf:
        cycle.source_pdf.delete(save=False)

    cycle.source_pdf = uploaded_file
    cycle.source_pdf_original_name = original_name[:255]
    cycle.source_pdf_uploaded_by = user
    cycle.source_pdf_uploaded_at = timezone.now()
    cycle.status = InvigilationCycle.STATUS_UPLOADED
    cycle.save()
    cycle.source_pdf_sha256 = cycle.compute_pdf_sha256()
    cycle.save(update_fields=["source_pdf_sha256", "updated_at"])

    log_invigilation(
        user,
        "INVIGILATION_PDF_UPLOADED",
        "InvigilationCycle",
        cycle.pk,
        after={
            "original_name": cycle.source_pdf_original_name,
            "sha256": cycle.source_pdf_sha256,
        },
    )
    return UploadResult(ok=True)


@transaction.atomic
def run_pdf_extraction(*, user: AbstractBaseUser, cycle: InvigilationCycle) -> ExtractionResult:
    if not perm.cycle_is_mutable(cycle):
        return ExtractionResult(ok=False, error_message="This cycle can no longer be extracted.")
    if not cycle.source_pdf:
        return ExtractionResult(ok=False, error_message="Upload the official PDF before running extraction.")

    last_run = cycle.extraction_runs.order_by("-run_number").first()
    run_number = (last_run.run_number + 1) if last_run else 1
    extraction_run = PdfExtractionRun.objects.create(
        cycle=cycle,
        run_number=run_number,
        status=PdfExtractionRun.STATUS_RUNNING,
        started_by=user,
    )

    try:
        cycle.source_pdf.open("rb")
        pdf_bytes = cycle.source_pdf.read()
    except Exception as exc:
        extraction_run.status = PdfExtractionRun.STATUS_FAILED
        extraction_run.error_message = str(exc)
        extraction_run.completed_at = timezone.now()
        extraction_run.save()
        log_invigilation(
            user,
            "INVIGILATION_EXTRACTION_FAILED",
            "PdfExtractionRun",
            extraction_run.pk,
            after={"error": extraction_run.error_message},
        )
        return ExtractionResult(ok=False, run=extraction_run, error_message="Could not read the uploaded PDF.")
    finally:
        cycle.source_pdf.close()

    try:
        parse_result = parse_invigilation_pdf(pdf_bytes)
    except Exception as exc:
        extraction_run.status = PdfExtractionRun.STATUS_FAILED
        extraction_run.error_message = str(exc)
        extraction_run.completed_at = timezone.now()
        extraction_run.save()
        log_invigilation(
            user,
            "INVIGILATION_EXTRACTION_FAILED",
            "PdfExtractionRun",
            extraction_run.pk,
            after={"error": extraction_run.error_message},
        )
        return ExtractionResult(ok=False, run=extraction_run, error_message="PDF extraction failed.")

    processor = parse_result.processor_result
    _clear_draft_schedule(cycle)

    session_by_key: dict[str, ExamSession] = {}
    for session_data in processor.sessions:
        session = ExamSession.objects.create(
            cycle=cycle,
            exam_day=session_data.get("exam_day", ""),
            exam_date=session_data.get("exam_date"),
            start_time=session_data.get("start_time"),
            end_time=session_data.get("end_time"),
            sort_key=session_data.get("sort_key", ""),
        )
        session_by_key[session_data["key"]] = session

    duty_by_row: dict[int, ExamDuty] = {}
    duty_by_index: dict[str, list[ExamDuty]] = {}
    for duty_data in processor.duties:
        session = session_by_key.get(duty_data["session_key"])
        if not session:
            continue
        duty = ExamDuty.objects.create(
            cycle=cycle,
            session=session,
            course_code=duty_data.get("course_code", ""),
            course_title=duty_data.get("course_title", ""),
            section=duty_data.get("section", ""),
            student_count=duty_data.get("student_count"),
            teacher_name_raw=duty_data.get("teacher_name_raw", ""),
            teacher_profile_id=duty_data.get("teacher_profile_id"),
            room_number=duty_data.get("room_number", ""),
            exam_index=duty_data.get("exam_index", ""),
            source_row_index=duty_data.get("source_row_index", 0),
            raw_row_json=duty_data.get("raw_row_json", {}),
            is_active=True,
        )
        duty_by_row[duty.source_row_index] = duty
        index_key = normalize_duty_code(duty.exam_index)
        if index_key:
            duty_by_index.setdefault(index_key, []).append(duty)

    for assignment_data in processor.assignments:
        duty = duty_by_row.get(assignment_data["source_row_index"])
        if not duty:
            continue
        InvigilationAssignment.objects.create(
            cycle=cycle,
            exam_duty=duty,
            role=assignment_data["role"],
            staff_name_raw=assignment_data.get("staff_name_raw", ""),
            staff_profile_id=assignment_data.get("staff_profile_id"),
            match_status=assignment_data.get("match_status", InvigilationAssignment.MATCH_UNMATCHED),
            status=InvigilationAssignment.STATUS_DRAFT,
        )

    blocking_count = processor.blocking_issue_count
    for issue in processor.issues:
        PdfExtractionIssue.objects.create(
            extraction_run=extraction_run,
            severity=issue.severity,
            issue_code=issue.issue_code,
            message=issue.message,
            row_index=issue.row_index,
            field_name=issue.field_name,
            raw_value=issue.raw_value,
        )

    summary_payload = _persist_chart_data(
        extraction_run=extraction_run,
        parse_result=parse_result,
        duty_by_index=duty_by_index,
    )

    supplemental_entries = []
    supplemental_result = getattr(parse_result, "supplemental_duty_result", None)
    if supplemental_result:
        supplemental_entries = supplemental_result.entries
    ledger_counts = persist_duty_ledger_for_extraction(
        cycle=cycle,
        extraction_run=extraction_run,
        supplemental_entries=supplemental_entries,
    )
    reconciliation_summary = summary_payload.get("reconciliation_summary", {})
    reconciliation_summary = {
        **reconciliation_summary,
        "duty_ledger": ledger_counts,
    }
    summary_payload["reconciliation_summary"] = reconciliation_summary

    extraction_run.status = PdfExtractionRun.STATUS_COMPLETED
    extraction_run.parser_version = parse_result.parser_version
    extraction_run.row_count = len(processor.duties)
    extraction_run.issue_count = len(processor.issues)
    extraction_run.blocking_issue_count = blocking_count
    extraction_run.preview_json = processor.preview_rows[:200]
    extraction_run.chart_summary_json = summary_payload.get("chart_summary", {})
    extraction_run.reconciliation_summary_json = summary_payload.get("reconciliation_summary", {})
    extraction_run.completed_at = timezone.now()
    extraction_run.save()

    cycle.committee_metadata_json = parse_result.committee_metadata
    cycle.status = (
        InvigilationCycle.STATUS_NEEDS_REVIEW if blocking_count else InvigilationCycle.STATUS_EXTRACTED
    )
    cycle.save(update_fields=["committee_metadata_json", "status", "updated_at"])

    log_invigilation(
        user,
        "INVIGILATION_EXTRACTION_COMPLETED",
        "PdfExtractionRun",
        extraction_run.pk,
        after={
            "row_count": extraction_run.row_count,
            "issue_count": extraction_run.issue_count,
            "blocking_issue_count": extraction_run.blocking_issue_count,
        },
    )
    from apps.exams_invigilation.services import staff_alias_services, staff_matching_review_services

    staff_matching_review_services.sync_staff_name_matches_for_cycle(cycle)
    staff_alias_services.apply_saved_aliases_to_cycle(user=user, cycle=cycle, auto_apply=True)
    from apps.exams_invigilation.services.fragment_assignment_services import (
        suppress_fragment_draft_assignments_for_cycle,
    )

    suppress_fragment_draft_assignments_for_cycle(cycle=cycle, actor=user, audit=True)
    from apps.exams_invigilation.services.ledger_profile_backfill_services import (
        backfill_ledger_staff_profiles_for_cycle,
    )

    backfill_ledger_staff_profiles_for_cycle(cycle)
    staff_matching_review_services.sync_staff_name_matches_for_cycle(cycle)
    return ExtractionResult(ok=True, run=extraction_run)
