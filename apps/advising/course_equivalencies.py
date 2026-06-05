"""
Registrar-approved legacy transcript codes mapped to current curriculum plan catalog codes.

Used only for advising identity matching (projection, prerequisites, completion). Transcript rows
are never rewritten — mapping applies when comparing to plan rows and policy checks.
"""

from __future__ import annotations

from typing import Iterable

# Normalized legacy code -> current plan code (explicit; no title-based inference).
LEGACY_TO_CURRENT_PLAN_CODE: dict[str, str] = {
    "ENTW1100": "UNEN1102",
    "CECE1100": "EGGR1100",
    "PHYS1100": "PHYS1110",
    "CHEM1100": "CHEM1120",
    "EECP1290": "EGCP1130",
    "EEPW1240": "EGEW1210",
    "MATH1200": "MATH1202",
    "PHYS1211": "PHYS1220",
    "ENTW1200": "UNEN1203",
    "EERE2201": "EGRE1230",
    "BAMG2111": "UNEP2109",
}

# Optional notes for diagnostics (legacy title / current plan label).
LEGACY_EQUIVALENCY_NOTES: dict[str, str] = {
    "ENTW1100": "Legacy: Technical Writing I → Current plan: ENGLISH FOR ACADEMIC PURPOSES (UNEN1102)",
    "CECE1100": "Legacy: Engineering Graphics → Current plan: ENGINEERING GRAPHICS (EGGR1100)",
    "PHYS1100": "Legacy: Physics 1 (Engineering) → Current plan: ENGINEERING PHYSICS I (PHYS1110)",
    "CHEM1100": "Legacy: Fundamentals Of Chemistry (Engineering) → Current plan: CHEMISTRY FOR ENGINEERING (CHEM1120)",
    "EECP1290": "Legacy: Computer Programming For Engineering → Current plan: COMPUTER PROGRAMMING FOR ENGINEERING (EGCP1130)",
    "EEPW1240": "Legacy: Engineering Workshop → Current plan: ENGINEERING WORKSHOP (EGEW1210)",
    "MATH1200": "Legacy: Calculus I → Current plan: CALCULUS 1 (MATH1202)",
    "PHYS1211": "Legacy: Physics 2 (Engineering) → Current plan: ENGINEERING PHYSICS II (PHYS1220)",
    "ENTW1200": "Legacy: Technical Writing I I → Current plan: TECHNICAL WRITING (UNEN1203)",
    "EERE2201": "Legacy: Introduction To Renewable Energy → Current plan: INTRODUCTION TO RENEWABLE ENERGY (EGRE1230)",
    "BAMG2111": "Legacy: Entrepreneurship → Current plan: Entrepreneurship / ENTREPRENEURSHIP (UNEP2109)",
}

# Known legacy codes with no approved current equivalent in the active DFY plan — report only, do not guess.
UNMAPPED_LEGACY_WATCHLIST: frozenset[str] = frozenset({"ITAD1100"})


def _strip_norm(code: str) -> str:
    return (code or "").strip().upper().replace(" ", "")


def canonicalize_advising_course_code(code: str) -> str:
    """
    Advising identity for matching against CurriculumPlanCourse / prerequisites:

    1) projection aliases (e.g. workbook typos) via canonical_projection_course_code
    2) explicit legacy → current plan mapping
    """
    from apps.advising.projection_engine import canonical_projection_course_code

    base = canonical_projection_course_code(code or "")
    if not base:
        return ""
    return LEGACY_TO_CURRENT_PLAN_CODE.get(base, base)


def equivalent_current_plan_code(code: str) -> str:
    """Same output as canonicalize_advising_course_code (legacy name kept for clarity)."""
    return canonicalize_advising_course_code(code)


def is_legacy_equivalent_code(code: str) -> bool:
    """True if this normalized code is an explicit legacy key in the approved map."""
    return _strip_norm(code) in LEGACY_TO_CURRENT_PLAN_CODE


def course_equivalency_note(code: str) -> str:
    """Human-readable note for a legacy code, or empty string if none."""
    return LEGACY_EQUIVALENCY_NOTES.get(_strip_norm(code), "")


def is_unmapped_watchlist_legacy(code: str) -> bool:
    """Known legacy code with no approved mapping — diagnostics only."""
    return _strip_norm(code) in UNMAPPED_LEGACY_WATCHLIST


def frozenset_advising_identity_codes(course_codes: Iterable[str]) -> frozenset[str]:
    """
    Registration/timetable codes: strip practical suffix, then canonical advising identity
    (alias + legacy equivalency).
    """
    from apps.advising.timetable_import import _valid_utas_student_id, canonical_registration_course_code

    out: set[str] = set()
    for c in course_codes:
        raw = (c or "").strip()
        if not raw:
            continue
        base = canonical_registration_course_code(raw)
        if not base or _valid_utas_student_id(base):
            continue
        cid = canonicalize_advising_course_code(base)
        if cid:
            out.add(cid)
    return frozenset(out)


def legacy_mapping_pairs_for_display() -> list[tuple[str, str]]:
    """Sorted (legacy, current) pairs for logging/preflight."""
    return sorted(LEGACY_TO_CURRENT_PLAN_CODE.items(), key=lambda x: x[0])
