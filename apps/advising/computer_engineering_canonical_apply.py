"""
Apply the explicit Computer Engineering canonical curriculum table to persisted rows.

Not heuristic: every field is taken from ``data.computer_engineering_canonical``.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction

from apps.advising.data.canonical_curriculum_row import CanonicalCurriculumRow
from apps.advising.data.computer_engineering_canonical import (
    COMPUTER_ENGINEERING_CANONICAL_ROWS,
    COMPUTER_ENGINEERING_SPECIALIZATION,
)
from apps.advising.models import CurriculumPlan, CurriculumPlanCourse as CPC
from apps.catalog.models import Course


def _recommended_sem(sem_key: str) -> str:
    if sem_key == CPC.SEMESTER_IN_LEVEL_1:
        return "Semester 1"
    if sem_key == CPC.SEMESTER_IN_LEVEL_2:
        return "Semester 2"
    return ""


def _find_existing_pc(plan: CurriculumPlan, code: str, co: Course | None) -> CPC | None:
    if co:
        pc = CPC.objects.filter(plan=plan, course=co).first()
        if pc:
            return pc
    return CPC.objects.filter(plan=plan, planned_course_code=code).first()


def _apply_row_to_plan(plan: CurriculumPlan, row: CanonicalCurriculumRow, display_order: int) -> CPC:
    code = row.code.strip().upper()
    co = Course.objects.filter(code=code).first()
    entry = code
    pc = _find_existing_pc(plan, code, co)

    prereq = (row.prerequisite_code or "").strip()
    coreq = (row.corequisite_code or "").strip()

    payload = {
        "level_bucket": row.level_bucket,
        "semester_in_level": row.semester_in_level,
        "recommended_semester": _recommended_sem(row.semester_in_level),
        "course_type_name": row.course_type_name,
        "prerequisite_code": prereq[:255],
        "corequisite_code": coreq[:255],
        "workbook_course_title": row.title.strip()[:255],
        "display_order": display_order,
        "requirement_type": CPC.derive_requirement_type(course_type_name=row.course_type_name, course_code=entry),
        "course_type_category": CPC.derive_course_type_category(course_type_name=row.course_type_name, course_code=entry),
        "active": True,
        "available_for_next_projection_cycle": True,
    }
    if row.credit_hours is not None:
        payload["credit_hours"] = row.credit_hours

    if co:
        payload["course"] = co
        payload["planned_course_code"] = ""
        payload["planned_course_title"] = ""
    else:
        payload["course"] = None
        payload["planned_course_code"] = code
        payload["planned_course_title"] = row.title.strip()[:255]

    if pc:
        for k, v in payload.items():
            setattr(pc, k, v)
        pc.save()
        return pc

    return CPC.objects.create(plan=plan, **payload)


def apply_computer_engineering_canonical_patch(
    *,
    active_only: bool = True,
    curriculum_version: str | None = None,
) -> dict[str, Any]:
    """
    Replace/update CurriculumPlanCourse rows for Computer Engineering plans so they match
    COMPUTER_ENGINEERING_CANONICAL_ROWS exactly. Rows not in the table are removed from those plans.

    Does not alter catalog Course records.
    """
    qs = CurriculumPlan.objects.filter(specialization=COMPUTER_ENGINEERING_SPECIALIZATION)
    if active_only:
        qs = qs.filter(active=True)
    if curriculum_version:
        qs = qs.filter(curriculum_version=curriculum_version.strip())

    stats: dict[str, Any] = {
        "plans_considered": 0,
        "rows_written": 0,
        "rows_removed": 0,
        "canonical_count": len(COMPUTER_ENGINEERING_CANONICAL_ROWS),
    }

    for plan in qs.order_by("curriculum_version"):
        stats["plans_considered"] += 1
        with transaction.atomic():
            kept_ids: list[int] = []
            for order, row in enumerate(COMPUTER_ENGINEERING_CANONICAL_ROWS):
                pc = _apply_row_to_plan(plan, row, order)
                kept_ids.append(pc.pk)
            _removed, _ = plan.plan_courses.exclude(pk__in=kept_ids).delete()
            stats["rows_written"] += len(kept_ids)
            stats["rows_removed"] += int(_removed)

    return stats


def finalize_computer_engineering_plan_after_workbook_seed(
    *,
    specialization: str,
    curriculum_version: str,
    dry_run: bool,
) -> dict[str, Any] | None:
    """
    After ``seed_eece_curriculum_plans`` writes workbook-derived rows for Computer Engineering,
    re-apply the canonical CE tuple so workbook heuristics cannot regress persisted fields.

    Other specializations are untouched. Does nothing when ``dry_run`` or specialization is not CE.
    """
    if dry_run:
        return None
    if (specialization or "").strip() != COMPUTER_ENGINEERING_SPECIALIZATION:
        return None
    cv = (curriculum_version or "").strip()
    return apply_computer_engineering_canonical_patch(active_only=False, curriculum_version=cv or None)

