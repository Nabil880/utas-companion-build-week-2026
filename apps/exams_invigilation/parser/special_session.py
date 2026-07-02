"""Detect and normalize non-standard pre-semester chart date/session columns."""

from __future__ import annotations

import re

# Operational labels — do not invent calendar dates when the PDF is ambiguous.
SPECIAL_SESSION_17_MAY = "SPECIAL_SESSION_17_MAY"
SPECIAL_SESSION_REVIEW_LABEL = "REVIEW_REQUIRED_SPECIAL_SESSION"
LINK_STATUS_SPECIAL_CHART_ONLY = "SPECIAL_SESSION_CHART_ONLY"
LINK_STATUS_LINKED = "LINKED_TO_DETAILED_DUTY"
LINK_STATUS_REVIEW_REQUIRED = "REVIEW_REQUIRED_SPECIAL_SESSION"

_SPECIAL_DATE_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        SPECIAL_SESSION_17_MAY,
        re.compile(r"17\s+and\s+may", re.I),
        "17 and May",
    ),
)


def _clean(value: str) -> str:
    return " ".join((value or "").replace("\u00a0", " ").split()).strip()


def detect_special_session(date_label: str, session_label: str) -> dict | None:
    """
    Return structured special-session metadata when a chart column uses a non-standard date label.
    Does not fabricate ISO calendar dates.
    """
    date_clean = _clean(date_label)
    session_clean = _clean(session_label).replace("\n", " ")
    if not date_clean:
        return None
    for session_key, pattern, display_label in _SPECIAL_DATE_PATTERNS:
        if pattern.search(date_clean):
            normalized_session = session_clean or "unspecified session"
            return {
                "is_special_session": True,
                "special_session_key": session_key,
                "special_session_label": display_label,
                "raw_date_label": date_clean,
                "raw_session_label": session_clean,
                "normalized_session_label": f"{display_label} · {normalized_session}",
                "confidence": 0.9,
            }
    return None


def is_eseries_code(code: str) -> bool:
    compact = re.sub(r"\s+", "", _clean(code)).upper()
    return bool(re.fullmatch(r"E\d+", compact))


def classify_special_session_link(
    *,
    duty_code: str,
    has_detailed_duty: bool,
    is_special_column: bool,
) -> tuple[str, str]:
    """Return (link_status, reason) for a chart cell in a special session column."""
    if has_detailed_duty:
        return LINK_STATUS_LINKED, "Detailed schedule row found for this exam index."
    if is_special_column and is_eseries_code(duty_code):
        return (
            LINK_STATUS_SPECIAL_CHART_ONLY,
            "E-series duty in pre-semester chart column with no detailed schedule row (chart-only special session).",
        )
    if is_special_column:
        return (
            LINK_STATUS_SPECIAL_CHART_ONLY,
            "Duty code in pre-semester chart column with no detailed schedule row.",
        )
    return (
        LINK_STATUS_REVIEW_REQUIRED,
        "Special session column duty could not be linked to a detailed schedule row.",
    )
