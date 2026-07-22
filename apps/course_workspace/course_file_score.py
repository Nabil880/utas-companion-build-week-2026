"""COURSE-WORKSPACE-H2C-A-D — current evidence score for Course File Audit rows.

This is a *current* evidence result derived from readiness, not the final
QA-verified result. cf16 / item 8 is excluded from scoring.

Score rule (including H2C-A-E role overlays):
- Rows with system status Available or Not applicable earn full weight.
- Instructor role-excluded rows (cf09–cf12) are marked Not applicable and
  therefore receive full credit so instructors are not penalized for
  coordinator-owned evidence.
- Lecturer course-level rows (cf10–cf12) keep the course-level readiness
  status (Available/Pending/…) and score accordingly.
"""

from __future__ import annotations

from dataclasses import dataclass

from apps.course_workspace.course_file_audit_constants import (
    RESULT_BELOW,
    RESULT_EXCEED,
    RESULT_MEET,
    SCORE_BAND_EXCEED_MIN,
    SCORE_BAND_MEET_MIN,
    SCORE_TOTAL,
    SCORE_WEIGHTS,
    SYSTEM_AVAILABLE,
    SYSTEM_NOT_APPLICABLE,
)

# Statuses that earn a row its full weight.
_FULL_CREDIT_STATUSES = {SYSTEM_AVAILABLE, SYSTEM_NOT_APPLICABLE}


@dataclass(frozen=True)
class CourseFileScore:
    score: float
    total: float
    result_label: str

    @property
    def score_display(self) -> str:
        # Trim trailing ".0" for whole numbers.
        return f"{self.score:g}"

    @property
    def total_display(self) -> str:
        return f"{self.total:g}"


def result_band(score: float) -> str:
    if score >= SCORE_BAND_EXCEED_MIN:
        return RESULT_EXCEED
    if score >= SCORE_BAND_MEET_MIN:
        return RESULT_MEET
    return RESULT_BELOW


def compute_course_file_score(readiness_rows) -> CourseFileScore:
    """Sum weights for full-credit rows. cf16 (not in SCORE_WEIGHTS) is excluded."""
    total = 0.0
    for row in readiness_rows:
        weight = SCORE_WEIGHTS.get(row.item_key)
        if weight is None:
            continue
        if row.system_status in _FULL_CREDIT_STATUSES:
            total += weight
    total = round(total, 1)
    return CourseFileScore(score=total, total=SCORE_TOTAL, result_label=result_band(total))
