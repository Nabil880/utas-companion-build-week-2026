"""Staff-profile reconciliation for committee seed data (CR-1A/CR-1C dry-run)."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field

from apps.accounts.committee_definitions import definition_lookup_by_name
from apps.accounts.committee_seed.metadata import (
    CATEGORY_COORDINATOR,
    CATEGORY_DEPARTMENT_COMMITTEE,
    CATEGORY_LAB_INCHARGE,
    CATEGORY_UNIT_COMMITTEE,
    enrich_assignment_row,
)
from apps.accounts.models import Committee, CommitteeDefinition, StaffProfile
from apps.accounts.staff_org import SPECIALIZATIONS_BY_UNIT, resolve_unit_for_org_chart
from apps.accounts.utas_branches import branch_from_config_value
from apps.final_year_projects.org import units_equivalent

TITLE_PREFIXES = {
    "dr",
    "mr",
    "ms",
    "mrs",
    "prof",
    "eng",
}

STATUS_PRIORITY = {
    "MATCHED": 0,
    "MISSING_PROFILE": 1,
    "NO_LINKED_USER": 2,
    "SCOPE_MISMATCH": 3,
    "AMBIGUOUS": 4,
    "PLACEHOLDER": 5,
}


@dataclass
class ReconciliationRow:
    source_name: str
    assignment_label: str
    definition_key: str = ""
    email: str = ""
    status: str = ""
    reason: str = ""
    profile_id: int | None = None
    profile_name: str = ""
    profile_branch: str = ""
    profile_unit: str = ""
    source_designation: str = ""
    source_role: str = ""
    category: str = ""
    include_in_unit_membership_seed: bool = False
    ejada_relevant: bool = False
    source_cell: str = ""


@dataclass
class UniquePersonRow:
    source_name: str
    normalized_name: str
    email: str = ""
    assignment_count: int = 0
    unit_ready_assignment_count: int = 0
    status: str = ""
    reason: str = ""
    profile_id: int | None = None
    profile_name: str = ""
    categories: list[str] = field(default_factory=list)
    assignments: list[str] = field(default_factory=list)


@dataclass
class ReconciliationSummary:
    total_assignment_rows: int = 0
    total_unique_people: int = 0
    unique_people_unit_ready: int = 0
    unique_people_department_excluded: int = 0
    unique_people_coordinator_lab_excluded: int = 0
    matched_unique_profiles: int = 0
    missing_unique_profiles: int = 0
    ambiguous_unique_people: int = 0
    scope_mismatch_unique_people: int = 0
    no_linked_user_unique_people: int = 0


@dataclass
class ReconciliationReport:
    scope: dict
    summary: ReconciliationSummary = field(default_factory=ReconciliationSummary)
    matched_assignments: list[ReconciliationRow] = field(default_factory=list)
    missing_profile_assignments: list[ReconciliationRow] = field(default_factory=list)
    ambiguous_assignments: list[ReconciliationRow] = field(default_factory=list)
    scope_mismatch_assignments: list[ReconciliationRow] = field(default_factory=list)
    no_linked_user_assignments: list[ReconciliationRow] = field(default_factory=list)
    excluded_department_level: list[ReconciliationRow] = field(default_factory=list)
    excluded_non_committee_optional: list[ReconciliationRow] = field(default_factory=list)
    matched_unique_people: list[UniquePersonRow] = field(default_factory=list)
    missing_profile_unique_people: list[UniquePersonRow] = field(default_factory=list)
    ambiguous_unique_people: list[UniquePersonRow] = field(default_factory=list)
    scope_mismatch_unique_people: list[UniquePersonRow] = field(default_factory=list)
    no_linked_user_unique_people: list[UniquePersonRow] = field(default_factory=list)
    mapping_matches: list[dict] = field(default_factory=list)
    mapping_duplicates: list[dict] = field(default_factory=list)
    mapping_unlinked: list[dict] = field(default_factory=list)

    @property
    def matched(self) -> list[ReconciliationRow]:
        return self.matched_assignments

    @property
    def missing_profile(self) -> list[ReconciliationRow]:
        return self.missing_profile_assignments

    @property
    def ambiguous(self) -> list[ReconciliationRow]:
        return self.ambiguous_assignments

    @property
    def scope_mismatch(self) -> list[ReconciliationRow]:
        return self.scope_mismatch_assignments

    @property
    def no_linked_user(self) -> list[ReconciliationRow]:
        return self.no_linked_user_assignments

    def counts(self) -> dict[str, int]:
        return {
            "MATCHED": len(self.matched_assignments),
            "MISSING_PROFILE": len(self.missing_profile_assignments),
            "AMBIGUOUS": len(self.ambiguous_assignments),
            "SCOPE_MISMATCH": len(self.scope_mismatch_assignments),
            "NO_LINKED_USER": len(self.no_linked_user_assignments),
        }


def normalize_person_name(name: str) -> str:
    text = unicodedata.normalize("NFKC", name or "")
    text = text.replace("�", " ")
    text = re.sub(r"[^\w\s.\-']", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip()
    parts = text.split()
    while parts and parts[0].lower().rstrip(".") in TITLE_PREFIXES:
        parts.pop(0)
    return " ".join(parts).casefold()


def unique_person_key(name: str, email: str = "") -> tuple[str, str]:
    return normalize_person_name(name), (email or "").strip().casefold()


def split_combined_holder_names(cell_text: str) -> list[str]:
    text = (cell_text or "").strip()
    if not text:
        return []
    if "+" not in text:
        return [text]
    return [part.strip() for part in re.split(r"\s*\+\s*", text) if part.strip()]


def is_group_placeholder(source_name: str) -> bool:
    return "all specialisation program coordinators" in (source_name or "").casefold()


def _canonical_branch(branch: str) -> str | None:
    return branch_from_config_value(branch)


def profile_unit_matches_scope(*, profile: StaffProfile, scope_unit: str) -> bool:
    profile_unit = resolve_unit_for_org_chart(profile.unit or "")
    target_unit = resolve_unit_for_org_chart(scope_unit or "")
    if units_equivalent(profile_unit, target_unit):
        return True
    specializations = SPECIALIZATIONS_BY_UNIT.get(target_unit, [])
    raw_unit = (profile.unit or "").strip()
    raw_spec = (profile.specialization or "").strip()
    if raw_unit in specializations or raw_spec in specializations:
        return True
    return False


def profile_branch_matches_scope(*, profile: StaffProfile, scope_branch: str) -> bool:
    profile_branch = _canonical_branch(profile.branch or "")
    target_branch = _canonical_branch(scope_branch or "")
    if not profile_branch or not target_branch:
        return False
    return profile_branch == target_branch


def _profiles_for_name(name: str, email: str = "") -> list[StaffProfile]:
    if email:
        by_email = list(
            StaffProfile.objects.filter(email__iexact=email.strip()).select_related("user")
        )
        if by_email:
            return by_email
        local = email.split("@", 1)[0].strip()
        if local:
            by_user = list(
                StaffProfile.objects.filter(user__username__iexact=local).select_related("user")
            )
            if by_user:
                return by_user

    target = normalize_person_name(name)
    if not target:
        return []
    matches = []
    for profile in StaffProfile.objects.select_related("user").all():
        if normalize_person_name(profile.name) == target:
            matches.append(profile)
    return matches


def _classify_profile(*, profile: StaffProfile, scope: dict) -> str:
    if not profile_branch_matches_scope(profile=profile, scope_branch=scope["branch"]):
        return "SCOPE_MISMATCH"
    if not profile_unit_matches_scope(profile=profile, scope_unit=scope["unit"]):
        return "SCOPE_MISMATCH"
    user = getattr(profile, "user", None)
    if not user or not user.is_active:
        return "NO_LINKED_USER"
    return "MATCHED"


def _resolve_assignment_status(
    *,
    source_name: str,
    email: str,
    scope: dict,
) -> tuple[str, str, int | None, str, str, str]:
    if is_group_placeholder(source_name):
        return (
            "PLACEHOLDER",
            "Group placeholder from official PDF; reconcile individual PCs separately.",
            None,
            "",
            "",
            "",
        )

    candidates = _profiles_for_name(source_name, email=email)
    if not candidates:
        return ("MISSING_PROFILE", "No StaffProfile match", None, "", "", "")
    if len(candidates) > 1:
        names = ", ".join(f"{p.pk}:{p.name}" for p in candidates)
        return ("AMBIGUOUS", f"Multiple profiles: {names}", None, "", "", "")

    profile = candidates[0]
    status = _classify_profile(profile=profile, scope=scope)
    reason = "" if status == "MATCHED" else "Branch or unit does not match seed scope"
    return (
        status,
        reason,
        profile.pk,
        profile.name,
        profile.branch,
        profile.unit,
    )


def _append_assignment_row(
    report: ReconciliationReport,
    *,
    source_name: str,
    assignment_label: str,
    definition_key: str,
    scope: dict,
    email: str = "",
    source_designation: str = "",
    source_role: str = "",
    category: str = CATEGORY_UNIT_COMMITTEE,
    include_in_unit_membership_seed: bool = True,
    ejada_relevant: bool = True,
    source_cell: str = "",
) -> None:
    if not (source_name or "").strip():
        return

    status, reason, profile_id, profile_name, profile_branch, profile_unit = _resolve_assignment_status(
        source_name=source_name,
        email=email,
        scope=scope,
    )
    row = ReconciliationRow(
        source_name=source_name,
        assignment_label=assignment_label,
        definition_key=definition_key,
        email=email,
        status=status,
        reason=reason,
        profile_id=profile_id,
        profile_name=profile_name,
        profile_branch=profile_branch,
        profile_unit=profile_unit,
        source_designation=source_designation,
        source_role=source_role,
        category=category,
        include_in_unit_membership_seed=include_in_unit_membership_seed,
        ejada_relevant=ejada_relevant,
        source_cell=source_cell,
    )

    if category == CATEGORY_DEPARTMENT_COMMITTEE:
        report.excluded_department_level.append(row)
        return
    if category in {CATEGORY_COORDINATOR, CATEGORY_LAB_INCHARGE}:
        report.excluded_non_committee_optional.append(row)
        return

    if status == "MATCHED":
        report.matched_assignments.append(row)
    elif status == "MISSING_PROFILE":
        report.missing_profile_assignments.append(row)
    elif status == "AMBIGUOUS":
        report.ambiguous_assignments.append(row)
    elif status == "SCOPE_MISMATCH":
        report.scope_mismatch_assignments.append(row)
    elif status == "NO_LINKED_USER":
        report.no_linked_user_assignments.append(row)
    elif status == "PLACEHOLDER":
        report.excluded_non_committee_optional.append(row)


def _definition_kind_map(seed_module) -> dict[str, str]:
    return {row["key"]: row["definition_kind"] for row in seed_module.DEFINITIONS}


def all_assignment_rows(report: ReconciliationReport) -> list[ReconciliationRow]:
    return _all_assignment_rows(report)


def _all_assignment_rows(report: ReconciliationReport) -> list[ReconciliationRow]:
    return (
        report.matched_assignments
        + report.missing_profile_assignments
        + report.ambiguous_assignments
        + report.scope_mismatch_assignments
        + report.no_linked_user_assignments
        + report.excluded_department_level
        + report.excluded_non_committee_optional
    )


def _worst_status(statuses) -> str:
    ordered = sorted(statuses, key=lambda item: STATUS_PRIORITY.get(item, 99))
    return ordered[0] if ordered else "MISSING_PROFILE"


def _aggregate_unique_people(report: ReconciliationReport) -> None:
    grouped: dict[tuple[str, str], list[ReconciliationRow]] = defaultdict(list)
    for row in _all_assignment_rows(report):
        if is_group_placeholder(row.source_name):
            continue
        grouped[unique_person_key(row.source_name, row.email)].append(row)

    summary = report.summary
    summary.total_unique_people = len(grouped)

    for (_normalized_name, email), rows in sorted(grouped.items(), key=lambda item: item[0][0]):
        display_name = rows[0].source_name
        categories = sorted({row.category for row in rows})
        unit_rows = [row for row in rows if row.include_in_unit_membership_seed]
        dept_only = bool(rows) and all(row.category == CATEGORY_DEPARTMENT_COMMITTEE for row in rows)
        coord_lab_only = bool(rows) and all(
            row.category in {CATEGORY_COORDINATOR, CATEGORY_LAB_INCHARGE} for row in rows
        )

        if unit_rows:
            summary.unique_people_unit_ready += 1
            status = _worst_status(row.status for row in unit_rows)
            reason = next((row.reason for row in unit_rows if row.reason), "")
            profile_id = next((row.profile_id for row in unit_rows if row.profile_id), None)
            profile_name = next((row.profile_name for row in unit_rows if row.profile_name), "")
        elif dept_only:
            summary.unique_people_department_excluded += 1
            status = rows[0].status
            reason = rows[0].reason
            profile_id = rows[0].profile_id
            profile_name = rows[0].profile_name
        elif coord_lab_only:
            summary.unique_people_coordinator_lab_excluded += 1
            status = rows[0].status
            reason = rows[0].reason
            profile_id = rows[0].profile_id
            profile_name = rows[0].profile_name
        else:
            status = _worst_status(row.status for row in rows)
            reason = next((row.reason for row in rows if row.reason), "")
            profile_id = next((row.profile_id for row in rows if row.profile_id), None)
            profile_name = next((row.profile_name for row in rows if row.profile_name), "")

        person = UniquePersonRow(
            source_name=display_name,
            normalized_name=_normalized_name,
            email=email,
            assignment_count=len(rows),
            unit_ready_assignment_count=len(unit_rows),
            status=status,
            reason=reason,
            profile_id=profile_id,
            profile_name=profile_name,
            categories=categories,
            assignments=sorted({f"{row.source_name} → {row.assignment_label}" for row in rows}),
        )

        if unit_rows:
            if status == "MATCHED":
                summary.matched_unique_profiles += 1
                report.matched_unique_people.append(person)
            elif status == "MISSING_PROFILE":
                summary.missing_unique_profiles += 1
                report.missing_profile_unique_people.append(person)
            elif status == "AMBIGUOUS":
                summary.ambiguous_unique_people += 1
                report.ambiguous_unique_people.append(person)
            elif status == "SCOPE_MISMATCH":
                summary.scope_mismatch_unique_people += 1
                report.scope_mismatch_unique_people.append(person)
            elif status == "NO_LINKED_USER":
                summary.no_linked_user_unique_people += 1
                report.no_linked_user_unique_people.append(person)


def build_reconciliation_report(seed_module) -> ReconciliationReport:
    scope = dict(seed_module.SCOPE)
    report = ReconciliationReport(scope=scope)
    definition_labels = {row["key"]: row["display_name"] for row in seed_module.DEFINITIONS}
    kinds = _definition_kind_map(seed_module)

    for block in seed_module.COMMITTEE_ASSIGNMENTS:
        label = definition_labels.get(block["definition_key"], block["definition_key"])
        block_kind = kinds.get(block["definition_key"], CommitteeDefinition.KIND_COMMITTEE)
        for member in block.get("members") or []:
            enriched = enrich_assignment_row(member, default_category=CATEGORY_UNIT_COMMITTEE)
            if block_kind == CommitteeDefinition.KIND_COORDINATOR:
                enriched["category"] = CATEGORY_COORDINATOR
                enriched["include_in_unit_membership_seed"] = False
                enriched["ejada_relevant"] = False
            _append_assignment_row(
                report,
                source_name=enriched["name"],
                assignment_label=label,
                definition_key=block["definition_key"],
                scope=scope,
                email=enriched.get("email") or "",
                source_designation=enriched.get("source_designation") or "",
                source_role=enriched.get("role") or "MEMBER",
                category=enriched["category"],
                include_in_unit_membership_seed=enriched["include_in_unit_membership_seed"],
                ejada_relevant=enriched["ejada_relevant"],
            )

    for holder in seed_module.COORDINATOR_HOLDERS:
        enriched = enrich_assignment_row(holder, default_category=CATEGORY_COORDINATOR)
        label = definition_labels.get(holder["definition_key"], holder["definition_key"])
        if holder.get("specialisation"):
            label = f"{label} ({holder['specialisation']})"
        _append_assignment_row(
            report,
            source_name=enriched["name"],
            assignment_label=label,
            definition_key=holder["definition_key"],
            scope=scope,
            email=enriched.get("email") or "",
            source_designation=enriched.get("source_designation") or "",
            source_role="COORDINATOR",
            category=CATEGORY_COORDINATOR,
            include_in_unit_membership_seed=False,
            ejada_relevant=False,
        )

    for lab in seed_module.LAB_INCHARGES:
        label = f"Lab In-Charge — {lab.get('lab_description', '')} ({lab.get('room', '')})"
        source_cell = lab.get("source_cell") or ""
        for holder_cell in lab.get("holders") or []:
            for holder_name in split_combined_holder_names(holder_cell):
                _append_assignment_row(
                    report,
                    source_name=holder_name,
                    assignment_label=label,
                    definition_key="LAB_INCHARGE",
                    scope=scope,
                    source_designation="Lab In-Charge",
                    source_role="LAB_INCHARGE",
                    category=CATEGORY_LAB_INCHARGE,
                    include_in_unit_membership_seed=False,
                    ejada_relevant=False,
                    source_cell=source_cell or holder_cell,
                )

    report.summary.total_assignment_rows = len(_all_assignment_rows(report))
    _aggregate_unique_people(report)
    _build_existing_committee_mapping(report, scope_branch=scope["branch"], scope_unit=scope["unit"])
    return report


def _scope_level_compatible(committee: Committee, definition: CommitteeDefinition) -> bool:
    return committee.scope_level == definition.default_scope_level


def _build_existing_committee_mapping(report: ReconciliationReport, *, scope_branch: str, scope_unit: str) -> None:
    seen_definition_ids: dict[int, list[int]] = {}
    for committee in Committee.objects.select_related("definition").order_by("id"):
        if committee.definition_id:
            seen_definition_ids.setdefault(committee.definition_id, []).append(committee.pk)
            continue
        definitions = definition_lookup_by_name(committee.name)
        compatible = [
            definition
            for definition in definitions
            if _scope_level_compatible(committee, definition)
        ]
        if len(compatible) == 1:
            report.mapping_matches.append(
                {
                    "committee_id": committee.pk,
                    "committee_name": committee.name,
                    "definition_key": compatible[0].key,
                    "scope_level": committee.scope_level,
                    "branch": committee.branch,
                    "unit": committee.unit,
                }
            )
            seen_definition_ids.setdefault(compatible[0].pk, []).append(committee.pk)
        elif len(compatible) > 1:
            report.mapping_duplicates.append(
                {
                    "committee_id": committee.pk,
                    "committee_name": committee.name,
                    "candidate_keys": [item.key for item in compatible],
                }
            )
        else:
            report.mapping_unlinked.append(
                {
                    "committee_id": committee.pk,
                    "committee_name": committee.name,
                    "scope_level": committee.scope_level,
                    "branch": committee.branch,
                    "unit": committee.unit,
                }
            )

    for definition_id, committee_ids in seen_definition_ids.items():
        if len(committee_ids) > 1:
            definition = CommitteeDefinition.objects.filter(pk=definition_id).first()
            report.mapping_duplicates.append(
                {
                    "committee_ids": committee_ids,
                    "definition_key": definition.key if definition else definition_id,
                    "reason": "Multiple runtime committees linked or matched to one definition",
                }
            )


def _format_assignment_row(row: ReconciliationRow) -> str:
    detail = f"- {row.source_name} → {row.assignment_label}"
    if row.source_designation:
        detail += f" [{row.source_designation}]"
    if row.source_cell and row.source_cell != row.source_name:
        detail += f" (cell: {row.source_cell})"
    if row.profile_id:
        detail += f" | profile #{row.profile_id} {row.profile_name}"
    if row.reason:
        detail += f" | {row.reason}"
    return detail


def _format_unique_person_row(row: UniquePersonRow) -> str:
    detail = f"- {row.source_name} ({row.assignment_count} assignment row(s)"
    if row.unit_ready_assignment_count:
        detail += f", {row.unit_ready_assignment_count} unit-ready"
    detail += ")"
    if row.profile_id:
        detail += f" | profile #{row.profile_id} {row.profile_name}"
    if row.reason:
        detail += f" | {row.reason}"
    return detail


def format_reconciliation_report(report: ReconciliationReport) -> str:
    summary = report.summary
    lines = [
        "Committee seed reconciliation (dry-run)",
        f"Scope: {report.scope.get('branch')} · {report.scope.get('unit')} · {report.scope.get('academic_period')}",
        "",
        "## SUMMARY",
        f"total source assignment rows={summary.total_assignment_rows}",
        f"total unique source people={summary.total_unique_people}",
        f"unique people included for unit membership readiness={summary.unique_people_unit_ready}",
        f"unique people excluded as department-level={summary.unique_people_department_excluded}",
        f"unique people excluded as coordinator/lab-only={summary.unique_people_coordinator_lab_excluded}",
        f"matched unique profiles={summary.matched_unique_profiles}",
        f"missing unique profiles={summary.missing_unique_profiles}",
        f"ambiguous unique people={summary.ambiguous_unique_people}",
        f"scope mismatch unique people={summary.scope_mismatch_unique_people}",
        f"no-linked-user unique people={summary.no_linked_user_unique_people}",
        "",
        "Assignment-row counts: "
        + ", ".join(f"{key}={value}" for key, value in report.counts().items()),
        "",
    ]

    sections: list[tuple[str, list, bool]] = [
        ("MATCHED_ASSIGNMENTS", report.matched_assignments, False),
        ("MATCHED_UNIQUE_PEOPLE", report.matched_unique_people, True),
        ("MISSING_PROFILE_ASSIGNMENTS", report.missing_profile_assignments, False),
        ("MISSING_PROFILE_UNIQUE_PEOPLE", report.missing_profile_unique_people, True),
        ("EXCLUDED_DEPARTMENT_LEVEL", report.excluded_department_level, False),
        ("EXCLUDED_NON_COMMITTEE_OPTIONAL", report.excluded_non_committee_optional, False),
        ("AMBIGUOUS", report.ambiguous_assignments, False),
        ("SCOPE_MISMATCH", report.scope_mismatch_assignments, False),
        ("NO_LINKED_USER", report.no_linked_user_assignments, False),
    ]
    for title, rows, is_unique in sections:
        lines.append(f"## {title} ({len(rows)})")
        if not rows:
            lines.append("(none)")
        elif is_unique:
            for row in rows:
                lines.append(_format_unique_person_row(row))
        else:
            for row in rows:
                lines.append(_format_assignment_row(row))
        lines.append("")

    lines.append(f"## EXISTING_COMMITTEE_MAPPING_MATCH ({len(report.mapping_matches)})")
    for item in report.mapping_matches:
        lines.append(
            f"- committee #{item['committee_id']} {item['committee_name']} → {item['definition_key']}"
        )
    if not report.mapping_matches:
        lines.append("(none)")
    lines.append("")

    lines.append(f"## EXISTING_COMMITTEE_MAPPING_DUPLICATE ({len(report.mapping_duplicates)})")
    for item in report.mapping_duplicates:
        lines.append(f"- {item}")
    if not report.mapping_duplicates:
        lines.append("(none)")
    lines.append("")

    lines.append(f"## EXISTING_COMMITTEE_UNLINKED ({len(report.mapping_unlinked)})")
    for item in report.mapping_unlinked:
        lines.append(
            f"- committee #{item['committee_id']} {item['committee_name']} ({item['scope_level']})"
        )
    if not report.mapping_unlinked:
        lines.append("(none)")

    return "\n".join(lines)
