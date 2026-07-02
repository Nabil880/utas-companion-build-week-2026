"""
Whether a catalog course type includes a lab/practical component (Course Grade Analysis scheme).
"""

from __future__ import annotations

from apps.final_results.schemes import OVERALL_WEIGHTS


def course_has_practical_lab_component(course) -> bool | None:
    """
    Return True when course type has lab_total > 0, False when lab_total is 0.

    Return None when the course is missing or course_type is unknown — callers should
    preserve legacy behavior (treat as practical applicable).
    """
    if course is None:
        return None
    type_no = getattr(course, "course_type", None)
    if type_no is None:
        return None
    try:
        type_no = int(type_no)
    except (TypeError, ValueError):
        return None
    if type_no not in OVERALL_WEIGHTS:
        return None
    return int(OVERALL_WEIGHTS[type_no]["lab_total"]) > 0
