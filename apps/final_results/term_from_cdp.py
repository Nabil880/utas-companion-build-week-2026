"""
Derive semester / academic year strings for Course Grade Analysis from CDP fields.

Aligns with Exam Moderation behaviour: creation-date placeholders in `semester`
are treated as unknown; empty values fall back to calendar defaults.
"""

from __future__ import annotations

import re
from datetime import date

from django.utils import timezone

_CREATION_DATE_SEMESTER_RX = re.compile(r"^\d{2}\s+[A-Za-z]{3}\s+\d{4}$")


def default_academic_year() -> str:
    y = date.today().year
    return f"{y}-{str(y + 1)[-2:]}"


def default_semester_digit() -> str:
    m = timezone.localdate().month
    if m in (9, 10, 11, 12, 1):
        return "1"
    if m in (2, 3, 4, 5, 6):
        return "2"
    return "3"


def normalize_semester_value(value: str) -> str:
    s = (value or "").strip()
    if not s:
        return ""
    if _CREATION_DATE_SEMESTER_RX.match(s):
        return ""
    return s


def semester_and_year_for_cdp(*, semester_raw: str, academic_year_raw: str) -> tuple[str, str]:
    sem = normalize_semester_value(semester_raw or "").strip() or default_semester_digit()
    ay = (academic_year_raw or "").strip() or default_academic_year()
    return sem, ay
