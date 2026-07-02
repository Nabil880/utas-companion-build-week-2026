from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.cycle_display import build_invigilation_cycle_title, exam_type_label
from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.term_resolution import resolve_current_invigilation_term


@dataclass
class CycleCreateResult:
    ok: bool
    cycle: InvigilationCycle | None = None
    error_message: str = ""
    created: bool = False


def _scope_from_user(user: AbstractBaseUser) -> tuple[str, str]:
    profile = StaffProfile.objects.filter(user=user).first()
    if not profile:
        raise ValueError("A staff profile is required to create an invigilation cycle.")
    unit = (profile.unit or "").strip()
    branch = (profile.branch or UtasBranch.MUSCAT).strip()
    if not unit:
        raise ValueError("Your staff profile must include a unit before creating a cycle.")
    if not branch:
        raise ValueError("Your staff profile must include a branch before creating a cycle.")
    return unit, branch


def find_existing_invigilation_cycle(
    *,
    unit: str,
    branch: str,
    academic_year: str,
    semester: str,
    exam_type: str,
) -> InvigilationCycle | None:
    return InvigilationCycle.objects.filter(
        unit=unit,
        branch=branch,
        academic_year=academic_year,
        semester=semester,
        exam_type=exam_type,
    ).first()


def build_cycle_create_context(*, user: AbstractBaseUser, today: date | None = None) -> dict:
    unit, branch = _scope_from_user(user)
    term_config, err = resolve_current_invigilation_term(today=today)
    if not term_config:
        raise ValueError(err or "The current academic term is not available.")
    branch_display = dict(UtasBranch.choices).get(branch, branch)
    return {
        "unit": unit,
        "branch": branch,
        "branch_display": branch_display,
        "term_config": term_config,
        "scope_subtitle": f"{unit} · {branch_display} · {term_config.season_term_label}",
    }


def build_cycle_create_cards(*, user: AbstractBaseUser, today: date | None = None) -> list[dict]:
    from django.urls import reverse

    context = build_cycle_create_context(user=user, today=today)
    unit = context["unit"]
    branch = context["branch"]
    term_config = context["term_config"]
    cards: list[dict] = []
    for exam_type in (InvigilationCycle.EXAM_TYPE_MIDTERM, InvigilationCycle.EXAM_TYPE_FINAL):
        existing = find_existing_invigilation_cycle(
            unit=unit,
            branch=branch,
            academic_year=term_config.academic_year,
            semester=term_config.semester,
            exam_type=exam_type,
        )
        cards.append(
            {
                "exam_type": exam_type,
                "heading": exam_type_label(exam_type),
                "term_label": term_config.season_term_label,
                "existing_cycle": existing,
                "can_create": existing is None,
                "open_url": reverse("exams_invigilation:cycle_detail", args=[existing.pk])
                if existing
                else None,
            }
        )
    return cards


@transaction.atomic
def create_invigilation_cycle(
    *,
    user: AbstractBaseUser,
    exam_type: str,
    today: date | None = None,
) -> CycleCreateResult:
    if exam_type not in {InvigilationCycle.EXAM_TYPE_MIDTERM, InvigilationCycle.EXAM_TYPE_FINAL}:
        return CycleCreateResult(ok=False, error_message="Choose Midterm Exams or Final Exams.")

    try:
        unit, branch = _scope_from_user(user)
    except ValueError as exc:
        return CycleCreateResult(ok=False, error_message=str(exc))

    term_config, err = resolve_current_invigilation_term(today=today)
    if not term_config:
        return CycleCreateResult(ok=False, error_message=err or "The current academic term is not available.")

    existing = find_existing_invigilation_cycle(
        unit=unit,
        branch=branch,
        academic_year=term_config.academic_year,
        semester=term_config.semester,
        exam_type=exam_type,
    )
    if existing:
        return CycleCreateResult(ok=True, cycle=existing, created=False)

    title = build_invigilation_cycle_title(
        exam_type=exam_type,
        semester=term_config.semester,
        academic_year=term_config.academic_year,
    )
    cycle = InvigilationCycle.objects.create(
        title=title,
        exam_type=exam_type,
        academic_year=term_config.academic_year,
        semester=term_config.semester,
        term_code=term_config.term_code,
        unit=unit,
        branch=branch,
        created_by=user,
        status=InvigilationCycle.STATUS_DRAFT,
    )
    log_invigilation(
        user,
        "INVIGILATION_CYCLE_CREATED",
        "InvigilationCycle",
        cycle.pk,
        after={
            "status": cycle.status,
            "exam_type": cycle.exam_type,
            "title": cycle.title,
            "semester": cycle.semester,
            "academic_year": cycle.academic_year,
            "term_code": cycle.term_code,
            "unit": cycle.unit,
            "branch": cycle.branch,
        },
    )
    return CycleCreateResult(ok=True, cycle=cycle, created=True)


def confirm_extraction(*, user: AbstractBaseUser, cycle: InvigilationCycle) -> tuple[bool, str]:
    if cycle.status not in {
        InvigilationCycle.STATUS_EXTRACTED,
        InvigilationCycle.STATUS_NEEDS_REVIEW,
    }:
        return False, "Extraction must be completed before confirmation."
    latest = cycle.extraction_runs.order_by("-run_number").first()
    if not latest or latest.status != latest.STATUS_COMPLETED:
        return False, "No completed extraction run is available."
    if latest.blocking_issue_count > 0:
        return False, "Resolve blocking extraction issues before confirming."

    cycle.extraction_confirmed_by = user
    cycle.extraction_confirmed_at = timezone.now()
    cycle.save(update_fields=["extraction_confirmed_by", "extraction_confirmed_at", "updated_at"])
    log_invigilation(
        user,
        "INVIGILATION_EXTRACTION_CONFIRMED",
        "InvigilationCycle",
        cycle.pk,
        after={"extraction_run_id": latest.pk, "row_count": latest.row_count},
    )
    return True, ""


DISCARDABLE_STATUSES = frozenset(
    {
        InvigilationCycle.STATUS_DRAFT,
        InvigilationCycle.STATUS_UPLOADED,
        InvigilationCycle.STATUS_EXTRACTED,
        InvigilationCycle.STATUS_NEEDS_REVIEW,
    }
)


@transaction.atomic
def discard_draft_cycle(*, user: AbstractBaseUser, cycle: InvigilationCycle) -> tuple[bool, str]:
    if cycle.status not in DISCARDABLE_STATUSES:
        return False, "Only draft or in-review cycles can have extracted data discarded."

    alias_count_before = cycle.created_staff_aliases.count()
    cycle_id = cycle.pk
    had_pdf = bool(cycle.source_pdf)

    from apps.exams_invigilation.models import (
        ExamDuty,
        ExamSession,
        InvigilationAssignment,
        InvigilationStaffNameMatch,
        PdfExtractionRun,
    )

    InvigilationAssignment.objects.filter(cycle=cycle).delete()
    ExamDuty.objects.filter(cycle=cycle).delete()
    ExamSession.objects.filter(cycle=cycle).delete()
    InvigilationStaffNameMatch.objects.filter(cycle=cycle).delete()
    PdfExtractionRun.objects.filter(cycle=cycle).delete()

    cycle.extraction_confirmed_by = None
    cycle.extraction_confirmed_at = None
    cycle.committee_metadata_json = {}
    cycle.status = InvigilationCycle.STATUS_UPLOADED if had_pdf else InvigilationCycle.STATUS_DRAFT
    cycle.save(
        update_fields=[
            "extraction_confirmed_by",
            "extraction_confirmed_at",
            "committee_metadata_json",
            "status",
            "updated_at",
        ]
    )

    log_invigilation(
        user,
        "INVIGILATION_CYCLE_DISCARDED",
        "InvigilationCycle",
        cycle_id,
        after={
            "status_after": cycle.status,
            "had_pdf": had_pdf,
            "reusable_aliases_preserved": alias_count_before,
        },
    )
    return True, ""
