"""Resolve current invigilation term from AcademicTermSequence (FYP-aligned)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.utils import timezone

from apps.catalog.models import AcademicTermSequence
from apps.final_year_projects.cycle_display import cycle_term_label
from apps.final_year_projects.term_resolution import (
    FYP_TERM_NOT_CONFIGURED,
    fyp_term_config_from_row,
    resolve_current_academic_term_row,
)

INVIG_TERM_NOT_CONFIGURED = (
    "No active academic semester is configured. "
    "Please configure the academic calendar before creating an invigilation cycle."
)

INVIG_SUMMER_TERM_MSG = (
    "Invigilation exam cycles are not available during the summer term. "
    "Try again when the current semester is Fall or Spring."
)


@dataclass(frozen=True)
class InvigilationTermConfig:
    semester: str
    academic_year: str
    term_code: str
    term_label: str
    season_term_label: str


def resolve_current_invigilation_term(
    *, today: date | None = None
) -> tuple[InvigilationTermConfig | None, str]:
    """Current institutional term for invigilation cycle creation."""
    today = today or timezone.localdate()
    row, err = resolve_current_academic_term_row(today=today)
    if not row:
        return None, err or INVIG_TERM_NOT_CONFIGURED
    if row.term_code == AcademicTermSequence.TERM_SUMMER:
        return None, INVIG_SUMMER_TERM_MSG
    config = fyp_term_config_from_row(row, source="invigilation")
    if not config:
        return None, FYP_TERM_NOT_CONFIGURED
    return (
        InvigilationTermConfig(
            semester=config.semester,
            academic_year=config.academic_year,
            term_code=config.term_code,
            term_label=config.term_label,
            season_term_label=cycle_term_label(
                semester=config.semester,
                academic_year=config.academic_year,
            ),
        ),
        "",
    )
