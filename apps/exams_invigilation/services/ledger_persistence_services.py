"""Persist InvigilationDutyLedgerEntry rows from extraction outputs."""

from __future__ import annotations

from apps.exams_invigilation.models import (
    ExamDuty,
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationDutyLedgerEntry,
    PdfExtractionRun,
    StaffDutyChartCell,
    StaffDutyChartRow,
)
from apps.exams_invigilation.parser.duty_code_classifier import (
    CLASS_COMMITTEE_OR_ADMIN,
    CLASS_REGULAR_EXAM_INDEX,
    CLASS_RHS_DUTY,
    CLASS_STANDBY_DUTY,
    CLASS_SUPPORTING_REQUIREMENT,
    CLASS_UNKNOWN_CODE,
    classify_duty_code,
    counts_toward_chart_duty_count,
    normalize_duty_code,
)
from apps.exams_invigilation.parser.supplemental_duty_parser import (
    SupplementalDutyEntry,
    source_section_for_regular_code,
)
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key


def _ledger_duty_type_for_classification(classification: str) -> str:
    mapping = {
        CLASS_REGULAR_EXAM_INDEX: InvigilationDutyLedgerEntry.DUTY_TYPE_REGULAR,
        CLASS_STANDBY_DUTY: InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY,
        CLASS_SUPPORTING_REQUIREMENT: InvigilationDutyLedgerEntry.DUTY_TYPE_SRD,
        CLASS_COMMITTEE_OR_ADMIN: InvigilationDutyLedgerEntry.DUTY_TYPE_ADMIN,
        CLASS_RHS_DUTY: InvigilationDutyLedgerEntry.DUTY_TYPE_SPECIAL,
        CLASS_UNKNOWN_CODE: InvigilationDutyLedgerEntry.DUTY_TYPE_CHART_ONLY,
    }
    return mapping.get(classification, InvigilationDutyLedgerEntry.DUTY_TYPE_CHART_ONLY)


def _create_ledger_entry(
    *,
    cycle: InvigilationCycle,
    extraction_run: PdfExtractionRun,
    raw_staff_name: str,
    duty_code: str,
    duty_type: str,
    source_section: str,
    source_page: int = 0,
    linked_exam_duty: ExamDuty | None = None,
    staff_profile_id: int | None = None,
    date_label: str = "",
    session_label: str = "",
    room_number: str = "",
    course_code: str = "",
    course_title: str = "",
    counts_toward_official_total: bool = True,
    codes_by_identity: dict[str, set[str]],
) -> InvigilationDutyLedgerEntry | None:
    identity_key = invigilator_identity_key(raw_staff_name)
    normalized_code = normalize_duty_code(duty_code)
    if not identity_key or not normalized_code:
        return None

    InvigilationDutyLedgerEntry.objects.update_or_create(
        extraction_run=extraction_run,
        normalized_identity_key=identity_key,
        duty_code=normalized_code,
        source_section=source_section,
        defaults={
            "cycle": cycle,
            "raw_staff_name": raw_staff_name,
            "duty_type": duty_type,
            "source_page": source_page,
            "linked_exam_duty": linked_exam_duty,
            "staff_profile_id": staff_profile_id,
            "date_label": date_label,
            "session_label": session_label,
            "room_number": room_number,
            "course_code": course_code,
            "course_title": course_title,
            "counts_toward_official_total": counts_toward_official_total,
        },
    )
    codes_by_identity.setdefault(identity_key, set()).add(normalized_code)
    return None


def update_ledger_staff_profiles_for_identity(
    cycle: InvigilationCycle,
    *,
    identity_key: str,
    profile_id: int | None,
) -> int:
    return InvigilationDutyLedgerEntry.objects.filter(
        cycle=cycle,
        normalized_identity_key=identity_key,
    ).update(staff_profile_id=profile_id)


def persist_duty_ledger_for_extraction(
    *,
    cycle: InvigilationCycle,
    extraction_run: PdfExtractionRun,
    supplemental_entries: list[SupplementalDutyEntry] | None = None,
) -> dict:
    """Clear and rebuild ledger rows for one extraction run."""
    InvigilationDutyLedgerEntry.objects.filter(extraction_run=extraction_run).delete()
    codes_by_identity: dict[str, set[str]] = {}
    counts = {
        "regular": 0,
        "standby": 0,
        "srd": 0,
        "chart": 0,
        "total": 0,
    }

    assignment_qs = (
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .exclude(status=InvigilationAssignment.STATUS_CANCELLED)
        .select_related("exam_duty", "exam_duty__session")
    )
    for assignment in assignment_qs:
        duty = assignment.exam_duty
        code = normalize_duty_code(duty.exam_index)
        if not code:
            continue
        source_section = source_section_for_regular_code(code)
        _create_ledger_entry(
            cycle=cycle,
            extraction_run=extraction_run,
            raw_staff_name=assignment.staff_name_raw,
            duty_code=code,
            duty_type=InvigilationDutyLedgerEntry.DUTY_TYPE_REGULAR,
            source_section=source_section,
            linked_exam_duty=duty,
            staff_profile_id=assignment.staff_profile_id,
            room_number=duty.room_number,
            course_code=duty.course_code,
            course_title=duty.course_title,
            date_label=duty.session.exam_day if duty.session_id else "",
            session_label=str(duty.session.start_time or "") if duty.session_id else "",
            codes_by_identity=codes_by_identity,
        )
        counts["regular"] += 1

    for entry in supplemental_entries or []:
        duty_type = entry.duty_type
        if duty_type == "STANDBY":
            counts["standby"] += 1
        elif duty_type == "SRD":
            counts["srd"] += 1
        _create_ledger_entry(
            cycle=cycle,
            extraction_run=extraction_run,
            raw_staff_name=entry.raw_staff_name,
            duty_code=entry.duty_code,
            duty_type=duty_type,
            source_section=entry.source_section,
            source_page=entry.source_page,
            date_label=entry.date_label,
            session_label=entry.session_label,
            room_number=entry.room_number,
            course_code=entry.course_code,
            course_title=entry.course_title,
            codes_by_identity=codes_by_identity,
        )

    chart_rows = (
        StaffDutyChartRow.objects.filter(extraction_run=extraction_run)
        .exclude(staff_name_raw="")
        .prefetch_related("cells")
    )
    for chart_row in chart_rows:
        identity_key = invigilator_identity_key(chart_row.staff_name_raw)
        existing_codes = codes_by_identity.get(identity_key, set())
        for cell in chart_row.cells.all():
            raw = cell.duty_code_raw
            normalized = normalize_duty_code(raw)
            classification = classify_duty_code(raw)
            if not counts_toward_chart_duty_count(normalized, classification):
                continue
            if normalized in existing_codes:
                continue
            duty_type = _ledger_duty_type_for_classification(classification)
            linked = cell.linked_exam_duty
            _create_ledger_entry(
                cycle=cycle,
                extraction_run=extraction_run,
                raw_staff_name=chart_row.staff_name_raw,
                duty_code=normalized,
                duty_type=duty_type,
                source_section=InvigilationDutyLedgerEntry.SOURCE_CHART,
                source_page=chart_row.source_page,
                linked_exam_duty=linked if classification == CLASS_REGULAR_EXAM_INDEX else None,
                staff_profile_id=chart_row.staff_profile_id,
                date_label=cell.date_label,
                session_label=cell.session_label,
                course_code=linked.course_code if linked else "",
                course_title=linked.course_title if linked else "",
                counts_toward_official_total=True,
                codes_by_identity=codes_by_identity,
            )
            counts["chart"] += 1

    counts["total"] = InvigilationDutyLedgerEntry.objects.filter(extraction_run=extraction_run).count()
    return counts
