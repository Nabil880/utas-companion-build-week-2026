"""CDP Builder helpers for practical/lab applicability from catalog course type."""

from __future__ import annotations

from apps.catalog.course_practical_lab import course_has_practical_lab_component
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument


def catalog_course_for_cdp(doc: CDPDocument) -> Course | None:
    code = (getattr(doc, "course_code", None) or "").strip()
    if not code:
        return None
    return Course.objects.filter(code__iexact=code).first()


def cdp_requires_practical_lab_component(doc: CDPDocument) -> bool:
    """
    True when the CDP should show/validate/export practical weekly distribution.

    When catalog lookup or course_type is unknown, return True (preserve legacy behavior).
    """
    course = catalog_course_for_cdp(doc)
    flag = course_has_practical_lab_component(course)
    if flag is None:
        return True
    return flag
