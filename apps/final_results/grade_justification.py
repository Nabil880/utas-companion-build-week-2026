"""
Phase 3C: A-grade and fail-rate justification thresholds before lecturer submits Final Results.

Uses the same saved partial-grade letter distribution as the Student Marks Report
(`build_student_marks_report_marks_table` + `offering_saved_grades_complete_for_approval`).
"""
from __future__ import annotations

from decimal import Decimal

from apps.final_results.reporting import (
    build_student_marks_report_marks_table,
    offering_saved_grades_complete_for_approval,
)

# HoU may later want A and A- grouped; keep a single constant for the A-only rule in this phase.
GRADE_JUSTIFICATION_A_LETTER_EXACT = "A"

# Percent thresholds (strictly greater than this value triggers justification).
GRADE_JUSTIFICATION_A_RATE_THRESHOLD_PERCENT = Decimal("20")
GRADE_JUSTIFICATION_FAIL_RATE_THRESHOLD_PERCENT = Decimal("20")

# Letter ordering: best (low index) to worst for pass/fail comparison vs course pass_grade.
FULL_COURSE_LETTER_ORDER: tuple[str, ...] = (
    "A",
    "A-",
    "B+",
    "B",
    "B-",
    "C+",
    "C",
    "C-",
    "D+",
    "D",
    "F",
)

COUNT_KEY_BY_LETTER: dict[str, str] = {
    "A": "a",
    "A-": "a_minus",
    "B+": "b_plus",
    "B": "b",
    "B-": "b_minus",
    "C+": "c_plus",
    "C": "c",
    "C-": "c_minus",
    "D+": "d_plus",
    "D": "d",
    "F": "f",
}


def normalized_course_pass_grade(pass_grade: str | None) -> str:
    g = (pass_grade or "").strip()
    if g in FULL_COURSE_LETTER_ORDER:
        return g
    return "C"


def letter_rank_index(letter: str) -> int | None:
    if letter not in FULL_COURSE_LETTER_ORDER:
        return None
    return FULL_COURSE_LETTER_ORDER.index(letter)


def is_failed_letter(letter: str, pass_grade: str) -> bool:
    """True when saved letter grade is strictly worse than the course passing letter."""
    if letter == "FW":
        # Only if distribution ever assigns FW from saved totals (currently unused).
        return True
    pi = letter_rank_index(normalized_course_pass_grade(pass_grade))
    li = letter_rank_index(letter)
    if pi is None or li is None:
        return letter == "F"
    return li > pi


def fail_count_from_distribution_counts(counts: dict, pass_grade: str) -> int:
    total = 0
    for letter in FULL_COURSE_LETTER_ORDER:
        if not is_failed_letter(letter, pass_grade):
            continue
        key = COUNT_KEY_BY_LETTER.get(letter)
        if key:
            total += int(counts.get(key) or 0)
    total += int(counts.get("fw") or 0)
    return total


def compute_grade_justification_metrics(offering) -> dict:
    """
    Returns display values and booleans. ``evaluated`` is True only when saved grades are
    complete for approval (same gate as submission readiness for final totals).
    """
    base = {
        "evaluated": False,
        "reason": "",
        "included_count": 0,
        "high_a_count": 0,
        "fail_count": 0,
        "high_a_percentage": None,
        "fail_percentage": None,
        "high_a_percentage_display": "—",
        "fail_percentage_display": "—",
        "high_a_threshold_exceeded": False,
        "fail_threshold_exceeded": False,
        "pass_grade_used": normalized_course_pass_grade(getattr(offering.course, "pass_grade", None)),
    }
    if not offering.roster_entries.exists():
        return {**base, "reason": "no_roster"}
    if not offering_saved_grades_complete_for_approval(offering):
        return {**base, "reason": "incomplete_saved_grades"}

    table = build_student_marks_report_marks_table(offering)
    cd = table.get("current_distribution") or {}
    included = int(cd.get("included_count") or 0)
    counts = cd.get("counts") or {}
    if included <= 0:
        return {**base, "reason": "no_included_grades", "included_count": 0}

    pass_g = base["pass_grade_used"]
    a_count = int(counts.get("a") or 0)
    fail_n = fail_count_from_distribution_counts(counts, pass_g)

    a_pct = (Decimal(a_count) * Decimal("100")) / Decimal(included)
    fail_pct = (Decimal(fail_n) * Decimal("100")) / Decimal(included)
    a_pct_q = a_pct.quantize(Decimal("0.01"))
    fail_pct_q = fail_pct.quantize(Decimal("0.01"))

    a_exceeds = a_pct_q > GRADE_JUSTIFICATION_A_RATE_THRESHOLD_PERCENT
    fail_exceeds = fail_pct_q > GRADE_JUSTIFICATION_FAIL_RATE_THRESHOLD_PERCENT

    return {
        "evaluated": True,
        "reason": "",
        "included_count": included,
        "high_a_count": a_count,
        "fail_count": fail_n,
        "high_a_percentage": a_pct_q,
        "fail_percentage": fail_pct_q,
        "high_a_percentage_display": f"{a_pct_q}%",
        "fail_percentage_display": f"{fail_pct_q}%",
        "high_a_threshold_exceeded": a_exceeds,
        "fail_threshold_exceeded": fail_exceeds,
        "pass_grade_used": pass_g,
    }


def grade_justification_submission_blockers(offering) -> list[str]:
    """User-visible messages when submit to AC must be blocked."""
    m = compute_grade_justification_metrics(offering)
    if not m["evaluated"]:
        return []
    msgs: list[str] = []
    if m["high_a_threshold_exceeded"] and not (offering.high_a_justification or "").strip():
        msgs.append("Please provide justification because A-grade percentage exceeds 20%.")
    if m["fail_threshold_exceeded"] and not (offering.fail_justification or "").strip():
        msgs.append("Please provide justification because fail percentage exceeds 20%.")
    return msgs


def docx_grade_justification_fields(offering) -> dict[str, str]:
    m = compute_grade_justification_metrics(offering)
    def _txt(v: str | None) -> str:
        s = (v or "").strip()
        return s if s else "—"

    return {
        "high_a_percentage": m["high_a_percentage_display"] if m["evaluated"] else "—",
        "high_a_justification": _txt(getattr(offering, "high_a_justification", None)),
        "fail_percentage": m["fail_percentage_display"] if m["evaluated"] else "—",
        "fail_justification": _txt(getattr(offering, "fail_justification", None)),
    }


def user_may_view_grade_justification_summary(user) -> bool:
    from apps.accounts.role_resolution import user_effective_role_in

    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return bool(user_effective_role_in(user, "PROGRAM_COORDINATOR", "HOU", "HOD"))


def offering_matches_grade_justification_summary_row(offering, metrics: dict | None = None) -> bool:
    """Filter for PC/HoU summary: high rates or any persisted justification text."""
    m = metrics if metrics is not None else compute_grade_justification_metrics(offering)
    has_text = (offering.high_a_justification or "").strip() or (offering.fail_justification or "").strip()
    if has_text:
        return True
    if m.get("evaluated") and (
        m.get("high_a_threshold_exceeded") or m.get("fail_threshold_exceeded")
    ):
        return True
    return False
