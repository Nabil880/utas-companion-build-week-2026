"""Branch normalization and committee lookup helpers (BS-1)."""

from __future__ import annotations

from apps.accounts.models import Committee
from apps.accounts.staff_org import resolve_unit_for_org_chart
from apps.accounts.utas_branches import branch_from_config_value
from apps.final_year_projects.org import units_equivalent


def normalize_branch_value(raw) -> str:
    """
    Return a canonical UtasBranch string when recognized; otherwise stripped input or "".

    - Whitespace is stripped.
    - Recognized values use ``branch_from_config_value`` (case-insensitive UtasBranch match).
    - Unrecognized non-blank values are returned stripped unchanged.
    - Blank/None returns "".
    """
    if raw is None:
        return ""
    s = str(raw).strip()
    if not s:
        return ""
    canonical = branch_from_config_value(s)
    if canonical:
        return canonical
    return s


def branches_equivalent(a, b) -> bool:
    """
    Compare two branch strings case-insensitively after normalization.

    Blank equals blank only. Non-blank values match when normalized casefold values are equal.
    """
    left = normalize_branch_value(a)
    right = normalize_branch_value(b)
    if not left and not right:
        return True
    if not left or not right:
        return False
    return left.casefold() == right.casefold()


def resolve_unit_committee(
    committee_name: str,
    *,
    unit: str,
    branch: str,
    scope_level: str = "UNIT",
    department: str = "",
) -> Committee | None:
    """
    Find an active unit-scoped committee by name, branch (case-insensitive), and unit equivalence.

    Uses ``units_equivalent`` for unit matching (same helper family as committee seed/reuse).
    """
    name = (committee_name or "").strip()
    if not name:
        return None
    qs = Committee.objects.filter(
        name__iexact=name,
        scope_level=scope_level,
        active=True,
    )
    if scope_level == "UNIT":
        qs = qs.filter(department="")
    elif scope_level == "DEPARTMENT":
        qs = qs.filter(unit="")
    if (department or "").strip():
        qs = qs.filter(department=department)
    branch = (branch or "").strip()
    if branch:
        qs = qs.filter(branch__iexact=branch)
    else:
        qs = qs.filter(branch="")

    target_unit = resolve_unit_for_org_chart(unit or "")
    for committee in qs.order_by("id"):
        if units_equivalent(
            resolve_unit_for_org_chart(committee.unit or ""),
            target_unit,
        ):
            return committee
    return None
