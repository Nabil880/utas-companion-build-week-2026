from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from apps.final_results.models import FinalResultsLabActivityMark, FinalResultsOffering
from apps.final_results.services import ensure_assessment_scheme


ROUNDING_QUANTUM = Decimal("0.01")
ROUNDING_MODE = ROUND_HALF_UP
ROUNDING_POLICY_LABEL = "ROUND_HALF_UP to 2 decimal places"

GRADE_BANDS: tuple[tuple[str, Decimal], ...] = (
    ("A", Decimal("95")),
    ("A-", Decimal("90")),
    ("B+", Decimal("85")),
    ("B", Decimal("80")),
    ("B-", Decimal("75")),
    ("C+", Decimal("70")),
    ("C", Decimal("65")),
    ("C-", Decimal("60")),
    ("D+", Decimal("55")),
    ("D", Decimal("50")),
)


@dataclass(frozen=True)
class ComputedResultRow:
    roster_entry: object
    theory_subtotal: Decimal
    lab_total: Decimal
    final_total: Decimal | None
    final_grade: str
    is_ready: bool
    readiness_label: str
    missing_components: tuple[str, ...]


@dataclass(frozen=True)
class ActiveTheoryComponent:
    key: str
    field_name: str
    label: str


@dataclass(frozen=True)
class ResultDistribution:
    roster_count: int
    ready_count: int
    incomplete_count: int
    grade_counts: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class OfferingMarksReadiness:
    roster_count: int
    ready_count: int
    incomplete_count: int
    all_ready: bool
    theory_ready: bool
    lab_ready: bool
    theory_missing_components: tuple[str, ...]
    lab_missing_components: tuple[str, ...]


def _round_score(value: Decimal) -> Decimal:
    return value.quantize(ROUNDING_QUANTUM, rounding=ROUNDING_MODE)


def _grade_for_total(total: Decimal) -> str:
    for grade, minimum in GRADE_BANDS:
        if total >= minimum:
            return grade
    return "F"


def get_active_theory_components(scheme: dict) -> list[ActiveTheoryComponent]:
    items = ((scheme.get("components") or {}).get("theory") or {}).get("items") or {}
    ordered = (
        ("test1_mark", ("test1", "Test 1/Assignment")),
        ("mid_mark", ("mid", "Mid")),
        ("test2_mark", ("test2", "Test 2/Assignment")),
        ("final_exam_mark", ("final_exam", "Final Exam")),
    )
    active: list[ActiveTheoryComponent] = []
    for field_name, (key, label) in ordered:
        cfg = items.get(key) or {}
        if cfg.get("enabled") is True:
            active.append(ActiveTheoryComponent(key=key, field_name=field_name, label=label))
    return active


def _lab_config(scheme: dict) -> dict:
    lab = ((scheme.get("components") or {}).get("lab") or {})
    items = (lab.get("items") or {}) if isinstance(lab, dict) else {}
    try:
        activity_count = int((items.get("lab_activity") or {}).get("activity_count") or 0)
    except (TypeError, ValueError):
        activity_count = 0
    return {
        "lab_enabled": bool(scheme.get("lab_enabled")) and bool(lab.get("enabled")),
        "activity_enabled": bool((items.get("lab_activity") or {}).get("enabled")),
        "activity_count": activity_count,
        "mid_enabled": bool((items.get("lab_mid_assessment") or {}).get("enabled")),
        "final_enabled": bool((items.get("lab_final_assessment") or {}).get("enabled")),
    }


def _activity_average(values: list[Decimal]) -> Decimal:
    if not values:
        return Decimal("0")
    return sum(values, Decimal("0")) / Decimal(len(values))


def row_has_lab_gaps(row: ComputedResultRow, theory_labels: set[str]) -> bool:
    return any(label not in theory_labels for label in row.missing_components)


def row_has_theory_gaps(row: ComputedResultRow, theory_labels: set[str]) -> bool:
    return any(label in theory_labels for label in row.missing_components)


def summarize_offering_marks_readiness(
    offering: FinalResultsOffering,
    result_rows: list[ComputedResultRow] | None = None,
) -> OfferingMarksReadiness:
    if result_rows is None:
        result_rows = calculate_offering_results(offering)
    scheme = ensure_assessment_scheme(offering)
    theory_labels = {component.label for component in get_active_theory_components(scheme)}
    lab_enabled = bool(scheme.get("lab_enabled")) and bool(
        ((scheme.get("components") or {}).get("lab") or {}).get("enabled")
    )

    theory_missing: set[str] = set()
    lab_missing: set[str] = set()
    ready_count = 0
    for row in result_rows:
        if row.is_ready:
            ready_count += 1
            continue
        for label in row.missing_components:
            if label in theory_labels:
                theory_missing.add(label)
            else:
                lab_missing.add(label)

    roster_count = len(result_rows)
    incomplete_count = roster_count - ready_count
    theory_ready = not theory_missing
    lab_ready = (not lab_enabled) or not lab_missing
    all_ready = roster_count > 0 and ready_count == roster_count

    return OfferingMarksReadiness(
        roster_count=roster_count,
        ready_count=ready_count,
        incomplete_count=incomplete_count,
        all_ready=all_ready,
        theory_ready=theory_ready,
        lab_ready=lab_ready,
        theory_missing_components=tuple(sorted(theory_missing)),
        lab_missing_components=tuple(sorted(lab_missing, key=_lab_missing_sort_key)),
    )


def _lab_missing_sort_key(label: str) -> tuple[int, str]:
    if label.startswith("Activity "):
        try:
            return (0, f"{int(label.split(' ', 1)[1]):04d}")
        except (IndexError, ValueError):
            pass
    order = {"Lab Mid Assessment": 1, "Lab Final Assessment": 2}
    return (order.get(label, 3), label)


def calculate_offering_results(offering: FinalResultsOffering) -> list[ComputedResultRow]:
    scheme = ensure_assessment_scheme(offering)
    theory_components = get_active_theory_components(scheme)
    lab_cfg = _lab_config(scheme)

    roster = list(
        offering.roster_entries.select_related("theory_marks", "lab_marks")
        .order_by("section_number", "student_number", "id")
    )
    lab_mark_ids = [r.lab_marks.id for r in roster if getattr(r, "lab_marks", None)]
    activities_by_lab_mark: dict[int, dict[int, Decimal | None]] = {}
    if lab_mark_ids:
        for activity in FinalResultsLabActivityMark.objects.filter(lab_mark_id__in=lab_mark_ids).only(
            "lab_mark_id", "activity_no", "mark"
        ):
            bucket = activities_by_lab_mark.setdefault(activity.lab_mark_id, {})
            bucket[activity.activity_no] = activity.mark

    rows: list[ComputedResultRow] = []
    for roster_entry in roster:
        theory_mark = getattr(roster_entry, "theory_marks", None)
        lab_mark = getattr(roster_entry, "lab_marks", None)

        theory_values: list[Decimal] = []
        missing_components: list[str] = []
        for component in theory_components:
            value = getattr(theory_mark, component.field_name, None) if theory_mark else None
            if value is None:
                missing_components.append(component.label)
            else:
                theory_values.append(value)
        theory_subtotal = _round_score(sum(theory_values, Decimal("0")))

        lab_total_raw = Decimal("0")
        if lab_cfg["lab_enabled"]:
            if lab_cfg["activity_enabled"] and lab_cfg["activity_count"] > 0:
                activity_values: list[Decimal] = []
                activity_marks = activities_by_lab_mark.get(getattr(lab_mark, "id", 0), {})
                for activity_no in range(1, lab_cfg["activity_count"] + 1):
                    value = activity_marks.get(activity_no)
                    if value is None:
                        missing_components.append(f"Activity {activity_no}")
                    else:
                        activity_values.append(value)
                lab_total_raw += _activity_average(activity_values)
            if lab_cfg["mid_enabled"]:
                value = getattr(lab_mark, "lab_mid_assessment_mark", None) if lab_mark else None
                if value is None:
                    missing_components.append("Lab Mid Assessment")
                else:
                    lab_total_raw += value
            if lab_cfg["final_enabled"]:
                value = getattr(lab_mark, "lab_final_assessment_mark", None) if lab_mark else None
                if value is None:
                    missing_components.append("Lab Final Assessment")
                else:
                    lab_total_raw += value
        lab_total = _round_score(lab_total_raw)

        is_ready = not missing_components
        final_total = _round_score(theory_subtotal + lab_total) if is_ready else None
        final_grade = _grade_for_total(final_total) if final_total is not None else "—"
        readiness_label = "Ready" if is_ready else "Incomplete"

        rows.append(
            ComputedResultRow(
                roster_entry=roster_entry,
                theory_subtotal=theory_subtotal,
                lab_total=lab_total,
                final_total=final_total,
                final_grade=final_grade,
                is_ready=is_ready,
                readiness_label=readiness_label,
                missing_components=tuple(missing_components),
            )
        )

    return rows


def summarize_result_distribution(rows: list[ComputedResultRow]) -> ResultDistribution:
    # Include "F" explicitly (computed rows can produce "F" even though it is not in GRADE_BANDS).
    counts = {grade: 0 for grade, _minimum in GRADE_BANDS}
    counts["F"] = 0
    ready_count = 0
    for row in rows:
        if not row.is_ready:
            continue
        ready_count += 1
        counts[row.final_grade] = counts.get(row.final_grade, 0) + 1
    roster_count = len(rows)
    incomplete_count = roster_count - ready_count
    ordered_grades = [grade for grade, _minimum in GRADE_BANDS] + ["F"]
    ordered_counts = tuple((grade, counts.get(grade, 0)) for grade in ordered_grades)
    return ResultDistribution(
        roster_count=roster_count,
        ready_count=ready_count,
        incomplete_count=incomplete_count,
        grade_counts=ordered_counts,
    )
