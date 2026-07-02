"""Export missing StaffProfile intake CSV for committee seed reconciliation (CR-1D)."""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from apps.accounts.committee_reconciliation import (
    ReconciliationReport,
    all_assignment_rows,
    build_reconciliation_report,
    is_group_placeholder,
    unique_person_key,
)
from apps.accounts.committee_seed.metadata import (
    CATEGORY_COORDINATOR,
    CATEGORY_DEPARTMENT_COMMITTEE,
    CATEGORY_LAB_INCHARGE,
)

CSV_COLUMNS = [
    "source_name",
    "normalized_name",
    "source_assignments",
    "source_committees",
    "source_roles",
    "suggested_branch",
    "suggested_unit",
    "suggested_department",
    "email",
    "designation",
    "office",
    "employee_id",
    "notes",
]

DEFAULT_EXPORT_FILENAME = "committee_missing_profiles_eece_muscat_s2_2526.csv"


@dataclass
class MissingProfileExportResult:
    rows: list[dict[str, str]]
    exported_count: int
    excluded_department_level_count: int
    excluded_coordinator_lab_count: int
    output_path: str


def default_export_path(filename: str = DEFAULT_EXPORT_FILENAME) -> Path:
    return Path(settings.BASE_DIR) / "tmp" / filename


def _group_rows_by_person(report: ReconciliationReport) -> dict[tuple[str, str], list]:
    grouped: dict[tuple[str, str], list] = defaultdict(list)
    for row in all_assignment_rows(report):
        if is_group_placeholder(row.source_name):
            continue
        grouped[unique_person_key(row.source_name, row.email)].append(row)
    return grouped


def _role_label(row) -> str:
    if row.source_role:
        return row.source_role
    if row.source_designation:
        return row.source_designation
    return ""


def _rows_for_export_context(
    rows: list,
    *,
    include_coordinators: bool,
    include_lab_incharges: bool,
) -> list:
    selected = []
    for row in rows:
        if row.category == CATEGORY_DEPARTMENT_COMMITTEE:
            continue
        if row.include_in_unit_membership_seed:
            selected.append(row)
            continue
        if row.category == CATEGORY_COORDINATOR and include_coordinators:
            selected.append(row)
        elif row.category == CATEGORY_LAB_INCHARGE and include_lab_incharges:
            selected.append(row)
    return selected


def _person_is_export_candidate(
    rows: list,
    *,
    include_coordinators: bool,
    include_lab_incharges: bool,
) -> bool:
    if any(row.category == CATEGORY_DEPARTMENT_COMMITTEE for row in rows):
        export_rows = [row for row in rows if row.category != CATEGORY_DEPARTMENT_COMMITTEE]
    else:
        export_rows = list(rows)

    if not export_rows:
        return False
    if not all(row.status == "MISSING_PROFILE" for row in export_rows):
        return False

    unit_rows = [row for row in export_rows if row.include_in_unit_membership_seed]
    if unit_rows:
        return True

    optional_rows = [row for row in export_rows if not row.include_in_unit_membership_seed]
    if not optional_rows:
        return False
    cats = {row.category for row in optional_rows}
    if cats <= {CATEGORY_COORDINATOR} and include_coordinators:
        return True
    if cats <= {CATEGORY_LAB_INCHARGE} and include_lab_incharges:
        return True
    if cats <= {CATEGORY_COORDINATOR, CATEGORY_LAB_INCHARGE}:
        if CATEGORY_COORDINATOR in cats and not include_coordinators:
            return False
        if CATEGORY_LAB_INCHARGE in cats and not include_lab_incharges:
            return False
        return include_coordinators or include_lab_incharges
    return False


def build_missing_profile_export_rows(
    report: ReconciliationReport,
    *,
    include_coordinators: bool = False,
    include_lab_incharges: bool = False,
) -> list[dict[str, str]]:
    grouped = _group_rows_by_person(report)
    scope = report.scope
    export_rows: list[dict[str, str]] = []

    for (_normalized_name, _email), person_rows in sorted(grouped.items(), key=lambda item: item[0][0]):
        if not _person_is_export_candidate(
            person_rows,
            include_coordinators=include_coordinators,
            include_lab_incharges=include_lab_incharges,
        ):
            continue

        context_rows = _rows_for_export_context(
            person_rows,
            include_coordinators=include_coordinators,
            include_lab_incharges=include_lab_incharges,
        )
        if not context_rows:
            continue

        source_name = person_rows[0].source_name
        assignments = sorted(
            {
                f"{row.source_name} → {row.assignment_label}"
                + (f" [{row.source_designation}]" if row.source_designation else "")
                for row in context_rows
            }
        )
        committees = sorted({row.assignment_label for row in context_rows})
        roles = sorted({label for row in context_rows if (label := _role_label(row))})

        export_rows.append(
            {
                "source_name": source_name,
                "normalized_name": _normalized_name,
                "source_assignments": "; ".join(assignments),
                "source_committees": "; ".join(committees),
                "source_roles": "; ".join(roles),
                "suggested_branch": scope.get("branch") or "",
                "suggested_unit": scope.get("unit") or "",
                "suggested_department": scope.get("department") or "",
                "email": "",
                "designation": "",
                "office": "",
                "employee_id": "",
                "notes": "",
            }
        )

    return export_rows


def write_missing_profiles_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def export_missing_profiles_template(
    seed_module,
    *,
    output_path: Path | None = None,
    include_coordinators: bool = False,
    include_lab_incharges: bool = False,
) -> MissingProfileExportResult:
    report = build_reconciliation_report(seed_module)
    rows = build_missing_profile_export_rows(
        report,
        include_coordinators=include_coordinators,
        include_lab_incharges=include_lab_incharges,
    )
    target = output_path or default_export_path()
    write_missing_profiles_csv(target, rows)
    return MissingProfileExportResult(
        rows=rows,
        exported_count=len(rows),
        excluded_department_level_count=report.summary.unique_people_department_excluded,
        excluded_coordinator_lab_count=report.summary.unique_people_coordinator_lab_excluded,
        output_path=str(target),
    )
