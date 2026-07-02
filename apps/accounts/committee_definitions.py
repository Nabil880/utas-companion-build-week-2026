"""Seed and lookup helpers for canonical committee definitions (CR-1A+)."""

from __future__ import annotations

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import Committee, CommitteeDefinition
from apps.accounts.staff_org import resolve_unit_for_org_chart
from apps.final_year_projects.org import units_equivalent


def seed_definitions_from_module(seed_module) -> dict[str, int]:
    created = 0
    updated = 0
    for row in seed_module.DEFINITIONS:
        defaults = {
            "display_name": row["display_name"],
            "definition_kind": row["definition_kind"],
            "default_scope_level": row.get("default_scope_level", "UNIT"),
            "aliases": list(row.get("aliases") or []),
            "active": row.get("active", True),
            "sort_order": row.get("sort_order", 0),
            "description": row.get("description") or "",
        }
        _obj, was_created = CommitteeDefinition.objects.update_or_create(
            key=row["key"],
            defaults=defaults,
        )
        if was_created:
            created += 1
        else:
            updated += 1
    return {"created": created, "updated": updated}


def scope_allows_definition_link(*, committee: Committee, definition: CommitteeDefinition) -> bool:
    """Return True when a committee may safely receive this definition FK without renaming."""
    if committee.scope_level == definition.default_scope_level:
        return True
    if committee.scope_level == "COLLEGE":
        return False
    if committee.scope_level == "BRANCH" and definition.default_scope_level != "BRANCH":
        return False
    if committee.scope_level == "DEPARTMENT" and definition.default_scope_level == "UNIT":
        return True
    return False


def definition_lookup_by_name(name: str) -> list[CommitteeDefinition]:
    normalized = (name or "").strip().casefold()
    if not normalized:
        return []
    matches: list[CommitteeDefinition] = []
    for definition in CommitteeDefinition.objects.filter(active=True):
        candidates = [definition.display_name, *definition.aliases]
        if any((item or "").strip().casefold() == normalized for item in candidates):
            matches.append(definition)
    return matches


def definitions_for_manager_scope(scope: dict | None) -> list[CommitteeDefinition]:
    qs = CommitteeDefinition.objects.filter(active=True).order_by("sort_order", "display_name", "key")
    if not scope or scope.get("mode") == "ALL":
        return list(qs)
    if scope.get("mode") == "UNIT":
        return list(
            qs.filter(default_scope_level="UNIT").exclude(
                definition_kind=CommitteeDefinition.KIND_LAB_INCHARGE
            )
        )
    if scope.get("mode") == "DEPARTMENT":
        return list(qs.filter(definition_kind=CommitteeDefinition.KIND_COMMITTEE))
    return list(qs)


def _branch_matches(left: str, right: str) -> bool:
    return branches_equivalent(left, right)


def _unit_matches(left: str, right: str) -> bool:
    return units_equivalent(
        resolve_unit_for_org_chart(left or ""),
        resolve_unit_for_org_chart(right or ""),
    )


def find_reusable_committee_for_definition(
    *,
    definition: CommitteeDefinition,
    scope_level: str,
    branch: str,
    unit: str,
    department: str,
) -> Committee | None:
    branch = normalize_branch_value(branch)
    unit = (unit or "").strip()
    department = (department or "").strip()

    linked = Committee.objects.filter(
        definition=definition,
        scope_level=scope_level,
        unit=unit,
        department=department,
        active=True,
    )
    if branch:
        linked = linked.filter(branch__iexact=branch)
    else:
        linked = linked.filter(branch="")
    linked = linked.order_by("id").first()
    if linked:
        return linked

    legacy_qs = Committee.objects.filter(
        definition__isnull=True,
        scope_level=scope_level,
        active=True,
    )
    if scope_level == "UNIT":
        legacy_qs = legacy_qs.filter(department="")
    elif scope_level == "DEPARTMENT":
        legacy_qs = legacy_qs.filter(unit="")
    elif scope_level == "COLLEGE":
        legacy_qs = legacy_qs.filter(unit="")
    elif scope_level == "BRANCH":
        legacy_qs = legacy_qs.filter(unit="", department="")

    for committee in legacy_qs.order_by("id"):
        if not _branch_matches(committee.branch, branch):
            continue
        if scope_level == "UNIT" and not _unit_matches(committee.unit, unit):
            continue
        if scope_level == "DEPARTMENT" and (committee.department or "") != (department or ""):
            continue
        if scope_level == "COLLEGE" and (committee.department or "") != (department or ""):
            continue
        matches = definition_lookup_by_name(committee.name)
        if definition in matches and scope_allows_definition_link(
            committee=committee, definition=definition
        ):
            return committee
    return None


def create_or_reuse_committee_from_definition(
    *,
    definition: CommitteeDefinition,
    scope_level: str,
    branch: str,
    unit: str,
    department: str,
    created_by,
) -> tuple[Committee, bool, bool]:
    """
    Return (committee, created, linked_legacy).
    Reuses an existing row when definition+scope or a safe legacy alias match exists.
    """
    existing = find_reusable_committee_for_definition(
        definition=definition,
        scope_level=scope_level,
        branch=branch,
        unit=unit,
        department=department,
    )
    if existing:
        linked_legacy = False
        if not existing.definition_id:
            existing.definition = definition
            existing.save(update_fields=["definition", "updated_at"])
            linked_legacy = True
        return existing, False, linked_legacy

    committee = Committee.objects.create(
        name=definition.display_name,
        definition=definition,
        scope_level=scope_level,
        branch=normalize_branch_value(branch),
        unit=unit,
        department=department,
        active=True,
        created_by=created_by,
    )
    return committee, True, False
