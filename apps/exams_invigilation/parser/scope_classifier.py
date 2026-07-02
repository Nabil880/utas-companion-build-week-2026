"""Row-kind and schedule-only index scope classification."""

from __future__ import annotations

ROW_PRIMARY_EXAM_DUTY = "PRIMARY_EXAM_DUTY"
ROW_SECTION_CONTINUATION = "SECTION_CONTINUATION"
ROW_COURSE_COMPONENT = "COURSE_COMPONENT"
ROW_UNSUPPORTED_OPERATIONAL = "UNSUPPORTED_OPERATIONAL_DUTY"
ROW_NOISE = "NOISE"

SCOPE_EXPECTED_OUT_OF_CHART = "EXPECTED_OUT_OF_CHART_SCOPE"
SCOPE_POSSIBLE_GAP = "POSSIBLE_SCOPE_GAP"
SCOPE_TRUE_RECONCILIATION_GAP = "TRUE_RECONCILIATION_GAP"

_CHART_SCOPE_PREFIXES = frozenset({"M", "E", "C"})


def resolve_row_kind(*, is_course_component: bool, is_section_continuation: bool) -> str:
    if is_course_component:
        return ROW_COURSE_COMPONENT
    if is_section_continuation:
        return ROW_SECTION_CONTINUATION
    return ROW_PRIMARY_EXAM_DUTY


def _index_prefix(index: str) -> str:
    return (index or "")[:1].upper()


def classify_schedule_only_index(
    index: str,
    *,
    duty: dict,
    chart_regular_indexes: set[str],
    index_duty_counts: dict[str, int],
) -> str:
    """
    Classify a detailed-schedule exam index that does not appear on the staff-duty chart.
    The EECE UNIT chart covers M/E/C regular exam indexes for the unit; not every
    detailed-table row is expected to appear as a chart cell.
    """
    if duty.get("is_section_continuation"):
        return SCOPE_EXPECTED_OUT_OF_CHART
    if index_duty_counts.get(index, 0) > 1:
        return SCOPE_EXPECTED_OUT_OF_CHART
    prefix = _index_prefix(index)
    if prefix not in _CHART_SCOPE_PREFIXES:
        return SCOPE_POSSIBLE_GAP
    same_prefix_on_chart = any(_index_prefix(ci) == prefix for ci in chart_regular_indexes)
    if not same_prefix_on_chart:
        return SCOPE_POSSIBLE_GAP
    return SCOPE_TRUE_RECONCILIATION_GAP
