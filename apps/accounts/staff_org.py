"""
Canonical department → unit → specialization hierarchy for StaffProfile (Django admin).

Specializations are defined only for Engineering & Technology units; more can be added later.
"""

from __future__ import annotations

from typing import Any

# Display order matches stakeholder list.
DEPARTMENTS: list[str] = [
    "Applied Sciences",
    "Economics and Business Administration",
    "Engineering & Technology",
    "Fashion Design",
    "Computing and Information Science",
    "Photography",
    "Pharmacy",
    "Preparatory Studies Centre",
]

DEPARTMENT_CHOICES: list[tuple[str, str]] = [(d, d) for d in DEPARTMENTS]

UNITS_BY_DEPARTMENT: dict[str, list[str]] = {
    "Applied Sciences": [
        "Applied Biology",
        "Applied Chemistry",
        "Environmental Sciences",
    ],
    "Economics and Business Administration": [
        "Human Resource Management",
        "Marketing",
        "Accounting",
    ],
    "Engineering & Technology": [
        "Civil & Architectural Engineering",
        "Electrical, Electronics & Computer Engineering",
        "Mathematics",
        "Mechanical & Chemical Engineering",
    ],
    "Fashion Design": ["Fashion Design"],
    "Computing and Information Science": [
        "Informatics",
        "Software Engineering and Data Technologies",
        "Cyber Security and Networks",
    ],
    "Pharmacy": ["Pharmacy"],
    "Photography": ["Photography"],
    "Preparatory Studies Centre": ["Preparatory Studies Centre"],
}

# Specializations keyed by unit. Empty list = unit has no specialization (e.g. shared teaching).
SPECIALIZATIONS_BY_UNIT: dict[str, list[str]] = {
    "Electrical, Electronics & Computer Engineering": [
        "Computer Engineering",
        "Electronics and Communication Engineering",
        "Electrical Engineering",
    ],
    "Civil & Architectural Engineering": [
        "Civil Engineering",
        "Quantity Surveying and Cost Engineering",
        "Architectural Engineering",
    ],
    "Mechanical & Chemical Engineering": [
        "Mechanical Engineering",
        "Oil and Gas Engineering",
        "Chemical Engineering",
        "HVACR Engineering",
        "Logistics Engineering and Transportation Management",
    ],
    "Mathematics": [],
}


def units_for_department(department: str | None) -> list[str]:
    if not department:
        return []
    return list(UNITS_BY_DEPARTMENT.get(department.strip(), []))


def specializations_for_unit(unit: str | None) -> list[str] | None:
    """
    Returns list of allowed specializations for this unit, or None if there is no
    fixed list yet (any value allowed — UI shows specialization as blank-only dropdown).
    An empty list means the unit explicitly has no specialization (only blank).
    """
    if not unit:
        return None
    u = unit.strip()
    if u not in SPECIALIZATIONS_BY_UNIT:
        return None
    return list(SPECIALIZATIONS_BY_UNIT[u])


def staff_org_json_payload() -> dict[str, Any]:
    """Serialized for admin JS (cascading dropdowns)."""
    return {
        "unitsByDept": UNITS_BY_DEPARTMENT,
        "specsByUnit": SPECIALIZATIONS_BY_UNIT,
    }


# --- Data migration: legacy unit / department strings → canonical ---
CANONICAL_ENGINEERING_DEPT = "Engineering & Technology"

DEPARTMENT_ALIASES: dict[str, str] = {
    "Department of Engineering & Technology": CANONICAL_ENGINEERING_DEPT,
    "Engineering & Technology": CANONICAL_ENGINEERING_DEPT,
}

UNIT_ALIASES: dict[str, str] = {
    "Mechanical & Industrial Engineering": "Mechanical & Chemical Engineering",
    "Electrical & Electronics Engineering": "Electrical, Electronics & Computer Engineering",
    "Mechanical": "Mechanical & Chemical Engineering",
}

# Short codes (catalog / legacy tests) → canonical unit name for specialization lookup.
UNIT_CODES_FOR_SPECIALIZATION_LOOKUP: dict[str, str] = {
    "EECE": "Electrical, Electronics & Computer Engineering",
    "CAE": "Civil & Architectural Engineering",
    "MCE": "Mechanical & Chemical Engineering",
}


def resolve_unit_for_org_chart(unit: str | None) -> str:
    """Map legacy abbreviations to the unit keys used in SPECIALIZATIONS_BY_UNIT."""
    if not unit:
        return ""
    u = unit.strip()
    return UNIT_CODES_FOR_SPECIALIZATION_LOOKUP.get(u, u)


def specialization_dropdown_choices_for_unit(unit: str | None) -> list[tuple[str, str]]:
    """
    (value, label) pairs for curriculum / advising UI scoped to a staff unit.
    Empty if the unit has no program specializations (unknown unit, or e.g. Mathematics).
    """
    u = resolve_unit_for_org_chart(unit)
    specs = SPECIALIZATIONS_BY_UNIT.get(u)
    if not specs:
        return []
    return [(s, s) for s in specs]
