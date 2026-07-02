"""Resolve the institutional current Ejada cycle from AcademicTermSequence (Phase 2B)."""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings

EJADA_CYCLE_NOT_CONFIGURED = (
    "Current Ejada cycle is not configured. Please contact an administrator."
)

_TERM_NAMES = {
    "FALL": "Fall",
    "SPRING": "Spring",
}


@dataclass(frozen=True)
class EjadaCurrentCycleConfig:
    cycle_number: int
    academic_year_short: str
    academic_year_display: str
    semester_label: str
    term_code: str
    auto_title: str
    semester_number: int


def resolve_current_ejada_cycle_config() -> EjadaCurrentCycleConfig | None:
    """
    Map the configured institutional semester number to Ejada cycle fields.

    Fails closed when the setting is unset, the catalog row is missing, or the
    term is Summer (Ejada uses cycle 1 = Fall, cycle 2 = Spring only).
    """
    sem_num = getattr(settings, "EJADA_CURRENT_SEMESTER_NUMBER", None)
    if sem_num is None:
        return None

    from apps.catalog.models import AcademicTermSequence

    row = AcademicTermSequence.objects.filter(
        is_active=True,
        semester_number=sem_num,
    ).first()
    if not row:
        return None
    return ejada_cycle_config_from_term_row(row)


def ejada_cycle_config_from_term_row(row) -> EjadaCurrentCycleConfig | None:
    from apps.catalog.models import AcademicTermSequence

    if row.term_code == AcademicTermSequence.TERM_FALL:
        cycle_number = 1
        ay_start = row.year
    elif row.term_code == AcademicTermSequence.TERM_SPRING:
        cycle_number = 2
        ay_start = row.year - 1
    else:
        return None

    ay_end = ay_start + 1
    academic_year_short = f"{ay_start}-{str(ay_end)[-2:]}"
    academic_year_display = f"{ay_start}\u2013{ay_end}"
    term_name = _TERM_NAMES.get(row.term_code, row.get_term_code_display())
    semester_label = f"{term_name} {academic_year_short}"
    auto_title = f"Ejada Cycle {cycle_number} ({academic_year_display})"

    return EjadaCurrentCycleConfig(
        cycle_number=cycle_number,
        academic_year_short=academic_year_short,
        academic_year_display=academic_year_display,
        semester_label=semester_label,
        term_code=row.term_code,
        auto_title=auto_title,
        semester_number=row.semester_number,
    )


def current_ejada_cycle_available() -> bool:
    return resolve_current_ejada_cycle_config() is not None
