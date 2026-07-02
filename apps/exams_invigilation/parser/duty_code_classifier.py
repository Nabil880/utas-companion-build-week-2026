"""Normalize and classify consolidated staff-duty chart codes."""

from __future__ import annotations

import re

CHART_TITLE_MARKER = "eece unit-exam & invigilation duties"

CLASS_REGULAR_EXAM_INDEX = "REGULAR_EXAM_INDEX"
CLASS_STANDBY_DUTY = "STANDBY_DUTY"
CLASS_RHS_DUTY = "RHS_DUTY"
CLASS_SUPPORTING_REQUIREMENT = "SUPPORTING_REQUIREMENT"
CLASS_COMMITTEE_OR_ADMIN = "COMMITTEE_OR_ADMIN"
CLASS_NON_DUTY_MARKER = "NON_DUTY_MARKER"
CLASS_UNKNOWN_CODE = "UNKNOWN_CODE"

CHART_DUTY_COUNT_MARKER_EXAM = "EXAM"
CHART_DUTY_COUNT_MARKER_STD = "STD"

_NON_DUTY_MARKERS = frozenset(
    {
        "EXAM",
        "ABROAD WORK ASSIGNMENT",
        "STD",
        "HOD COORDINATOR",
        "HOU COORDINATOR/FESC",
    }
)

_COMMITTEE_MARKERS = frozenset({"PC", "HOU", "HOD", "COORDINATOR"})

_CODE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (CLASS_SUPPORTING_REQUIREMENT, re.compile(r"^SRD\d+$", re.I)),
    (CLASS_COMMITTEE_OR_ADMIN, re.compile(r"^FESC\d+$", re.I)),
    (CLASS_RHS_DUTY, re.compile(r"^RC\d+$", re.I)),
    (CLASS_RHS_DUTY, re.compile(r"^RHS$", re.I)),
    (CLASS_RHS_DUTY, re.compile(r"^R\d+$", re.I)),
    (CLASS_STANDBY_DUTY, re.compile(r"^S\d+$", re.I)),
    (CLASS_REGULAR_EXAM_INDEX, re.compile(r"^M\d+$", re.I)),
    (CLASS_REGULAR_EXAM_INDEX, re.compile(r"^E\d+$", re.I)),
    (CLASS_REGULAR_EXAM_INDEX, re.compile(r"^C\d+$", re.I)),
    (CLASS_UNKNOWN_CODE, re.compile(r"^RE\d+$", re.I)),
)

_RE_TYP_O_TO_E_SERIES = re.compile(r"^Re(\d+)$", re.I)
_FESC_CODE = re.compile(r"^FESC\d+$", re.I)


def _clean(value: str) -> str:
    return " ".join((value or "").replace("\u00a0", " ").split()).strip()


def text_looks_like_staff_duty_chart_title(text: str) -> bool:
    return CHART_TITLE_MARKER in _clean(text).casefold()


def normalize_duty_code(raw: str) -> str:
    text = _clean(raw)
    if not text:
        return ""
    upper = text.upper()
    if upper in {"EXAM"}:
        return CHART_DUTY_COUNT_MARKER_EXAM
    if upper.startswith("ABROAD"):
        return "ABROAD WORK ASSIGNMENT"
    compact = re.sub(r"\s+", "", text)
    re_typo = _RE_TYP_O_TO_E_SERIES.match(compact)
    if re_typo:
        return f"E{int(re_typo.group(1))}"
    if re.fullmatch(r"[Mm]\d+", compact):
        return f"M{int(compact[1:])}"
    if re.fullmatch(r"[Ee]\d+", compact):
        return f"E{int(compact[1:])}"
    if re.fullmatch(r"[Cc]\d+", compact):
        return f"C{int(compact[1:])}"
    if re.fullmatch(r"[Ss]\d+", compact):
        return f"S{int(compact[1:])}"
    if re.fullmatch(r"[Rr]\d+", compact):
        return f"R{int(compact[1:])}"
    if re.fullmatch(r"RC\d+", compact, re.I):
        return compact.upper()
    if re.fullmatch(r"SRD\d+", compact, re.I):
        return compact.upper()
    if re.fullmatch(r"FESC\d+", compact, re.I):
        return compact.upper()
    if re.fullmatch(r"RE\d+", compact, re.I):
        return compact.upper()
    if upper in _COMMITTEE_MARKERS:
        return upper
    if upper == CHART_DUTY_COUNT_MARKER_STD:
        return CHART_DUTY_COUNT_MARKER_STD
    return compact.upper() if compact else upper


def classify_duty_code(raw: str) -> str:
    normalized = normalize_duty_code(raw)
    if not normalized:
        return CLASS_NON_DUTY_MARKER
    if normalized in {"ABROAD WORK ASSIGNMENT", "HOD COORDINATOR", "HOU COORDINATOR/FESC"}:
        return CLASS_NON_DUTY_MARKER
    if normalized in _COMMITTEE_MARKERS:
        return CLASS_COMMITTEE_OR_ADMIN
    if _FESC_CODE.match(normalized):
        return CLASS_COMMITTEE_OR_ADMIN
    for classification, pattern in _CODE_PATTERNS:
        if pattern.match(normalized):
            return classification
    if normalized == CHART_DUTY_COUNT_MARKER_EXAM:
        return CLASS_NON_DUTY_MARKER
    if normalized == CHART_DUTY_COUNT_MARKER_STD:
        return CLASS_NON_DUTY_MARKER
    return CLASS_UNKNOWN_CODE


def is_regular_exam_index_code(code: str) -> bool:
    return classify_duty_code(code) == CLASS_REGULAR_EXAM_INDEX


LINKABLE_CHART_DUTY_CLASSIFICATIONS = frozenset(
    {
        CLASS_REGULAR_EXAM_INDEX,
    }
)


OFFICIAL_CHART_DUTY_CLASSIFICATIONS = frozenset(
    {
        CLASS_REGULAR_EXAM_INDEX,
        CLASS_STANDBY_DUTY,
        CLASS_RHS_DUTY,
        CLASS_SUPPORTING_REQUIREMENT,
    }
)


def is_official_chart_duty_classification(classification: str) -> bool:
    return classification in OFFICIAL_CHART_DUTY_CLASSIFICATIONS


def is_linkable_chart_duty_classification(classification: str) -> bool:
    """Classifications that may link to a detailed schedule ExamDuty row."""
    return classification in LINKABLE_CHART_DUTY_CLASSIFICATIONS


def counts_toward_chart_duty_count(normalized: str, classification: str) -> bool:
    """Whether a chart cell token counts toward the official No of duties column."""
    if not normalized:
        return False
    if normalized == CHART_DUTY_COUNT_MARKER_EXAM:
        return True
    if normalized == CHART_DUTY_COUNT_MARKER_STD:
        return True
    if _FESC_CODE.match(normalized):
        return True
    return is_official_chart_duty_classification(classification)


def chart_duty_count_token_from_raw(raw: str) -> str | None:
    """Return normalized countable token from raw cell text, or None."""
    normalized = normalize_duty_code(raw)
    if not normalized:
        return None
    classification = classify_duty_code(raw)
    if counts_toward_chart_duty_count(normalized, classification):
        return normalized
    return None


def _iter_cells(cells):
    if hasattr(cells, "all"):
        return cells.all()
    return cells


def chart_duty_count_codes_from_cells(cells) -> list[str]:
    """Duty tokens that count toward the chart No of duties column (not linkable-only)."""
    codes: list[str] = []
    for cell in _iter_cells(cells):
        raw = getattr(cell, "duty_code_raw", "") or ""
        token = chart_duty_count_token_from_raw(raw)
        if token:
            codes.append(token)
    return codes


def official_chart_duty_codes_from_cells(cells) -> list[str]:
    """M/E/C/S/R/SRD/RC style codes shown on chart surfaces (excludes EXAM/FESC slot markers)."""
    codes: list[str] = []
    for cell in _iter_cells(cells):
        raw = getattr(cell, "duty_code_raw", "") or ""
        normalized = normalize_duty_code(raw)
        classification = classify_duty_code(raw)
        if normalized and is_official_chart_duty_classification(classification):
            codes.append(normalized)
    return codes


def legacy_chart_duty_count_before_calibration(cells) -> list[str]:
    """Pre-INVIG-1T chart duty count (official codes only, no EXAM/FESC/STD/Re-typo recovery)."""
    return official_chart_duty_codes_from_cells(cells)
