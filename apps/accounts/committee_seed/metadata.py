"""Shared category/metadata helpers for committee seed rows (CR-1C)."""

from __future__ import annotations

CATEGORY_UNIT_COMMITTEE = "UNIT_COMMITTEE"
CATEGORY_DEPARTMENT_COMMITTEE = "DEPARTMENT_COMMITTEE"
CATEGORY_COORDINATOR = "COORDINATOR"
CATEGORY_LAB_INCHARGE = "LAB_INCHARGE"


def is_department_designation(designation: str) -> bool:
    text = (designation or "").strip()
    if not text:
        return False
    lower = text.casefold()
    return lower.startswith(("dept ", "dept.", "departmental"))


def infer_committee_member_metadata(*, designation: str = "", role: str = "MEMBER") -> dict:
    source_designation = (designation or "").strip()
    if is_department_designation(source_designation):
        category = CATEGORY_DEPARTMENT_COMMITTEE
        include = False
        ejada = False
    else:
        category = CATEGORY_UNIT_COMMITTEE
        include = True
        ejada = True
    return {
        "source_designation": source_designation,
        "category": category,
        "include_in_unit_membership_seed": include,
        "ejada_relevant": ejada,
        "role": role,
    }


def committee_member(name: str, role: str = "MEMBER", designation: str = "", email: str = "") -> dict:
    meta = infer_committee_member_metadata(designation=designation, role=role)
    row = {
        "name": name,
        "email": email,
        **meta,
    }
    if meta["source_designation"]:
        row["designation"] = meta["source_designation"]
    return row


def coordinator_holder(
    *,
    definition_key: str,
    name: str,
    designation: str = "",
    email: str = "",
    specialisation: str = "",
    note: str = "",
) -> dict:
    row = {
        "definition_key": definition_key,
        "name": name,
        "source_designation": (designation or "").strip(),
        "category": CATEGORY_COORDINATOR,
        "include_in_unit_membership_seed": False,
        "ejada_relevant": False,
        "email": email,
    }
    if designation:
        row["designation"] = designation
    if specialisation:
        row["specialisation"] = specialisation
    if note:
        row["note"] = note
    return row


def lab_holder_entry(
    *,
    lab_description: str,
    room: str,
    holders: list[str],
    source_cell: str = "",
) -> dict:
    return {
        "lab_description": lab_description,
        "room": room,
        "holders": list(holders),
        "source_cell": source_cell or "",
        "category": CATEGORY_LAB_INCHARGE,
        "include_in_unit_membership_seed": False,
        "ejada_relevant": False,
    }


def enrich_assignment_row(row: dict, *, default_category: str) -> dict:
    """Ensure legacy seed dicts have CR-1C metadata fields."""
    enriched = dict(row)
    designation = enriched.get("source_designation") or enriched.get("designation") or ""
    enriched["source_designation"] = (designation or "").strip()
    if "category" not in enriched:
        if default_category == CATEGORY_UNIT_COMMITTEE and is_department_designation(enriched["source_designation"]):
            enriched["category"] = CATEGORY_DEPARTMENT_COMMITTEE
            enriched["include_in_unit_membership_seed"] = False
            enriched["ejada_relevant"] = False
        else:
            enriched["category"] = default_category
            if default_category == CATEGORY_UNIT_COMMITTEE:
                enriched["include_in_unit_membership_seed"] = True
                enriched["ejada_relevant"] = True
            else:
                enriched["include_in_unit_membership_seed"] = False
                enriched["ejada_relevant"] = False
    return enriched
