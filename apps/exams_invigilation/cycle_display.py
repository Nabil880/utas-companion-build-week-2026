"""Staff-facing invigilation cycle titles and labels."""

from __future__ import annotations

from apps.exams_invigilation.models import InvigilationCycle
from apps.final_year_projects.cycle_display import cycle_term_label


def exam_type_label(exam_type: str) -> str:
    if exam_type == InvigilationCycle.EXAM_TYPE_MIDTERM:
        return "Midterm Exams"
    if exam_type == InvigilationCycle.EXAM_TYPE_FINAL:
        return "Final Exams"
    return exam_type or "Exams"


def build_invigilation_cycle_title(*, exam_type: str, semester: str, academic_year: str) -> str:
    """e.g. Spring 2026 — Final Exams from S2 + 2025-26."""
    term = cycle_term_label(semester=semester, academic_year=academic_year)
    return f"{term} — {exam_type_label(exam_type)}"
