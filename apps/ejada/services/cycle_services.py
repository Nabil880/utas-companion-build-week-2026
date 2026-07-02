from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser
from django.db import IntegrityError, transaction

from apps.ejada.audit import log_ejada
from apps.ejada.models import EjadaCycle
from apps.ejada.term_helpers import (
    EJADA_CYCLE_NOT_CONFIGURED,
    resolve_current_ejada_cycle_config,
)


@dataclass
class StartCurrentCycleResult:
    ok: bool
    cycle: EjadaCycle | None = None
    error_message: str = ""
    already_exists: bool = False


@transaction.atomic
def create_ejada_cycle(*, user: AbstractBaseUser, form) -> EjadaCycle:
    cycle = form.save(commit=False)
    cycle.created_by = user
    cycle.status = EjadaCycle.STATUS_DRAFT
    cycle.save()
    log_ejada(
        user,
        "EJADA_CYCLE_CREATED",
        "EjadaCycle",
        cycle.pk,
        after={
            "title": cycle.display_title,
            "status": cycle.status,
            "academic_year": cycle.academic_year,
            "semester": cycle.semester,
            "term_code": cycle.term_code,
            "unit": cycle.unit,
            "branch": cycle.branch,
        },
    )
    return cycle


def find_existing_cycle_for_config(*, unit: str, branch: str, config) -> EjadaCycle | None:
    return EjadaCycle.objects.filter(
        unit=unit,
        branch=branch,
        academic_year=config.academic_year_short,
        semester=config.semester_label,
    ).first()


@transaction.atomic
def start_current_ejada_cycle(*, user: AbstractBaseUser) -> StartCurrentCycleResult:
    config = resolve_current_ejada_cycle_config()
    if not config:
        return StartCurrentCycleResult(ok=False, error_message=EJADA_CYCLE_NOT_CONFIGURED)

    profile = getattr(user, "staff_profile", None)
    if not profile:
        return StartCurrentCycleResult(ok=False, error_message=EJADA_CYCLE_NOT_CONFIGURED)

    unit = (profile.unit or "").strip()
    branch = (profile.branch or "").strip()
    if not unit or not branch:
        return StartCurrentCycleResult(
            ok=False,
            error_message="Your staff profile must have unit and branch set before starting an Ejada cycle.",
        )

    existing = find_existing_cycle_for_config(unit=unit, branch=branch, config=config)
    if existing:
        return StartCurrentCycleResult(ok=True, cycle=existing, already_exists=True)

    cycle = EjadaCycle(
        title=config.auto_title,
        academic_year=config.academic_year_short,
        semester=config.semester_label,
        term_code=config.term_code,
        unit=unit,
        branch=branch,
        created_by=user,
        status=EjadaCycle.STATUS_DRAFT,
    )
    try:
        cycle.save()
    except IntegrityError:
        existing = find_existing_cycle_for_config(unit=unit, branch=branch, config=config)
        if existing:
            return StartCurrentCycleResult(ok=True, cycle=existing, already_exists=True)
        raise

    log_ejada(
        user,
        "EJADA_CYCLE_CREATED",
        "EjadaCycle",
        cycle.pk,
        after={
            "title": cycle.display_title,
            "status": cycle.status,
            "academic_year": cycle.academic_year,
            "semester": cycle.semester,
            "term_code": cycle.term_code,
            "unit": cycle.unit,
            "branch": cycle.branch,
            "auto_started": True,
        },
    )
    return StartCurrentCycleResult(ok=True, cycle=cycle, already_exists=False)
