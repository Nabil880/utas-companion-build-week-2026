"""COURSE-WORKSPACE-H2C-A-B — Course Delivery Follow-up (cf03) fixed contract.

A semester has 16 teaching weeks. Staff record actual topic delivery against the
approved CDP weekly topic plan every two weeks, producing eight bi-weekly periods.
"""

from __future__ import annotations

from dataclasses import dataclass

# --- Follow-up record status ---

FOLLOWUP_DRAFT = "DRAFT"
FOLLOWUP_SUBMITTED = "SUBMITTED"
FOLLOWUP_RETURNED = "RETURNED"
FOLLOWUP_COMPLETED = "COMPLETED"

FOLLOWUP_STATUS_CHOICES = (
    (FOLLOWUP_DRAFT, "Draft"),
    (FOLLOWUP_SUBMITTED, "Submitted"),
    (FOLLOWUP_RETURNED, "Returned"),
    (FOLLOWUP_COMPLETED, "Completed"),
)

# --- Per-period entry status ---

ENTRY_NOT_STARTED = "NOT_STARTED"
ENTRY_SAVED = "SAVED"
ENTRY_SUBMITTED = "SUBMITTED"

ENTRY_STATUS_CHOICES = (
    (ENTRY_NOT_STARTED, "Not started"),
    (ENTRY_SAVED, "Saved"),
    (ENTRY_SUBMITTED, "Submitted"),
)

# --- Central Audit Log actions ---

AUDIT_FOLLOWUP_WEEK1_SET = "COURSE_DELIVERY_FOLLOWUP_WEEK1_SET"
AUDIT_FOLLOWUP_CREATED = "COURSE_DELIVERY_FOLLOWUP_CREATED"
AUDIT_FOLLOWUP_UPDATED = "COURSE_DELIVERY_FOLLOWUP_UPDATED"
AUDIT_FOLLOWUP_SUBMITTED = "COURSE_DELIVERY_FOLLOWUP_SUBMITTED"

# Total teaching weeks assumed for a semester.
SEMESTER_TEACHING_WEEKS = 16


@dataclass(frozen=True)
class FollowupPeriodDef:
    period_no: int  # 1..8
    week_no: int  # follow-up week (2, 4, ... 16)
    cdp_week_start: int  # first CDP week covered (1, 3, ... 15)
    cdp_week_end: int  # last CDP week covered (2, 4, ... 16)


FOLLOWUP_PERIODS: tuple[FollowupPeriodDef, ...] = tuple(
    FollowupPeriodDef(
        period_no=i,
        week_no=i * 2,
        cdp_week_start=i * 2 - 1,
        cdp_week_end=i * 2,
    )
    for i in range(1, 9)
)

PERIOD_BY_NO: dict[int, FollowupPeriodDef] = {p.period_no: p for p in FOLLOWUP_PERIODS}

assert len(FOLLOWUP_PERIODS) == 8
assert FOLLOWUP_PERIODS[0].week_no == 2 and FOLLOWUP_PERIODS[0].cdp_week_start == 1
assert FOLLOWUP_PERIODS[-1].week_no == 16 and FOLLOWUP_PERIODS[-1].cdp_week_end == 16
