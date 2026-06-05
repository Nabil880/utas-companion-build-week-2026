"""
Curriculum plan Course Type Name as the projection-visible source of truth.

Only official workbook Course Type Name values may drive Projection Engine v2. Legacy
``requirement_type`` must not substitute for missing or invalid ``course_type_name``.
"""

from __future__ import annotations

from typing import Any

from apps.advising.curriculum_course_type_integrity import (
    OFFICIAL_COURSE_TYPE_NAMES,
    OFFICIAL_ELECTIVE_COURSE_TYPE_NAMES,
    OFFICIAL_REQUIRED_COURSE_TYPE_NAMES,
    canonicalize_official_course_type_name,
)
from apps.advising.models import CurriculumPlanCourse as CPC

# Re-exported from curriculum_course_type_integrity for existing imports.
__all__ = [
    "OFFICIAL_COURSE_TYPE_NAMES",
    "OFFICIAL_ELECTIVE_COURSE_TYPE_NAMES",
    "OFFICIAL_REQUIRED_COURSE_TYPE_NAMES",
    "canonicalize_official_course_type_name",
    "normalized_official_course_type_name_strict",
    "visible_projection_course_type_label",
    "plan_course_row_is_elective_for_projection",
    "projection_state_dict_is_elective_row",
]


def normalized_official_course_type_name_strict(pc: CPC) -> str | None:
    """
    Return the canonical official Course Type Name if ``pc.course_type_name`` is valid.

    Blank or non-official values (including legacy Support/Specialization/Foundation) return None.
    ``requirement_type`` is never used for classification.
    """
    raw = " ".join(str(pc.course_type_name or "").strip().split())
    if not raw:
        return None
    c = canonicalize_official_course_type_name(raw)
    if c in OFFICIAL_COURSE_TYPE_NAMES:
        return c
    return None


def visible_projection_course_type_label(*, course_type_name: str | None, requirement_type: str | None) -> str:
    """
    Label used in projection review. Shows stored ``course_type_name`` only — no silent mapping
    from ``requirement_type`` so invalid legacy data remains visible for repair.
    """
    return " ".join(str(course_type_name or "").strip().split())


def plan_course_row_is_elective_for_projection(pc: CPC) -> bool:
    """True only when course_type_name is an official elective type."""
    ct = normalized_official_course_type_name_strict(pc)
    if ct is None:
        return False
    return ct in OFFICIAL_ELECTIVE_COURSE_TYPE_NAMES


def projection_state_dict_is_elective_row(state: dict[str, Any]) -> bool:
    """Serialize-safe elective check for ``candidate_summary.current_level_course_states`` rows."""
    ctn = " ".join(str(state.get("course_type_name") or "").strip().split())
    if not ctn:
        return False
    c = canonicalize_official_course_type_name(ctn)
    return c in OFFICIAL_ELECTIVE_COURSE_TYPE_NAMES
