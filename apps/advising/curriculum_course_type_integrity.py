"""
Official CurriculumPlanCourse.course_type_name integrity helpers and canonical repair.

Single source of truth for allowed workbook-facing Course Type Name strings used in advising.
Projection Engine v2 and admin validation must align with this set — no silent legacy label mapping.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.db import transaction

from apps.advising.data.computer_engineering_canonical import (
    COMPUTER_ENGINEERING_CANONICAL_ROWS,
    COMPUTER_ENGINEERING_SPECIALIZATION,
)
from apps.advising.data.electrical_engineering_canonical import (
    ELECTRICAL_ENGINEERING_CANONICAL_ROWS,
    ELECTRICAL_ENGINEERING_SPECIALIZATION,
)
from apps.advising.data.electronics_communication_engineering_canonical import (
    ELECTRONICS_COMMUNICATION_ENGINEERING_CANONICAL_ROWS,
    ELECTRONICS_COMMUNICATION_ENGINEERING_SPECIALIZATION,
)
from apps.advising.models import CurriculumPlan, CurriculumPlanCourse as CPC

OFFICIAL_REQUIRED_COURSE_TYPE_NAMES = frozenset(
    {
        CPC.COURSE_TYPE_NAME_UNIVERSITY,
        CPC.COURSE_TYPE_NAME_COLLEGE,
        CPC.COURSE_TYPE_NAME_DEPARTMENT,
    }
)

OFFICIAL_ELECTIVE_COURSE_TYPE_NAMES = frozenset(
    {
        CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
        CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
        CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
        CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_III,
    }
)

OFFICIAL_COURSE_TYPE_NAMES = OFFICIAL_REQUIRED_COURSE_TYPE_NAMES | OFFICIAL_ELECTIVE_COURSE_TYPE_NAMES


def canonicalize_official_course_type_name(raw: str) -> str:
    """
    Normalize casing so official Course Type Names match the canonical strings.
    Non-official strings are returned trimmed but otherwise unchanged (for integrity detection).
    """
    s = " ".join((raw or "").strip().split())
    if not s:
        return ""
    if s in OFFICIAL_COURSE_TYPE_NAMES:
        return s
    lowered = s.casefold()
    for k in OFFICIAL_COURSE_TYPE_NAMES:
        if k.casefold() == lowered:
            return k
    return s


CANONICAL_ROWS_BY_SPECIALIZATION: dict[str, tuple] = {
    COMPUTER_ENGINEERING_SPECIALIZATION: COMPUTER_ENGINEERING_CANONICAL_ROWS,
    ELECTRICAL_ENGINEERING_SPECIALIZATION: ELECTRICAL_ENGINEERING_CANONICAL_ROWS,
    ELECTRONICS_COMMUNICATION_ENGINEERING_SPECIALIZATION: ELECTRONICS_COMMUNICATION_ENGINEERING_CANONICAL_ROWS,
}

# Active 2026 curriculum plans targeted for audit/repair (must match plan.specialization strings).
TARGET_2026_SPECIALIZATIONS = frozenset(CANONICAL_ROWS_BY_SPECIALIZATION.keys())


def is_official_course_type_name(value: str | None) -> bool:
    if not (value or "").strip():
        return False
    c = canonicalize_official_course_type_name(value)
    return c in OFFICIAL_COURSE_TYPE_NAMES


def validate_course_type_name_value(value: str | None) -> None:
    """Raise ValidationError when non-blank value is not an official Course Type Name."""
    from django.core.exceptions import ValidationError

    raw = " ".join(str(value or "").strip().split())
    if not raw:
        return
    if not is_official_course_type_name(raw):
        raise ValidationError(
            f"Course Type Name must be one of the official workbook labels: {', '.join(sorted(OFFICIAL_COURSE_TYPE_NAMES))}.",
            code="invalid_course_type_name",
        )


def canonical_course_type_map_for_specialization(specialization: str) -> dict[str, str]:
    """Map normalized course code -> official course_type_name from Python canonical tables."""
    rows = CANONICAL_ROWS_BY_SPECIALIZATION.get((specialization or "").strip())
    if not rows:
        return {}
    out: dict[str, str] = {}
    for row in rows:
        code = row.code.strip().upper()
        out[code] = row.course_type_name
    return out


def _entry_code_upper(pc: CPC) -> str:
    if pc.course_id:
        return (pc.course.code or "").strip().upper()
    return (pc.planned_course_code or "").strip().upper()


@dataclass
class AuditReport:
    specialization: str
    curriculum_version: str
    plan_id: int | None
    distinct_course_type_names: list[str]
    invalid_rows: list[dict[str, Any]]
    unresolved_codes: list[str]


def audit_curriculum_plan(plan: CurriculumPlan) -> AuditReport:
    distinct: set[str] = set()
    invalid: list[dict[str, Any]] = []
    cmap = canonical_course_type_map_for_specialization(plan.specialization)
    unresolved: list[str] = []

    for pc in plan.plan_courses.all():
        raw = " ".join(str(pc.course_type_name or "").strip().split())
        if raw:
            distinct.add(raw)
        code = _entry_code_upper(pc)
        if not raw:
            invalid.append(
                {
                    "pk": pc.pk,
                    "code": code,
                    "issue": "blank_course_type_name",
                    "stored": "",
                }
            )
        elif not is_official_course_type_name(raw):
            invalid.append(
                {
                    "pk": pc.pk,
                    "code": code,
                    "issue": "invalid_course_type_name",
                    "stored": raw,
                }
            )
        if code and code not in cmap:
            unresolved.append(code)

    unresolved = sorted(set(unresolved))
    return AuditReport(
        specialization=plan.specialization,
        curriculum_version=plan.curriculum_version,
        plan_id=plan.pk,
        distinct_course_type_names=sorted(distinct),
        invalid_rows=invalid,
        unresolved_codes=unresolved,
    )


@dataclass
class RepairResult:
    updated: int
    unresolved_codes: list[str]


def repair_curriculum_plan_course_types_from_canonical(
    plan: CurriculumPlan,
    *,
    dry_run: bool = False,
) -> RepairResult:
    """
    Set course_type_name (and derived requirement_type / course_type_category) from canonical
    Python tables, matched by planned_course_code or course.code.
    """
    cmap = canonical_course_type_map_for_specialization(plan.specialization)
    unresolved: list[str] = []
    updated = 0

    def process_rows() -> None:
        nonlocal updated
        for pc in plan.plan_courses.select_related("course").all():
            code = _entry_code_upper(pc)
            if not code:
                continue
            canon_type = cmap.get(code)
            if canon_type is None:
                unresolved.append(code)
                continue
            if pc.course_type_name == canon_type:
                continue
            updated += 1
            if dry_run:
                continue
            pc.course_type_name = canon_type
            pc.requirement_type = CPC.derive_requirement_type(course_type_name=canon_type, course_code=code)
            pc.course_type_category = CPC.derive_course_type_category(course_type_name=canon_type, course_code=code)
            pc.save(update_fields=["course_type_name", "requirement_type", "course_type_category", "updated_at"])

    if dry_run:
        process_rows()
    else:
        with transaction.atomic():
            process_rows()

    return RepairResult(updated=updated, unresolved_codes=sorted(set(unresolved)))


def collect_curriculum_course_type_issues(plan_courses: list[CPC]) -> list[str]:
    """Advisor-facing messages for blank or non-official course_type_name values."""
    msgs: list[str] = []
    seen: set[str] = set()
    for pc in plan_courses:
        raw = " ".join(str(pc.course_type_name or "").strip().split())
        code = _entry_code_upper(pc) or getattr(pc, "entry_code", "") or str(pc.pk)
        if not raw:
            m = f"Blank curriculum course type for {code}: repair the active curriculum plan."
        elif not is_official_course_type_name(raw):
            m = f"Invalid curriculum course type for {code}: {raw}. Please repair the active curriculum plan."
        else:
            continue
        if m not in seen:
            seen.add(m)
            msgs.append(m)
    return msgs
