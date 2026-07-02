"""
Per-student exam status totals for Student Marks Report.

Roster entries without a theory mark row are counted as Took exam — blank theory rows
are created by ensure_blank_mark_records_for_offering() when roster is confirmed
and when theory marks entry is opened.
"""

from __future__ import annotations

from apps.final_results.models import FinalResultsTheoryMark


def _default_exam_status() -> str:
    return FinalResultsTheoryMark.EXAM_STATUS_TOOK_EXAM


def derive_student_exam_status_totals(offering) -> dict:
    """
    Return derived Student Marks Report totals from roster + theory mark status.

    Keys:
        registered_students, took_final_exam, withdrawn, debarred,
        missed_final, cheating_cases, by_status
    """
    roster_ids = list(offering.roster_entries.order_by("id").values_list("id", flat=True))
    registered = len(roster_ids)
    if not roster_ids:
        return {
            "registered_students": 0,
            "took_final_exam": 0,
            "withdrawn": 0,
            "debarred": 0,
            "missed_final": 0,
            "cheating_cases": 0,
            "by_status": {code: 0 for code, _ in FinalResultsTheoryMark.EXAM_STATUS_CHOICES},
        }

    theory_by_roster = {
        tm.roster_entry_id: tm
        for tm in FinalResultsTheoryMark.objects.filter(roster_entry_id__in=roster_ids).only(
            "roster_entry_id", "exam_status"
        )
    }
    by_status = {code: 0 for code, _ in FinalResultsTheoryMark.EXAM_STATUS_CHOICES}
    allowed = set(by_status)
    for roster_id in roster_ids:
        tm = theory_by_roster.get(roster_id)
        status = tm.exam_status if tm else _default_exam_status()
        if status not in allowed:
            status = _default_exam_status()
        by_status[status] = by_status.get(status, 0) + 1

    return {
        "registered_students": registered,
        "took_final_exam": by_status[FinalResultsTheoryMark.EXAM_STATUS_TOOK_EXAM],
        "withdrawn": by_status[FinalResultsTheoryMark.EXAM_STATUS_WITHDRAWN],
        "debarred": by_status[FinalResultsTheoryMark.EXAM_STATUS_DEBARRED],
        "missed_final": by_status[FinalResultsTheoryMark.EXAM_STATUS_ABSENT],
        "cheating_cases": by_status[FinalResultsTheoryMark.EXAM_STATUS_CHEATING_CASE],
        "by_status": by_status,
    }


def valid_exam_status(value: str | None) -> str:
    allowed = {code for code, _ in FinalResultsTheoryMark.EXAM_STATUS_CHOICES}
    if value in allowed:
        return value
    return _default_exam_status()


def exam_status_report_label(status: str | None) -> str:
    """Staff-facing label for Student Marks Report tables (CGA-R2 source values)."""
    labels = {
        FinalResultsTheoryMark.EXAM_STATUS_TOOK_EXAM: "Took final exam",
        FinalResultsTheoryMark.EXAM_STATUS_ABSENT: "Missed final",
        FinalResultsTheoryMark.EXAM_STATUS_WITHDRAWN: "Withdrawn",
        FinalResultsTheoryMark.EXAM_STATUS_DEBARRED: "Debarred",
        FinalResultsTheoryMark.EXAM_STATUS_CHEATING_CASE: "Cheating case",
    }
    if status in labels:
        return labels[status]
    return labels[_default_exam_status()]
