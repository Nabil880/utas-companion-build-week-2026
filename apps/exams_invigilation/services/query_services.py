from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, time

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Prefetch

from apps.accounts.models import StaffProfile
from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationDutyLedgerEntry,
    PdfExtractionRun,
    StaffDutyChartCell,
    StaffDutyChartRow,
)
from apps.exams_invigilation.parser.duty_code_classifier import (
    CLASS_REGULAR_EXAM_INDEX,
    CLASS_STANDBY_DUTY,
    normalize_duty_code,
    official_chart_duty_codes_from_cells,
)


def active_assignments_for_cycle(cycle: InvigilationCycle):
    return (
        InvigilationAssignment.objects.filter(
            cycle=cycle,
            status=InvigilationAssignment.STATUS_ACTIVE,
        )
        .select_related(
            "exam_duty",
            "exam_duty__session",
            "staff_profile",
        )
        .order_by(
            "exam_duty__session__sort_key",
            "exam_duty__source_row_index",
            "role",
        )
    )


@dataclass
class DutyDateTimeGroup:
    session_id: int
    exam_day: str
    exam_date: date | None
    start_time: time | None
    duties: list


def duties_grouped_by_datetime(cycle: InvigilationCycle) -> list[DutyDateTimeGroup]:
    assignments = list(active_assignments_for_cycle(cycle))
    by_session: dict[int, list] = defaultdict(list)
    session_meta: dict[int, tuple] = {}
    for assignment in assignments:
        session = assignment.exam_duty.session
        by_session[session.pk].append(assignment)
        session_meta[session.pk] = (session.exam_day, session.exam_date, session.start_time)

    groups: list[DutyDateTimeGroup] = []
    for session_id, session_assignments in sorted(
        by_session.items(),
        key=lambda item: (
            session_meta[item[0]][1] or "",
            str(session_meta[item[0]][2] or ""),
        ),
    ):
        exam_day, exam_date, start_time = session_meta[session_id]
        duty_map: dict[int, dict] = {}
        for assignment in session_assignments:
            duty = assignment.exam_duty
            bucket = duty_map.setdefault(
                duty.pk,
                {"duty": duty, "assignments": []},
            )
            bucket["assignments"].append(assignment)
        groups.append(
            DutyDateTimeGroup(
                session_id=session_id,
                exam_day=exam_day or "",
                exam_date=exam_date,
                start_time=start_time,
                duties=list(duty_map.values()),
            )
        )
    return groups


@dataclass
class StaffDutyGroup:
    staff_key: str
    display_name: str
    assignments: list


def duties_grouped_by_staff(cycle: InvigilationCycle) -> list[StaffDutyGroup]:
    assignments = list(active_assignments_for_cycle(cycle))
    grouped: dict[str, StaffDutyGroup] = {}
    for assignment in assignments:
        if assignment.staff_profile_id:
            key = f"profile:{assignment.staff_profile_id}"
            display = assignment.staff_profile.name
        else:
            key = f"raw:{assignment.staff_name_raw.casefold()}"
            display = assignment.staff_name_raw or "Unnamed invigilator"
        bucket = grouped.get(key)
        if not bucket:
            bucket = StaffDutyGroup(staff_key=key, display_name=display, assignments=[])
            grouped[key] = bucket
        bucket.assignments.append(assignment)
    return sorted(grouped.values(), key=lambda g: g.display_name.casefold())


@dataclass
class CourseDutyGroup:
    course_key: str
    course_code: str
    course_title: str
    assignments: list


def duties_grouped_by_course(cycle: InvigilationCycle) -> list[CourseDutyGroup]:
    assignments = list(active_assignments_for_cycle(cycle))
    grouped: dict[str, CourseDutyGroup] = {}
    for assignment in assignments:
        duty = assignment.exam_duty
        key = (duty.course_code or duty.course_title or f"row-{duty.pk}").casefold()
        bucket = grouped.get(key)
        if not bucket:
            bucket = CourseDutyGroup(
                course_key=key,
                course_code=duty.course_code,
                course_title=duty.course_title,
                assignments=[],
            )
            grouped[key] = bucket
        bucket.assignments.append(assignment)
    return sorted(grouped.values(), key=lambda g: (g.course_code or g.course_title).casefold())


def my_invigilation_assignments(user: AbstractBaseUser, *, cycle: InvigilationCycle | None = None):
    profile: StaffProfile | None = getattr(user, "staff_profile", None)
    if not profile:
        return InvigilationAssignment.objects.none()
    qs = InvigilationAssignment.objects.filter(
        staff_profile=profile,
        status=InvigilationAssignment.STATUS_ACTIVE,
        cycle__status__in=[
            InvigilationCycle.STATUS_PUBLISHED,
            InvigilationCycle.STATUS_LOCKED,
        ],
    ).select_related("exam_duty", "exam_duty__session", "cycle")
    if cycle is not None:
        qs = qs.filter(cycle=cycle)
    return qs.order_by("exam_duty__session__sort_key", "exam_duty__source_row_index", "role")


DISPLAY_LINKED = "linked"
DISPLAY_CHART_CONFIRMED = "chart_confirmed"
DISPLAY_STANDBY = "standby"
DISPLAY_SRD = "srd"
DISPLAY_DETAIL_PENDING = "detail_pending"

DISPLAY_STATUS_LABELS = {
    DISPLAY_LINKED: "Linked to detailed schedule",
    DISPLAY_CHART_CONFIRMED: "Chart-confirmed",
    DISPLAY_STANDBY: "Standby",
    DISPLAY_SRD: "Supporting requirements",
    DISPLAY_DETAIL_PENDING: "Detail pending",
}


@dataclass
class MyDutyDisplayItem:
    duty_code: str
    course_code: str
    course_title: str
    exam_date: date | None
    start_time: time | None
    room_number: str
    cycle: InvigilationCycle
    display_status: str
    assignment: InvigilationAssignment | None = None
    chart_date_label: str = ""
    chart_session_label: str = ""
    role_label: str = ""


def _published_cycles_qs(cycle: InvigilationCycle | None):
    qs = InvigilationCycle.objects.filter(
        status__in=[InvigilationCycle.STATUS_PUBLISHED, InvigilationCycle.STATUS_LOCKED]
    )
    if cycle is not None:
        qs = qs.filter(pk=cycle.pk)
    return qs


def _latest_chart_rows_for_profile(profile: StaffProfile, cycle: InvigilationCycle):
    latest_run = (
        cycle.extraction_runs.filter(status=PdfExtractionRun.STATUS_COMPLETED)
        .order_by("-run_number")
        .first()
    )
    if not latest_run:
        return []
    return list(
        StaffDutyChartRow.objects.filter(extraction_run=latest_run, staff_profile=profile)
        .prefetch_related(
            Prefetch("cells", queryset=StaffDutyChartCell.objects.select_related("linked_exam_duty__session"))
        )
    )


def _latest_ledger_entries_for_profile(profile: StaffProfile, cycle: InvigilationCycle):
    latest_run = (
        cycle.extraction_runs.filter(status=PdfExtractionRun.STATUS_COMPLETED)
        .order_by("-run_number")
        .first()
    )
    if not latest_run:
        return []
    return list(
        InvigilationDutyLedgerEntry.objects.filter(
            extraction_run=latest_run,
            staff_profile=profile,
            counts_toward_official_total=True,
        )
        .select_related("linked_exam_duty", "linked_exam_duty__session")
        .order_by("duty_code")
    )


def _ledger_item_from_entry(
    entry: InvigilationDutyLedgerEntry,
    *,
    cycle: InvigilationCycle,
    assignment: InvigilationAssignment | None = None,
) -> MyDutyDisplayItem:
    linked_duty = entry.linked_exam_duty
    course_code = entry.course_code
    course_title = entry.course_title
    exam_date = None
    start_time = None
    room_number = entry.room_number
    role_label = ""

    if assignment:
        duty = assignment.exam_duty
        session = duty.session
        course_code = duty.course_code
        course_title = duty.course_title
        exam_date = session.exam_date
        start_time = session.start_time
        room_number = duty.room_number
        role_label = assignment.get_role_display()
        display_status = DISPLAY_LINKED
    elif entry.duty_type == InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY:
        display_status = DISPLAY_STANDBY
    elif entry.duty_type == InvigilationDutyLedgerEntry.DUTY_TYPE_SRD:
        display_status = DISPLAY_SRD
    elif linked_duty:
        if linked_duty.session:
            exam_date = linked_duty.session.exam_date
            start_time = linked_duty.session.start_time
        course_code = linked_duty.course_code or course_code
        course_title = linked_duty.course_title or course_title
        room_number = linked_duty.room_number or room_number
        display_status = DISPLAY_DETAIL_PENDING
    elif entry.duty_type == InvigilationDutyLedgerEntry.DUTY_TYPE_REGULAR:
        display_status = DISPLAY_DETAIL_PENDING
    else:
        display_status = DISPLAY_CHART_CONFIRMED

    return MyDutyDisplayItem(
        duty_code=entry.duty_code,
        course_code=course_code,
        course_title=course_title,
        exam_date=exam_date,
        start_time=start_time,
        room_number=room_number,
        cycle=cycle,
        display_status=display_status,
        assignment=assignment,
        chart_date_label=entry.date_label,
        chart_session_label=entry.session_label,
        role_label=role_label,
    )


def my_invigilation_duty_items(
    user: AbstractBaseUser,
    *,
    cycle: InvigilationCycle | None = None,
) -> list[MyDutyDisplayItem]:
    """Unified My Duties view: ledger-backed duties after publish."""
    profile: StaffProfile | None = getattr(user, "staff_profile", None)
    if not profile:
        return []

    assignments = list(my_invigilation_assignments(user, cycle=cycle))
    assignment_by_code: dict[tuple[int, str], InvigilationAssignment] = {}
    for assignment in assignments:
        code = normalize_duty_code(assignment.exam_duty.exam_index)
        if code:
            assignment_by_code[(assignment.cycle_id, code)] = assignment

    items: list[MyDutyDisplayItem] = []
    seen_keys: set[tuple[int, str]] = set()

    for published_cycle in _published_cycles_qs(cycle).order_by("-updated_at"):
        ledger_entries = _latest_ledger_entries_for_profile(profile, published_cycle)
        if ledger_entries:
            for entry in ledger_entries:
                key = (published_cycle.pk, entry.duty_code)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                assignment = assignment_by_code.get(key)
                items.append(
                    _ledger_item_from_entry(entry, cycle=published_cycle, assignment=assignment)
                )
            continue

        for chart_row in _latest_chart_rows_for_profile(profile, published_cycle):
            official_codes = set(official_chart_duty_codes_from_cells(chart_row.cells.all()))
            for cell in chart_row.cells.all():
                code = cell.duty_code_normalized
                if not code or code not in official_codes:
                    continue
                key = (published_cycle.pk, code)
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                assignment = assignment_by_code.get(key)
                linked_duty = cell.linked_exam_duty
                if assignment:
                    duty = assignment.exam_duty
                    session = duty.session
                    display_status = DISPLAY_STANDBY if cell.code_classification == CLASS_STANDBY_DUTY else DISPLAY_LINKED
                    items.append(
                        MyDutyDisplayItem(
                            duty_code=code,
                            course_code=duty.course_code,
                            course_title=duty.course_title,
                            exam_date=session.exam_date,
                            start_time=session.start_time,
                            room_number=duty.room_number,
                            cycle=published_cycle,
                            display_status=display_status,
                            assignment=assignment,
                            chart_date_label=cell.date_label,
                            chart_session_label=cell.session_label,
                            role_label=assignment.get_role_display(),
                        )
                    )
                    continue

                if cell.code_classification == CLASS_STANDBY_DUTY:
                    display_status = DISPLAY_STANDBY
                elif linked_duty or cell.code_classification == CLASS_REGULAR_EXAM_INDEX:
                    display_status = DISPLAY_DETAIL_PENDING if not linked_duty else DISPLAY_DETAIL_PENDING
                else:
                    display_status = DISPLAY_CHART_CONFIRMED

                course_code = ""
                course_title = ""
                exam_date = None
                start_time = None
                room_number = ""
                if linked_duty:
                    course_code = linked_duty.course_code
                    course_title = linked_duty.course_title
                    room_number = linked_duty.room_number
                    if linked_duty.session:
                        exam_date = linked_duty.session.exam_date
                        start_time = linked_duty.session.start_time

                items.append(
                    MyDutyDisplayItem(
                        duty_code=code,
                        course_code=course_code,
                        course_title=course_title,
                        exam_date=exam_date,
                        start_time=start_time,
                        room_number=room_number,
                        cycle=published_cycle,
                        display_status=display_status,
                        chart_date_label=cell.date_label,
                        chart_session_label=cell.session_label,
                    )
                )

    for assignment in assignments:
        code = normalize_duty_code(assignment.exam_duty.exam_index)
        key = (assignment.cycle_id, code)
        if code and key not in seen_keys:
            duty = assignment.exam_duty
            session = duty.session
            items.append(
                MyDutyDisplayItem(
                    duty_code=code,
                    course_code=duty.course_code,
                    course_title=duty.course_title,
                    exam_date=session.exam_date,
                    start_time=session.start_time,
                    room_number=duty.room_number,
                    cycle=assignment.cycle,
                    display_status=DISPLAY_LINKED,
                    assignment=assignment,
                    role_label=assignment.get_role_display(),
                )
            )
            seen_keys.add(key)

    return sorted(
        items,
        key=lambda item: (
            item.cycle.display_title,
            item.exam_date or date.max,
            str(item.start_time or ""),
            item.duty_code,
        ),
    )


def my_invigilation_chart_duty_count(
    user: AbstractBaseUser,
    *,
    cycle: InvigilationCycle | None = None,
) -> int:
    profile: StaffProfile | None = getattr(user, "staff_profile", None)
    if not profile:
        return 0
    total = 0
    for published_cycle in _published_cycles_qs(cycle):
        ledger_entries = _latest_ledger_entries_for_profile(profile, published_cycle)
        if ledger_entries:
            total += len({entry.duty_code for entry in ledger_entries})
            continue
        for chart_row in _latest_chart_rows_for_profile(profile, published_cycle):
            total += len(official_chart_duty_codes_from_cells(chart_row.cells.all()))
    return total
