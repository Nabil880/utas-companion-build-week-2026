"""
Calendar semester labels (S1 / S2 / S3) for Course Audit exports.

Month bands match `apps.exam_moderation.moderation_form_header.step5_semester_calendar_digit`:
Sep–Jan → S1, Feb–Jun → S2, Jul–Aug → S3 (summer).
"""

from __future__ import annotations

from datetime import date

from django.utils import timezone


def semester_s1_s2_s3_for_date(for_date: date) -> str:
    """Map a calendar date to S1, S2, or S3."""
    m = for_date.month
    if m in (9, 10, 11, 12, 1):
        return "S1"
    if m in (2, 3, 4, 5, 6):
        return "S2"
    return "S3"


def resolve_semester_for_course_audit_docx(
    cdp_semester: str | None,
    ref_date: date | None = None,
) -> str:
    """
    Value for the Word template `semester` field.

    CDP often stores a creation-date string in `doc.semester` when no real term was set; that
    must not appear as the audit form semester. Prefer explicit S1/S2/S3 or Fall/Spring/Summer
    from the snapshot; otherwise use the calendar label for `ref_date` (default: today local).
    """
    d = ref_date or timezone.localdate()
    s = (cdp_semester or "").strip()
    if s in ("S1", "S2", "S3"):
        return s
    low = s.lower()
    if low == "fall":
        return "S1"
    if low == "spring":
        return "S2"
    if low == "summer":
        return "S3"
    return semester_s1_s2_s3_for_date(d)
