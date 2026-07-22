"""Staff-level chart duty count reconciliation and cycle corrective actions."""

from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import Prefetch

from apps.accounts.models import Role, StaffProfile
from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.models import (
    ExamDuty,
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
    PdfExtractionRun,
    StaffDutyChartCell,
    StaffDutyChartRow,
)
from apps.exams_invigilation.parser.duty_code_classifier import (
    CLASS_REGULAR_EXAM_INDEX,
    CLASS_STANDBY_DUTY,
    normalize_duty_code,
    chart_duty_count_codes_from_cells,
    classify_duty_code,
    counts_toward_chart_duty_count,
    is_linkable_chart_duty_classification,
    legacy_chart_duty_count_before_calibration,
    official_chart_duty_codes_from_cells,
)
from apps.exams_invigilation.parser.staff_name_fragment_guard import (
    ACTION_CLEAN,
    ACTION_QUARANTINE,
    assess_invigilator_raw_name,
)
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key, match_staff_name

STATUS_OK = "OK"
STATUS_CHART_COUNT_MISMATCH = "CHART_COUNT_MISMATCH"
STATUS_DETAIL_LINK_MISSING = "DETAIL_LINK_MISSING"
STATUS_STAFF_PROFILE_UNMATCHED = "STAFF_PROFILE_UNMATCHED"
STATUS_FRAGMENT_QUARANTINED = "FRAGMENT_QUARANTINED"

DEMO_GAMMA_RAW_NAME = "Mr. Demo Staff Gamma"
DEMO_GAMMA_CANONICAL_EMAIL = "demo.staff.gamma@example.com"
DEMO_GAMMA_DISPLAY_NAME = "Mr. Demo Staff Gamma"

FRAGMENT_QUARANTINE_REMARK = "FRAGMENT_QUARANTINED"


@dataclass
class ChartDutyDetail:
    duty_code: str
    classification: str
    date_label: str
    session_label: str
    linked_exam_duty_id: int | None
    has_active_assignment: bool


@dataclass
class StaffDutyReconciliationRow:
    chart_row_id: int | None
    staff_profile_id: int | None
    staff_display_name: str
    chart_staff_name_raw: str
    mobile_number: str
    chart_duty_codes: list[str] = field(default_factory=list)
    chart_code_count: int = 0
    duty_count_declared: int | None = None
    linked_detailed_count: int = 0
    active_assignment_count: int = 0
    my_duties_visible_count: int = 0
    mismatch_status: str = STATUS_OK
    chart_duty_details: list[ChartDutyDetail] = field(default_factory=list)
    missing_detailed_links: list[str] = field(default_factory=list)
    fragment_quarantined: bool = False


@dataclass
class StaffDutyReconciliationReport:
    cycle_id: int
    cycle_title: str
    extraction_run_id: int | None
    rows: list[StaffDutyReconciliationRow] = field(default_factory=list)
    fragments_quarantined: int = 0
    assignments_backfilled: int = 0
    chart_cells_relinked: int = 0
    demo_gamma_resolved: bool = False
    demo_gamma_profile_id: int | None = None


def _latest_completed_run(cycle: InvigilationCycle) -> PdfExtractionRun | None:
    return (
        cycle.extraction_runs.filter(status=PdfExtractionRun.STATUS_COMPLETED)
        .order_by("-run_number")
        .first()
    )


def _assignment_codes_for_profile(cycle: InvigilationCycle, profile_id: int) -> set[str]:
    codes: set[str] = set()
    assignments = InvigilationAssignment.objects.filter(
        cycle=cycle,
        staff_profile_id=profile_id,
        status=InvigilationAssignment.STATUS_ACTIVE,
    ).select_related("exam_duty")
    for assignment in assignments:
        code = normalize_duty_code(assignment.exam_duty.exam_index)
        if code:
            codes.add(code)
    return codes


def _my_duties_visible_count(cycle: InvigilationCycle, profile_id: int) -> int:
    return InvigilationAssignment.objects.filter(
        cycle=cycle,
        staff_profile_id=profile_id,
        status=InvigilationAssignment.STATUS_ACTIVE,
        cycle__status__in=[
            InvigilationCycle.STATUS_PUBLISHED,
            InvigilationCycle.STATUS_LOCKED,
        ],
    ).count()


def _is_fragment_raw_name(raw_name: str) -> bool:
    return assess_invigilator_raw_name(raw_name).action == ACTION_QUARANTINE


def build_staff_duty_reconciliation_report(cycle: InvigilationCycle) -> StaffDutyReconciliationReport:
    latest_run = _latest_completed_run(cycle)
    report = StaffDutyReconciliationReport(
        cycle_id=cycle.pk,
        cycle_title=cycle.display_title,
        extraction_run_id=latest_run.pk if latest_run else None,
    )
    if not latest_run:
        return report

    chart_rows = list(
        StaffDutyChartRow.objects.filter(extraction_run=latest_run)
        .exclude(staff_name_raw="")
        .prefetch_related(
            Prefetch("cells", queryset=StaffDutyChartCell.objects.order_by("column_index"))
        )
        .order_by("serial_number")
    )

    duties_by_index: dict[str, ExamDuty] = {}
    for duty in ExamDuty.objects.filter(cycle=cycle, is_active=True):
        code = normalize_duty_code(duty.exam_index)
        if code and code not in duties_by_index:
            duties_by_index[code] = duty

    for chart_row in chart_rows:
        assessment = assess_invigilator_raw_name(chart_row.staff_name_raw)
        fragment_quarantined = assessment.action == ACTION_QUARANTINE
        countable_codes = chart_duty_count_codes_from_cells(chart_row.cells)
        linked_count = 0
        details: list[ChartDutyDetail] = []
        missing_links: list[str] = []
        profile_id = chart_row.staff_profile_id
        assignment_codes: set[str] = set()
        if profile_id:
            assignment_codes = _assignment_codes_for_profile(cycle, profile_id)

        for cell in chart_row.cells.all():
            raw = cell.duty_code_raw
            normalized = normalize_duty_code(raw)
            classification = classify_duty_code(raw)
            if not counts_toward_chart_duty_count(normalized, classification):
                continue
            code = normalized
            has_duty = bool(cell.linked_exam_duty_id) or code in duties_by_index
            if cell.linked_exam_duty_id or (
                code in duties_by_index and is_linkable_chart_duty_classification(classification)
            ):
                linked_count += 1
            has_assignment = code in assignment_codes
            details.append(
                ChartDutyDetail(
                    duty_code=code,
                    classification=classification,
                    date_label=cell.date_label,
                    session_label=cell.session_label,
                    linked_exam_duty_id=cell.linked_exam_duty_id or (
                        duties_by_index[code].pk if code in duties_by_index else None
                    ),
                    has_active_assignment=has_assignment,
                )
            )
            if is_linkable_chart_duty_classification(classification) and code not in duties_by_index:
                missing_links.append(code)
            elif (
                is_linkable_chart_duty_classification(classification)
                and code in duties_by_index
                and profile_id
                and not has_assignment
            ):
                missing_links.append(code)

        mismatch = STATUS_OK
        if fragment_quarantined:
            mismatch = STATUS_FRAGMENT_QUARANTINED
        elif not profile_id:
            mismatch = STATUS_STAFF_PROFILE_UNMATCHED
        elif chart_row.duty_count is not None and len(countable_codes) != chart_row.duty_count:
            mismatch = STATUS_CHART_COUNT_MISMATCH
        elif missing_links:
            mismatch = STATUS_DETAIL_LINK_MISSING

        active_count = len(assignment_codes) if profile_id else 0
        my_visible = _my_duties_visible_count(cycle, profile_id) if profile_id else 0

        report.rows.append(
            StaffDutyReconciliationRow(
                chart_row_id=chart_row.pk,
                staff_profile_id=profile_id,
                staff_display_name=chart_row.staff_profile.name if chart_row.staff_profile else "",
                chart_staff_name_raw=chart_row.staff_name_raw,
                mobile_number=chart_row.mobile_number,
                chart_duty_codes=countable_codes,
                chart_code_count=len(countable_codes),
                duty_count_declared=chart_row.duty_count,
                linked_detailed_count=linked_count,
                active_assignment_count=active_count,
                my_duties_visible_count=my_visible,
                mismatch_status=mismatch,
                chart_duty_details=details,
                missing_detailed_links=sorted(set(missing_links)),
                fragment_quarantined=fragment_quarantined,
            )
        )

    return report


def find_reconciliation_row_for_profile(
    report: StaffDutyReconciliationReport,
    *,
    profile_id: int | None = None,
    raw_name_contains: str = "",
) -> StaffDutyReconciliationRow | None:
    needle = raw_name_contains.casefold()
    for row in report.rows:
        if profile_id and row.staff_profile_id == profile_id:
            return row
        if needle and needle in row.chart_staff_name_raw.casefold():
            return row
    return None


def format_staff_duty_reconciliation_table(report: StaffDutyReconciliationReport) -> str:
    headers = [
        "Chart name",
        "Profile",
        "Mobile",
        "Codes",
        "Code#",
        "Declared",
        "Linked",
        "Assign",
        "MyDuties",
        "Status",
        "Missing",
    ]
    widths = [28, 22, 10, 30, 5, 8, 6, 6, 8, 22, 20]
    lines = [
        f"Staff duty reconciliation — {report.cycle_title} (cycle {report.cycle_id})",
        "=" * 120,
        " | ".join(h.ljust(w) for h, w in zip(headers, widths)),
        " | ".join("-" * w for w in widths),
    ]
    for row in report.rows:
        lines.append(
            " | ".join(
                str(value).ljust(width)
                for value, width in zip(
                    [
                        row.chart_staff_name_raw,
                        row.staff_display_name or "—",
                        row.mobile_number or "—",
                        ", ".join(row.chart_duty_codes),
                        row.chart_code_count,
                        row.duty_count_declared if row.duty_count_declared is not None else "—",
                        row.linked_detailed_count,
                        row.active_assignment_count,
                        row.my_duties_visible_count,
                        row.mismatch_status,
                        ", ".join(row.missing_detailed_links) or "—",
                    ],
                    widths,
                )
            )
        )
    return "\n".join(lines)


def _default_lecturer_role() -> Role:
    role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
    return role


@transaction.atomic
def quarantine_parser_fragments(
    *,
    cycle: InvigilationCycle,
    actor: AbstractBaseUser | None,
    dry_run: bool = True,
) -> int:
    """Quarantine single-token and polluted parser names; cancel bogus assignments."""
    quarantined = 0
    latest_run = _latest_completed_run(cycle)
    if not latest_run:
        return 0

    raw_names: set[str] = set()
    for match in InvigilationStaffNameMatch.objects.filter(cycle=cycle):
        raw_names.add(match.raw_name)
    for assignment in InvigilationAssignment.objects.filter(cycle=cycle):
        if assignment.staff_name_raw:
            raw_names.add(assignment.staff_name_raw)
    for chart_row in StaffDutyChartRow.objects.filter(extraction_run=latest_run):
        if chart_row.staff_name_raw:
            raw_names.add(chart_row.staff_name_raw)

    for raw_name in sorted(raw_names):
        assessment = assess_invigilator_raw_name(raw_name)
        if assessment.action not in {ACTION_QUARANTINE, ACTION_CLEAN}:
            continue
        if assessment.action == ACTION_CLEAN:
            # Polluted prefix only — quarantine as variant, not separate staff.
            clean_exists = InvigilationStaffNameMatch.objects.filter(
                cycle=cycle,
                raw_name=assessment.effective_name,
            ).exists()
            if clean_exists or StaffDutyChartRow.objects.filter(
                extraction_run=latest_run,
                staff_name_raw=assessment.effective_name,
            ).exists():
                quarantined += 1
                if not dry_run:
                    match, _ = InvigilationStaffNameMatch.objects.get_or_create(
                        cycle=cycle,
                        normalized_name=invigilator_identity_key(raw_name),
                        defaults={
                            "raw_name": raw_name,
                            "source": InvigilationStaffNameMatch.SOURCE_SCHEDULE,
                            "status": InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
                            "remarks": (
                                f"{FRAGMENT_QUARANTINE_REMARK}: polluted variant of "
                                f"{assessment.effective_name!r}; {assessment.reason}; raw preserved."
                            ),
                        },
                    )
                    if match.status != InvigilationStaffNameMatch.STATUS_CONFIRMED:
                        match.status = InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED
                        match.remarks = (
                            f"{FRAGMENT_QUARANTINE_REMARK}: polluted variant of "
                            f"{assessment.effective_name!r}; {assessment.reason}; raw preserved."
                        )
                        match.save(update_fields=["status", "remarks"])
                    InvigilationAssignment.objects.filter(
                        cycle=cycle,
                        staff_name_raw=raw_name,
                        status=InvigilationAssignment.STATUS_ACTIVE,
                    ).update(status=InvigilationAssignment.STATUS_CANCELLED)
                    if actor:
                        log_invigilation(
                            actor,
                            "INVIGILATION_PARSER_FRAGMENT_QUARANTINED",
                            "InvigilationCycle",
                            cycle.pk,
                            after={
                                "raw_name": raw_name,
                                "effective_name": assessment.effective_name,
                                "reason": assessment.reason,
                            },
                        )
                continue

        if assessment.action != ACTION_QUARANTINE:
            continue

        quarantined += 1
        if dry_run:
            continue

        match, _ = InvigilationStaffNameMatch.objects.get_or_create(
            cycle=cycle,
            normalized_name=invigilator_identity_key(raw_name),
            defaults={
                "raw_name": raw_name,
                "source": InvigilationStaffNameMatch.SOURCE_SCHEDULE,
                "status": InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
                "remarks": f"{FRAGMENT_QUARANTINE_REMARK}: {assessment.reason}; raw preserved.",
            },
        )
        if match.status != InvigilationStaffNameMatch.STATUS_CONFIRMED:
            match.status = InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED
            match.remarks = f"{FRAGMENT_QUARANTINE_REMARK}: {assessment.reason}; raw preserved."
            match.save(update_fields=["status", "remarks"])

        InvigilationAssignment.objects.filter(
            cycle=cycle,
            staff_name_raw=raw_name,
            status=InvigilationAssignment.STATUS_ACTIVE,
        ).update(status=InvigilationAssignment.STATUS_CANCELLED)

        if actor:
            log_invigilation(
                actor,
                "INVIGILATION_PARSER_FRAGMENT_QUARANTINED",
                "InvigilationCycle",
                cycle.pk,
                after={"raw_name": raw_name, "reason": assessment.reason},
            )

    return quarantined


@transaction.atomic
def backfill_chart_assignments(
    *,
    cycle: InvigilationCycle,
    actor: AbstractBaseUser | None,
    dry_run: bool = True,
) -> tuple[int, int]:
    """Backfill ACTIVE assignments and relink chart cells where ExamDuty exists."""
    latest_run = _latest_completed_run(cycle)
    if not latest_run:
        return 0, 0

    duties_by_index: dict[str, ExamDuty] = {}
    for duty in ExamDuty.objects.filter(cycle=cycle, is_active=True):
        code = normalize_duty_code(duty.exam_index)
        if code and code not in duties_by_index:
            duties_by_index[code] = duty

    backfilled = 0
    relinked = 0
    chart_rows = StaffDutyChartRow.objects.filter(extraction_run=latest_run).prefetch_related("cells")
    for chart_row in chart_rows:
        if not chart_row.staff_profile_id:
            continue
        if _is_fragment_raw_name(chart_row.staff_name_raw):
            continue

        for cell in chart_row.cells.all():
            code = cell.duty_code_normalized
            if cell.code_classification != CLASS_REGULAR_EXAM_INDEX:
                continue
            duty = duties_by_index.get(code)
            if not duty:
                continue

            if not cell.linked_exam_duty_id:
                relinked += 1
                if not dry_run:
                    cell.linked_exam_duty_id = duty.pk
                    cell.save(update_fields=["linked_exam_duty_id"])

            exists = InvigilationAssignment.objects.filter(
                cycle=cycle,
                exam_duty=duty,
                staff_profile_id=chart_row.staff_profile_id,
                status=InvigilationAssignment.STATUS_ACTIVE,
            ).exists()
            if exists:
                continue

            backfilled += 1
            if dry_run:
                continue

            staff_match = match_staff_name(chart_row.staff_name_raw)
            InvigilationAssignment.objects.create(
                cycle=cycle,
                exam_duty=duty,
                role=InvigilationAssignment.ROLE_INVIGILATOR_1,
                staff_name_raw=chart_row.staff_name_raw,
                staff_profile_id=chart_row.staff_profile_id,
                match_status=staff_match.status if staff_match.profile_id else InvigilationAssignment.MATCH_MATCHED,
                status=InvigilationAssignment.STATUS_ACTIVE,
            )

    if not dry_run and actor and (backfilled or relinked):
        log_invigilation(
            actor,
            "INVIGILATION_CHART_DUTY_COUNT_RECONCILED",
            "InvigilationCycle",
            cycle.pk,
            after={"assignments_backfilled": backfilled, "chart_cells_relinked": relinked},
        )

    return backfilled, relinked


def _audit_mismatches(
    *,
    cycle: InvigilationCycle,
    actor: AbstractBaseUser | None,
    report: StaffDutyReconciliationReport,
    dry_run: bool,
) -> int:
    mismatch_count = sum(1 for row in report.rows if row.mismatch_status != STATUS_OK)
    if mismatch_count and actor and not dry_run:
        log_invigilation(
            actor,
            "INVIGILATION_STAFF_DUTY_COUNT_MISMATCH_FOUND",
            "InvigilationCycle",
            cycle.pk,
            after={
                "mismatch_count": mismatch_count,
                "statuses": {
                    row.chart_staff_name_raw: row.mismatch_status
                    for row in report.rows
                    if row.mismatch_status != STATUS_OK
                },
            },
        )
    return mismatch_count


@transaction.atomic
def resolve_demo_gamma_canonical_profile(
    *,
    cycle: InvigilationCycle,
    actor: AbstractBaseUser | None,
    dry_run: bool = True,
) -> tuple[bool, int | None]:
    """Resolve Mr. Demo Staff Gamma via demo.staff.gamma@example.com."""
    from django.contrib.auth import get_user_model

    from apps.exams_invigilation.services import staff_alias_services

    User = get_user_model()
    email = DEMO_GAMMA_CANONICAL_EMAIL
    user = User.objects.filter(email__iexact=email).first()
    profile: StaffProfile | None = None

    if user:
        profile = StaffProfile.objects.filter(user=user).first()
    if not profile:
        profile = StaffProfile.objects.filter(email__iexact=email).first()

    if not profile and not dry_run:
        username = email.split("@", 1)[0]
        if not user:
            user = User(
                username=username,
                email=email,
                first_name="Demo",
                last_name="Staff Gamma",
                is_active=True,
            )
            user.set_unusable_password()
            user.save()
        profile = StaffProfile.objects.create(
            user=user,
            name=DEMO_GAMMA_DISPLAY_NAME,
            email=email,
            unit=cycle.unit or "",
            department="Engineering & Technology",
            branch=cycle.branch or "Muscat",
            designation="",
            role=_default_lecturer_role(),
        )

    if not profile:
        return False, None

    if dry_run:
        return True, profile.pk

    latest_run = _latest_completed_run(cycle)
    if latest_run:
        StaffDutyChartRow.objects.filter(
            extraction_run=latest_run,
            staff_name_raw__icontains="demo_gamma",
        ).update(staff_profile=profile, match_status=InvigilationAssignment.MATCH_MATCHED)

    match, _ = InvigilationStaffNameMatch.objects.get_or_create(
        cycle=cycle,
        normalized_name=invigilator_identity_key(DEMO_GAMMA_RAW_NAME),
        defaults={
            "raw_name": DEMO_GAMMA_RAW_NAME,
            "source": InvigilationStaffNameMatch.SOURCE_BOTH,
            "staff_profile": profile,
            "status": InvigilationStaffNameMatch.STATUS_CONFIRMED,
        },
    )
    if match.status != InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED:
        match.staff_profile = profile
        match.status = InvigilationStaffNameMatch.STATUS_CONFIRMED
        match.save(update_fields=["staff_profile", "status"])

    InvigilationAssignment.objects.filter(
        cycle=cycle,
        staff_name_raw__icontains="demo_gamma",
    ).update(staff_profile=profile, match_status=InvigilationAssignment.MATCH_MATCHED)

    staff_alias_services.create_or_update_alias(
        user=actor,
        cycle=cycle,
        raw_name=DEMO_GAMMA_RAW_NAME,
        staff_profile=profile,
        source=InvigilationStaffNameAlias.SOURCE_IMPORTED,
        notes="Canonical UTAS email resolution (INVIG-1S).",
    )

    if actor:
        log_invigilation(
            actor,
            "INVIGILATION_DEMO_GAMMA_CANONICAL_PROFILE_RESOLVED",
            "InvigilationCycle",
            cycle.pk,
            after={"profile_id": profile.pk, "email": email},
        )

    return True, profile.pk


@transaction.atomic
def run_staff_duty_reconciliation(
    *,
    cycle: InvigilationCycle,
    actor: AbstractBaseUser | None,
    dry_run: bool = True,
    resolve_demo_gamma: bool = True,
) -> StaffDutyReconciliationReport:
    report = build_staff_duty_reconciliation_report(cycle)
    report.fragments_quarantined = quarantine_parser_fragments(
        cycle=cycle,
        actor=actor,
        dry_run=dry_run,
    )
    backfilled, relinked = backfill_chart_assignments(
        cycle=cycle,
        actor=actor,
        dry_run=dry_run,
    )
    report.assignments_backfilled = backfilled
    report.chart_cells_relinked = relinked
    _audit_mismatches(cycle=cycle, actor=actor, report=report, dry_run=dry_run)

    if resolve_demo_gamma:
        resolved, profile_id = resolve_demo_gamma_canonical_profile(
            cycle=cycle,
            actor=actor,
            dry_run=dry_run,
        )
        report.demo_gamma_resolved = resolved
        report.demo_gamma_profile_id = profile_id

    if not dry_run:
        report = build_staff_duty_reconciliation_report(cycle)
        report.fragments_quarantined = quarantine_parser_fragments(
            cycle=cycle, actor=actor, dry_run=True
        )
        report.assignments_backfilled = backfilled
        report.chart_cells_relinked = relinked
        report.demo_gamma_resolved = resolve_demo_gamma
        if resolve_demo_gamma:
            _, profile_id = resolve_demo_gamma_canonical_profile(
                cycle=cycle, actor=actor, dry_run=True
            )
            report.demo_gamma_profile_id = profile_id

    return report


CALIBRATION_FIXED = "FIXED"
CALIBRATION_STILL_MISMATCH = "STILL_MISMATCH"
CHART_DUTY_COUNT_STILL_MISMATCH = "CHART_DUTY_COUNT_STILL_MISMATCH"


@dataclass
class ChartCalibrationPreviewRow:
    chart_row_id: int
    staff_name_raw: str
    mobile_number: str
    duty_count_declared: int | None
    before_count: int
    before_codes: list[str]
    after_count: int
    after_codes: list[str]
    recovered_tokens: list[str]
    status: str
    source_page: int
    raw_duty_cells: list[tuple[int, str]]


@dataclass
class ChartCalibrationPreviewReport:
    cycle_id: int
    cycle_title: str
    rows: list[ChartCalibrationPreviewRow] = field(default_factory=list)
    mismatches_before: int = 0
    rows_fixed: int = 0
    rows_still_mismatched: int = 0


def _raw_duty_cells_from_chart_row(chart_row: StaffDutyChartRow) -> list[tuple[int, str]]:
    raw_cells = (chart_row.raw_row_json or {}).get("cells", [])
    duty_cells: list[tuple[int, str]] = []
    for index, value in enumerate(raw_cells):
        if index <= 2:
            continue
        text = str(value or "").strip()
        if not text:
            continue
        if text.isdigit() and index >= len(raw_cells) - 2:
            continue
        duty_cells.append((index, text))
    return duty_cells


def build_chart_calibration_preview(cycle: InvigilationCycle) -> ChartCalibrationPreviewReport:
    latest_run = _latest_completed_run(cycle)
    report = ChartCalibrationPreviewReport(cycle_id=cycle.pk, cycle_title=cycle.display_title)
    if not latest_run:
        return report

    chart_rows = list(
        StaffDutyChartRow.objects.filter(extraction_run=latest_run)
        .exclude(staff_name_raw="")
        .prefetch_related("cells")
        .order_by("serial_number")
    )

    for chart_row in chart_rows:
        if chart_row.duty_count is None:
            continue
        before_codes = legacy_chart_duty_count_before_calibration(chart_row.cells.all())
        after_codes = chart_duty_count_codes_from_cells(chart_row.cells.all())
        before_mismatch = len(before_codes) != chart_row.duty_count
        after_mismatch = len(after_codes) != chart_row.duty_count
        if before_mismatch:
            report.mismatches_before += 1
        recovered = [code for code in after_codes if code not in before_codes]
        if before_mismatch and not after_mismatch:
            status = CALIBRATION_FIXED
            report.rows_fixed += 1
        elif after_mismatch:
            status = CALIBRATION_STILL_MISMATCH
            report.rows_still_mismatched += 1
        else:
            continue
        report.rows.append(
            ChartCalibrationPreviewRow(
                chart_row_id=chart_row.pk,
                staff_name_raw=chart_row.staff_name_raw,
                mobile_number=chart_row.mobile_number,
                duty_count_declared=chart_row.duty_count,
                before_count=len(before_codes),
                before_codes=before_codes,
                after_count=len(after_codes),
                after_codes=after_codes,
                recovered_tokens=recovered,
                status=status,
                source_page=chart_row.source_page,
                raw_duty_cells=_raw_duty_cells_from_chart_row(chart_row),
            )
        )

    return report


def format_chart_calibration_preview_table(report: ChartCalibrationPreviewReport) -> str:
    lines = [
        f"Chart duty count calibration preview — {report.cycle_title} (cycle {report.cycle_id})",
        f"Mismatches before calibration: {report.mismatches_before}",
        f"Rows fixed: {report.rows_fixed}",
        f"Rows still mismatched ({CHART_DUTY_COUNT_STILL_MISMATCH}): {report.rows_still_mismatched}",
        "=" * 120,
    ]
    headers = [
        "ID",
        "Staff",
        "Mobile",
        "Declared",
        "Before#",
        "Before",
        "After#",
        "After",
        "Recovered",
        "Status",
        "Page",
    ]
    lines.append(" | ".join(h.ljust(w) for h, w in zip(headers, [6, 28, 10, 8, 7, 24, 7, 28, 16, 16, 4])))
    for row in report.rows:
        lines.append(
            " | ".join(
                str(v).ljust(w)
                for v, w in zip(
                    [
                        row.chart_row_id,
                        row.staff_name_raw[:28],
                        row.mobile_number or "—",
                        row.duty_count_declared,
                        row.before_count,
                        ", ".join(row.before_codes)[:24],
                        row.after_count,
                        ", ".join(row.after_codes)[:28],
                        ", ".join(row.recovered_tokens)[:16],
                        row.status,
                        row.source_page,
                    ],
                    [6, 28, 10, 8, 7, 24, 7, 28, 16, 16, 4],
                )
            )
        )
        if row.status == CALIBRATION_STILL_MISMATCH and row.raw_duty_cells:
            raw_preview = "; ".join(f"[{i}] {t}" for i, t in row.raw_duty_cells[:8])
            lines.append(f"    raw duty cells: {raw_preview}")
    return "\n".join(lines)
