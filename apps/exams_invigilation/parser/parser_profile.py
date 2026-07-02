"""Parser profiles for official invigilation-duty PDF formats."""

from __future__ import annotations

PARSER_PROFILE_GENERIC_SCHEDULE = "GENERIC_SCHEDULE"
PARSER_PROFILE_OFFICIAL_FINAL_EXAM_WITH_STAFF_CHART = "OFFICIAL_FINAL_EXAM_WITH_STAFF_CHART"

CHART_REQUIRED_PROFILES = frozenset({PARSER_PROFILE_OFFICIAL_FINAL_EXAM_WITH_STAFF_CHART})


def detect_parser_profile(*, chart_found: bool) -> str:
    if chart_found:
        return PARSER_PROFILE_OFFICIAL_FINAL_EXAM_WITH_STAFF_CHART
    return PARSER_PROFILE_GENERIC_SCHEDULE


def chart_required_for_profile(profile: str) -> bool:
    return profile in CHART_REQUIRED_PROFILES
