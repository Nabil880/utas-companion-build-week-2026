"""
Link plan-only ``CurriculumPlanCourse`` rows (planned_course_code without catalog ``Course``)
to real ``catalog.Course`` records by creating minimal stub courses when needed.

Shared between ``link_curriculum_plan_courses_to_catalog`` and runtime callers (e.g. projection run review).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import transaction
from django.db.models import QuerySet

from apps.catalog.models import Course

if TYPE_CHECKING:
    from apps.advising.models import CurriculumPlan, CurriculumPlanCourse


@dataclass(frozen=True)
class StubCourseDefaults:
    department: str = "Engineering"
    unit: str = ""
    specialization: str = ""
    credit_hours: int = 3
    hours_theory: int = 2
    hours_practical: int = 2
    pass_mark: int = 67
    pass_grade: str = ""
    course_level: str = ""


def _load_workbook_map(workbook_path: str | None) -> tuple[dict, str | None]:
    """Return (code -> workbook row dict, path used or None)."""
    from pathlib import Path

    from apps.catalog.eece_workbook import default_workbook_path, load_workbook_courses

    try:
        wb_path = None
        if workbook_path:
            wb_path = Path(workbook_path)
        else:
            wb_path = default_workbook_path(Path(settings.BASE_DIR))
        if wb_path and wb_path.is_file():
            info, _ = load_workbook_courses(wb_path)
            return info, str(wb_path)
    except Exception:
        pass
    return {}, None


def materialize_stub_plan_course_rows(
    qs: QuerySet,
    *,
    dry_run: bool = False,
    workbook_path: str | None = None,
    defaults: StubCourseDefaults | None = None,
) -> dict[str, int]:
    """
    For each plan row in ``qs`` (course NULL, planned_course_code set), find or create ``Course`` and link.

    Returns counts: ``linked``, ``courses_created``, ``skipped_missing_code``, ``workbook_enriched``.
    """
    from apps.advising.models import CurriculumPlanCourse

    rows = list(qs.order_by("plan__specialization", "plan__curriculum_version", "display_order", "id"))
    if not rows:
        return {"linked": 0, "courses_created": 0, "skipped_missing_code": 0, "workbook_enriched": 0}

    defaults = defaults or StubCourseDefaults()
    workbook_info, _wb_used = _load_workbook_map(workbook_path)

    created = 0
    linked = 0
    skipped_missing_code = 0
    workbook_enriched = 0

    def _process_row(pc: CurriculumPlanCourse) -> None:
        nonlocal created, linked, skipped_missing_code, workbook_enriched
        code = (pc.planned_course_code or "").strip().upper().replace(" ", "")
        if not code:
            skipped_missing_code += 1
            return
        title = (pc.planned_course_title or "").strip()[:255] or code
        wb = workbook_info.get(code)
        credit_hours = defaults.credit_hours
        hours_theory = defaults.hours_theory
        hours_practical = defaults.hours_practical
        pass_mark = defaults.pass_mark
        course_level = ((pc.level_bucket or "").strip()[:64] or defaults.course_level)
        if wb:
            if (wb.title or "").strip():
                title = (wb.title or "").strip()[:255]
            if wb.credit_hours is not None:
                credit_hours = wb.credit_hours
            if wb.hours_theory is not None:
                hours_theory = wb.hours_theory
            if wb.hours_practical is not None:
                hours_practical = wb.hours_practical
            if wb.passing_grade is not None:
                pass_mark = wb.passing_grade
            if not course_level and (wb.study_level or "").strip():
                course_level = (wb.study_level or "").strip()[:64]
            workbook_enriched += 1

        existing = Course.objects.filter(code=code).first()
        if existing:
            course = existing
            would_create = False
        else:
            would_create = True
            if dry_run:
                course = None
            else:
                course = Course.objects.create(
                    code=code,
                    title=title,
                    department=defaults.department,
                    unit=defaults.unit,
                    specialization=defaults.specialization,
                    credit_hours=credit_hours,
                    hours_theory=hours_theory,
                    hours_practical=hours_practical,
                    pass_mark=pass_mark,
                    pass_grade=defaults.pass_grade,
                    course_level=course_level,
                    active=True,
                )

        if would_create:
            created += 1

        if dry_run:
            return

        if course is None:
            return
        pc.course = course
        pc.planned_course_code = ""
        pc.planned_course_title = ""
        pc.save(update_fields=["course", "planned_course_code", "planned_course_title", "updated_at"])
        linked += 1

    if dry_run:
        for pc in rows:
            _process_row(pc)
    else:
        with transaction.atomic():
            for pc in rows:
                _process_row(pc)

    return {
        "linked": linked,
        "courses_created": created,
        "skipped_missing_code": skipped_missing_code,
        "workbook_enriched": workbook_enriched,
    }


def materialize_stub_rows_for_curriculum_plan(plan: CurriculumPlan, *, workbook_path: str | None = None) -> dict[str, int]:
    """Materialize all plan-only rows for a single curriculum plan (non-destructive if nothing to link)."""
    from apps.advising.models import CurriculumPlanCourse

    qs = CurriculumPlanCourse.objects.filter(plan=plan, course__isnull=True).exclude(planned_course_code="")
    return materialize_stub_plan_course_rows(qs, dry_run=False, workbook_path=workbook_path)


def materialize_stub_rows_for_projection_run_plans(projections: list) -> None:
    """Dedupe by plan and materialize once per ``CurriculumPlan`` referenced by projections."""
    seen: set[int] = set()
    for proj in projections:
        plan = getattr(proj, "curriculum_plan", None)
        if not plan or not plan.pk or plan.pk in seen:
            continue
        seen.add(plan.pk)
        materialize_stub_rows_for_curriculum_plan(plan)
