"""Official duty counts for staff matching review (ledger-backed)."""

from __future__ import annotations

from dataclasses import dataclass, field

from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.services.staff_duty_ledger_services import (
    StaffDutyLedgerSummary,
    build_duty_ledger_summaries_for_cycle,
    official_duty_summary_for_identity,
)


@dataclass
class StaffDutyReviewSummary:
    identity_key: str
    official_duty_count: int = 0
    duty_codes: list[str] = field(default_factory=list)
    linked_schedule_duty_count: int = 0
    chart_only_standby_count: int = 0
    is_chart_backed: bool = False
    legacy_assignment_count: int = 0


def _to_review_summary(ledger: StaffDutyLedgerSummary) -> StaffDutyReviewSummary:
    return StaffDutyReviewSummary(
        identity_key=ledger.identity_key,
        official_duty_count=ledger.official_duty_count,
        duty_codes=ledger.duty_codes,
        linked_schedule_duty_count=ledger.linked_schedule_duty_count,
        chart_only_standby_count=ledger.other_duty_count,
        is_chart_backed=ledger.is_chart_backed,
        legacy_assignment_count=ledger.legacy_assignment_count,
    )


def build_duty_summaries_for_cycle(cycle: InvigilationCycle) -> dict[str, StaffDutyReviewSummary]:
    ledger_summaries = build_duty_ledger_summaries_for_cycle(cycle)
    return {key: _to_review_summary(summary) for key, summary in ledger_summaries.items()}


def duty_summary_for_identity(
    cycle: InvigilationCycle,
    identity_key: str,
    *,
    summaries: dict[str, StaffDutyReviewSummary] | None = None,
) -> StaffDutyReviewSummary:
    if summaries is not None:
        return summaries.get(identity_key) or StaffDutyReviewSummary(identity_key=identity_key)
    ledger = official_duty_summary_for_identity(cycle, identity_key)
    return _to_review_summary(ledger)
