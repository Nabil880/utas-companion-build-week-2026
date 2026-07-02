"""Teams-verified extracted-name → StaffProfile reconciliation for invigilation cycles (INVIG-1R)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from apps.accounts.hr_roster import clean_email, is_valid_email
from apps.accounts.models import StaffProfile
from apps.accounts.staff_org import CANONICAL_ENGINEERING_DEPT
from apps.accounts.utas_branches import branch_from_config_value
from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
    PdfExtractionRun,
    StaffDutyChartRow,
)
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from apps.exams_invigilation.services.staff_matching_review_services import (
    _apply_profile_to_cycle_names,
)
from apps.exams_invigilation.services.staff_name_variants import (
    collect_raw_variants_for_identity,
    equivalent_pending_records,
)
from apps.exams_invigilation.staff_profile_reconciliation import (
    TeamsStaffEntry,
    _command_audit_actor,
    _create_user_and_profile,
    _default_lecturer_role,
    _find_profile_by_email,
    parse_teams_staff_export,
)

User = get_user_model()

EXTRACTED_NAME_RE = re.compile(r"^-?\s*Extracted Name:\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE)

ACTION_LINK = "LINK_EXISTING_PROFILE"
ACTION_CREATE = "CREATE_USER_AND_STAFF_PROFILE_AND_LINK"
ACTION_INPUT_CONFLICT = "INPUT_CONFLICT"
ACTION_MANUAL = "MANUAL_REVIEW"
ACTION_SKIP_CONFIRMED = "SKIP_ALREADY_CONFIRMED"
ACTION_SKIP_UNRESOLVED = "SKIP_LEFT_UNRESOLVED"
ACTION_SKIP_NOT_APPROVED = "SKIP_NOT_APPROVED"

CONFIDENCE_SOURCE = "TEAMS_VERIFIED_EMAIL"
ALIAS_SOURCE = InvigilationStaffNameAlias.SOURCE_IMPORTED
ALIAS_NOTES = "Teams-verified mapping provided by Head during first-cycle calibration."

DEFAULT_UNIT = "Mechanical & Chemical Engineering"
DEFAULT_BRANCH = "Muscat"

TEAMS_VERIFIED_UNIT_MAP: tuple[tuple[str, str], ...] = (
    ("engineering department / mechanical", DEFAULT_UNIT),
    ("engineering & technology department / mechanical and chemical en", DEFAULT_UNIT),
    ("engineering department / civil & arch", "Civil & Architectural Engineering"),
    ("engineering department / eee", "Electrical, Electronics & Computer Engineering"),
    ("electrical, electronic an", "Electrical, Electronics & Computer Engineering"),
    ("engineering & technology department / electrical, electronic an", "Electrical, Electronics & Computer Engineering"),
)

TEAMS_ONLY_FIELDS = (
    "mobile",
    "out_of_office",
    "presence_status",
    "timezone_hint",
    "company_when_muscat_only",
)


@dataclass
class TeamsVerifiedMappingRow:
    raw_extracted_name: str
    teams_display_name: str = ""
    teams_email: str = ""
    chat_email: str = ""
    designation: str = ""
    job_title: str = ""
    department_path: str = ""
    department: str = CANONICAL_ENGINEERING_DEPT
    unit: str = ""
    branch: str = DEFAULT_BRANCH
    work_phone: str = ""
    work_location: str = ""
    company: str = ""
    unit_defaulted: bool = False
    parse_warnings: list[str] = field(default_factory=list)
    ignored_fields: list[str] = field(default_factory=list)
    source_block: int = 0


@dataclass
class TeamsVerifiedReconciliationRow:
    raw_extracted_name: str
    equivalent_variants: list[str] = field(default_factory=list)
    teams_display_name: str = ""
    teams_email: str = ""
    user_id: int | None = None
    profile_id: int | None = None
    action: str = ""
    unit: str = ""
    branch: str = DEFAULT_BRANCH
    designation: str = ""
    work_phone: str = ""
    work_location: str = ""
    ignored_fields: list[str] = field(default_factory=list)
    assignments_affected: int = 0
    chart_rows_affected: int = 0
    confidence_source: str = CONFIDENCE_SOURCE
    detail: str = ""
    match_record_id: int | None = None
    match_status: str = ""
    unit_defaulted: bool = False
    profiles_fields_to_fill: list[str] = field(default_factory=list)


@dataclass
class TeamsVerifiedParseResult:
    rows: list[TeamsVerifiedMappingRow] = field(default_factory=list)
    parse_issues: list[str] = field(default_factory=list)
    input_conflicts: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class TeamsVerifiedReconciliationReport:
    cycle_id: int
    cycle_title: str = ""
    parsed_rows: int = 0
    rows: list[TeamsVerifiedReconciliationRow] = field(default_factory=list)
    parse_issues: list[str] = field(default_factory=list)
    input_conflicts: dict[str, list[str]] = field(default_factory=dict)
    linked_existing: int = 0
    profiles_to_create: int = 0
    skipped_confirmed: int = 0
    skipped_unresolved: int = 0
    input_conflict_count: int = 0
    manual_review_count: int = 0
    applied_linked: int = 0
    applied_created: int = 0
    aliases_created: int = 0
    aliases_updated: int = 0
    assignments_updated: int = 0
    chart_rows_updated: int = 0
    skipped_apply_count: int = 0
    approved_apply_count: int = 0
    skipped_not_approved: int = 0


def load_approved_raw_names(path: Path) -> set[str]:
    """Load exact raw extracted names approved for Teams-verified apply."""
    names: set[str] = set()
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        names.add(stripped)
    return names


def default_approved_path(custom_path: str | Path | None = None) -> Path:
    if custom_path:
        path = Path(custom_path)
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        return path
    return Path(settings.BASE_DIR) / "invigilation_teams_verified_approved_cycle_2.txt"


def apply_approved_raw_name_filter(
    rows: list[TeamsVerifiedReconciliationRow],
    approved_raw_names: set[str],
) -> int:
    """Mark apply-eligible rows outside the approval manifest as SKIP_NOT_APPROVED."""
    blocked = 0
    for row in rows:
        if row.action not in {ACTION_LINK, ACTION_CREATE}:
            continue
        if row.raw_extracted_name in approved_raw_names:
            continue
        row.action = ACTION_SKIP_NOT_APPROVED
        row.detail = "Not in approved raw-names file"
        blocked += 1
    return blocked


def _recount_report_actions(report: TeamsVerifiedReconciliationReport) -> None:
    report.linked_existing = sum(1 for row in report.rows if row.action == ACTION_LINK)
    report.profiles_to_create = sum(1 for row in report.rows if row.action == ACTION_CREATE)
    report.skipped_confirmed = sum(1 for row in report.rows if row.action == ACTION_SKIP_CONFIRMED)
    report.skipped_unresolved = sum(1 for row in report.rows if row.action == ACTION_SKIP_UNRESOLVED)
    report.input_conflict_count = sum(1 for row in report.rows if row.action == ACTION_INPUT_CONFLICT)
    report.manual_review_count = sum(1 for row in report.rows if row.action == ACTION_MANUAL)
    report.skipped_not_approved = sum(1 for row in report.rows if row.action == ACTION_SKIP_NOT_APPROVED)
    report.approved_apply_count = report.linked_existing + report.profiles_to_create


def default_mapping_path(custom_path: str | Path | None = None) -> Path:
    if custom_path:
        path = Path(custom_path)
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        return path
    return Path(settings.BASE_DIR) / "invigilation_teams_verified_mapping_cycle_2.txt"


def map_teams_verified_unit(department_path: str, department_field: str = "") -> tuple[str, bool, str]:
    """Return canonical unit, whether unit was defaulted, and review note."""
    path = (department_path or department_field or "").strip()
    normalized = path.casefold()
    if not path:
        return DEFAULT_UNIT, True, "No unit text — defaulted to Mechanical & Chemical Engineering"

    for key, unit in TEAMS_VERIFIED_UNIT_MAP:
        if key in normalized or normalized == key:
            return unit, False, ""

    if "/" in path:
        right = path.split("/", 1)[1].strip().casefold()
        for key, unit in TEAMS_VERIFIED_UNIT_MAP:
            fragment = key.split("/")[-1].strip() if "/" in key else key
            if right == fragment or right in fragment or fragment in right:
                return unit, False, ""

    return "", False, f"Unclear unit text: {path!r}"


def _teams_block_ignored_fields(entry: TeamsStaffEntry) -> list[str]:
    ignored: list[str] = []
    if entry.mobile:
        ignored.append("mobile")
    if entry.chat_id and entry.chat_id.casefold() == (entry.email or "").casefold():
        ignored.append("chat_email_duplicate")
    company = (entry.branch or "").strip()
    if company.casefold() == "muscat":
        ignored.append("company_when_muscat_only")
    ignored.extend(["out_of_office", "presence_status", "timezone_hint"])
    return ignored


def parse_teams_verified_mapping_file(text: str) -> TeamsVerifiedParseResult:
    result = TeamsVerifiedParseResult()
    matches = list(EXTRACTED_NAME_RE.finditer(text))
    if not matches:
        result.parse_issues.append("No 'Extracted Name:' blocks found in input file.")
        return result

    for index, match in enumerate(matches):
        raw_name = match.group(1).strip()
        if not raw_name:
            result.parse_issues.append(f"Block {index + 1}: empty extracted name.")
            continue

        block_end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        block_text = text[match.end() : block_end]
        teams_text = block_text.split("Teams:", 1)[1] if "Teams:" in block_text else block_text
        if "Teams:" in block_text and not teams_text.strip():
            result.parse_issues.append(f"{raw_name!r}: missing Teams section content.")

        entries = parse_teams_staff_export(teams_text)
        row = TeamsVerifiedMappingRow(raw_extracted_name=raw_name, source_block=index + 1)
        if not entries:
            row.parse_warnings.append("Could not parse Teams contact block.")
            result.rows.append(row)
            continue

        if len(entries) > 1:
            row.parse_warnings.append(f"Multiple Teams blocks parsed ({len(entries)}); using first.")

        entry = entries[0]
        row.teams_display_name = entry.full_name.strip()
        for line in teams_text.splitlines():
            stripped = line.strip()
            if stripped.casefold().startswith("engineering") and "/" in stripped:
                row.department_path = stripped
                break
        if not row.department_path:
            row.department_path = entry.department_path.strip()
        row.teams_email = clean_email(entry.email)
        row.chat_email = clean_email(entry.chat_id) if entry.chat_id else ""
        row.designation = entry.job_title.strip()
        row.job_title = entry.job_title.strip()
        row.work_phone = entry.work_phone.strip()
        row.company = entry.branch or ""

        loc_match = re.search(
            r"Work location\s*\n\s*(.+)",
            teams_text,
            re.IGNORECASE,
        )
        if loc_match:
            row.work_location = loc_match.group(1).strip()

        unit, unit_defaulted, unit_note = map_teams_verified_unit(
            row.department_path,
            entry.department,
        )
        row.unit = unit
        row.unit_defaulted = unit_defaulted
        if unit_note:
            row.parse_warnings.append(unit_note)

        row.branch = branch_from_config_value(entry.branch or "Muscat") or DEFAULT_BRANCH
        row.department = CANONICAL_ENGINEERING_DEPT

        if not row.teams_display_name:
            row.parse_warnings.append("Missing Teams display name.")
        identifier = row.teams_email or row.chat_email
        if not identifier:
            row.parse_warnings.append("Missing email and chat email.")
        elif not is_valid_email(identifier):
            row.parse_warnings.append(f"Invalid email/chat identifier: {identifier!r}")

        row.ignored_fields = _teams_block_ignored_fields(entry)
        result.rows.append(row)

    raw_emails: dict[str, set[str]] = {}
    for row in result.rows:
        email = (row.teams_email or row.chat_email or "").casefold()
        raw_emails.setdefault(row.raw_extracted_name, set())
        if email:
            raw_emails[row.raw_extracted_name].add(email)

    for raw_name, emails in raw_emails.items():
        if len(emails) > 1:
            result.input_conflicts[raw_name] = sorted(emails)

    return result


def _latest_run(cycle: InvigilationCycle) -> PdfExtractionRun | None:
    return cycle.extraction_runs.order_by("-run_number").first()


def _count_cycle_name_usage(cycle: InvigilationCycle, identity_key: str) -> tuple[int, int]:
    assignment_count = 0
    for raw in (
        InvigilationAssignment.objects.filter(cycle=cycle)
        .exclude(staff_name_raw="")
        .values_list("staff_name_raw", flat=True)
    ):
        if invigilator_identity_key(raw) == identity_key:
            assignment_count += 1

    chart_count = 0
    latest_run = _latest_run(cycle)
    if latest_run:
        for raw in (
            StaffDutyChartRow.objects.filter(extraction_run=latest_run)
            .exclude(staff_name_raw="")
            .values_list("staff_name_raw", flat=True)
        ):
            if invigilator_identity_key(raw) == identity_key:
                chart_count += 1
    return assignment_count, chart_count


def _find_cycle_match(cycle: InvigilationCycle, raw_name: str) -> InvigilationStaffNameMatch | None:
    exact = InvigilationStaffNameMatch.objects.filter(cycle=cycle, raw_name=raw_name).first()
    if exact:
        return exact
    identity_key = invigilator_identity_key(raw_name)
    for record in InvigilationStaffNameMatch.objects.filter(cycle=cycle):
        if invigilator_identity_key(record.raw_name) == identity_key:
            return record
    return None


def _profile_fields_to_fill(profile: StaffProfile, mapping: TeamsVerifiedMappingRow) -> list[str]:
    fields: list[str] = []
    if not (profile.name or "").strip() and mapping.teams_display_name:
        fields.append("name")
    if not (profile.email or "").strip() and (mapping.teams_email or mapping.chat_email):
        fields.append("email")
    if not (profile.unit or "").strip() and mapping.unit:
        fields.append("unit")
    if not (profile.department or "").strip():
        fields.append("department")
    if not (profile.branch or "").strip() and mapping.branch:
        fields.append("branch")
    if not (profile.designation or "").strip() and (mapping.job_title or mapping.designation):
        fields.append("designation")
    if not (profile.extension or "").strip() and mapping.work_phone:
        fields.append("extension")
    if not (profile.office or "").strip() and mapping.work_location:
        if mapping.work_location.casefold() not in {"utas-muscat", "muscat"}:
            fields.append("office")
    return fields


def _fill_blank_profile_fields(profile: StaffProfile, mapping: TeamsVerifiedMappingRow) -> list[str]:
    filled: list[str] = []
    if not (profile.name or "").strip() and mapping.teams_display_name:
        profile.name = mapping.teams_display_name
        filled.append("name")
    email = mapping.teams_email or mapping.chat_email
    if not (profile.email or "").strip() and email:
        profile.email = email
        filled.append("email")
    if not (profile.unit or "").strip() and mapping.unit:
        profile.unit = mapping.unit
        filled.append("unit")
    if not (profile.department or "").strip():
        profile.department = mapping.department
        filled.append("department")
    if not (profile.branch or "").strip() and mapping.branch:
        profile.branch = mapping.branch
        filled.append("branch")
    title = mapping.job_title or mapping.designation
    if not (profile.designation or "").strip() and title:
        profile.designation = title
        filled.append("designation")
    if not (profile.extension or "").strip() and mapping.work_phone:
        profile.extension = mapping.work_phone
        filled.append("extension")
    if not (profile.office or "").strip() and mapping.work_location:
        if mapping.work_location.casefold() not in {"utas-muscat", "muscat"}:
            profile.office = mapping.work_location
            filled.append("office")
    if filled:
        profile.save(update_fields=filled)
    return filled


def _mapping_to_teams_entry(mapping: TeamsVerifiedMappingRow) -> TeamsStaffEntry:
    email = mapping.teams_email or mapping.chat_email
    return TeamsStaffEntry(
        full_name=mapping.teams_display_name,
        email=email,
        chat_id=mapping.chat_email,
        job_title=mapping.job_title or mapping.designation,
        department_path=mapping.department_path,
        department=mapping.department,
        unit=mapping.unit,
        branch=mapping.branch,
        work_phone=mapping.work_phone,
        source_block=mapping.source_block,
    )


def _classify_mapping_row(
    *,
    cycle: InvigilationCycle,
    mapping: TeamsVerifiedMappingRow,
    input_conflicts: dict[str, list[str]],
) -> TeamsVerifiedReconciliationRow:
    row = TeamsVerifiedReconciliationRow(
        raw_extracted_name=mapping.raw_extracted_name,
        teams_display_name=mapping.teams_display_name,
        teams_email=mapping.teams_email or mapping.chat_email,
        unit=mapping.unit,
        branch=mapping.branch,
        designation=mapping.job_title or mapping.designation,
        work_phone=mapping.work_phone,
        work_location=mapping.work_location,
        ignored_fields=list(mapping.ignored_fields),
        unit_defaulted=mapping.unit_defaulted,
    )

    identity_key = invigilator_identity_key(mapping.raw_extracted_name)
    row.equivalent_variants = [
        variant
        for variant in collect_raw_variants_for_identity(cycle, identity_key)
        if variant != mapping.raw_extracted_name
    ]
    row.assignments_affected, row.chart_rows_affected = _count_cycle_name_usage(cycle, identity_key)

    if mapping.raw_extracted_name in input_conflicts:
        row.action = ACTION_INPUT_CONFLICT
        row.detail = (
            "Duplicate extracted name maps to different Teams emails: "
            + ", ".join(input_conflicts[mapping.raw_extracted_name])
        )
        return row

    if mapping.parse_warnings:
        unclear_unit = any("Unclear unit text" in warning for warning in mapping.parse_warnings)
        missing_email = any("Missing email" in warning for warning in mapping.parse_warnings)
        if unclear_unit or missing_email or any("Could not parse" in w for w in mapping.parse_warnings):
            row.action = ACTION_MANUAL
            row.detail = "; ".join(mapping.parse_warnings)
            return row

    identifier = mapping.teams_email or mapping.chat_email
    if not identifier or not is_valid_email(identifier):
        row.action = ACTION_MANUAL
        row.detail = "Missing or invalid Teams email."
        return row

    if not mapping.teams_display_name:
        row.action = ACTION_MANUAL
        row.detail = "Missing Teams display name."
        return row

    if not mapping.unit:
        row.action = ACTION_MANUAL
        row.detail = "Unit text could not be mapped to a canonical unit."
        return row

    cycle_variants = collect_raw_variants_for_identity(cycle, identity_key)
    match = _find_cycle_match(cycle, mapping.raw_extracted_name)
    if not match and not cycle_variants:
        row.action = ACTION_MANUAL
        row.detail = "Extracted name not found in this cycle."
        return row

    if match:
        row.match_record_id = match.pk
        row.match_status = match.status
        if match.status == InvigilationStaffNameMatch.STATUS_CONFIRMED:
            row.action = ACTION_SKIP_CONFIRMED
            row.detail = "Already confirmed in this cycle."
            return row
        if match.status == InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED:
            row.action = ACTION_SKIP_UNRESOLVED
            row.detail = "Left unresolved by Head — skipped."
            return row

    profile = _find_profile_by_email(identifier)
    if profile:
        row.profile_id = profile.pk
        row.user_id = profile.user_id
        row.action = ACTION_LINK
        row.profiles_fields_to_fill = _profile_fields_to_fill(profile, mapping)
        row.detail = "Existing StaffProfile matched by Teams email."
        return row

    row.action = ACTION_CREATE
    row.detail = "No existing User/StaffProfile for Teams email — safe create proposed."
    row.profiles_fields_to_fill = [
        "name",
        "email",
        "unit",
        "department",
        "branch",
        "designation",
        "extension",
        "office",
    ]
    return row


def build_teams_verified_reconciliation_report(
    *,
    cycle: InvigilationCycle,
    input_path: Path,
) -> TeamsVerifiedReconciliationReport:
    text = input_path.read_text(encoding="utf-8", errors="replace")
    parsed = parse_teams_verified_mapping_file(text)
    report = TeamsVerifiedReconciliationReport(
        cycle_id=cycle.pk,
        cycle_title=getattr(cycle, "display_title", None) or cycle.title,
        parsed_rows=len(parsed.rows),
        parse_issues=parsed.parse_issues,
        input_conflicts=parsed.input_conflicts,
    )

    for mapping in parsed.rows:
        row = _classify_mapping_row(
            cycle=cycle,
            mapping=mapping,
            input_conflicts=parsed.input_conflicts,
        )
        report.rows.append(row)

    _recount_report_actions(report)
    return report


def _table_row(cells: list[str], widths: list[int]) -> str:
    return " | ".join((cell or "")[: width - 1].ljust(width) for cell, width in zip(cells, widths, strict=False))


def format_teams_verified_dry_run_table(report: TeamsVerifiedReconciliationReport) -> str:
    headers = [
        "Raw extracted",
        "Equiv variants",
        "Teams name",
        "Teams email",
        "User id",
        "Profile id",
        "Action",
        "Unit",
        "Branch",
        "Title",
        "Ext",
        "Office",
        "Ignored",
        "Assign",
        "Chart",
        "Source",
        "Detail",
    ]
    widths = [26, 22, 24, 28, 8, 10, 28, 24, 8, 14, 6, 10, 14, 7, 6, 18, 30]
    lines = [
        f"Teams-verified staff reconciliation — {report.cycle_title} (cycle {report.cycle_id})",
        f"Parsed rows: {report.parsed_rows}",
        "=" * (sum(widths) + 3 * (len(widths) - 1)),
        _table_row(headers, widths),
        _table_row(["-" * (w - 1) for w in widths], widths),
    ]
    for row in report.rows:
        equiv = ", ".join(row.equivalent_variants[:2])
        if len(row.equivalent_variants) > 2:
            equiv += "…"
        lines.append(
            _table_row(
                [
                    row.raw_extracted_name,
                    equiv,
                    row.teams_display_name,
                    row.teams_email,
                    str(row.user_id or ""),
                    str(row.profile_id or ""),
                    row.action + ("*" if row.unit_defaulted else ""),
                    row.unit,
                    row.branch,
                    row.designation,
                    row.work_phone,
                    row.work_location,
                    ",".join(row.ignored_fields[:3]),
                    str(row.assignments_affected),
                    str(row.chart_rows_affected),
                    row.confidence_source,
                    row.detail,
                ],
                widths,
            )
        )
    lines.extend(
        [
            "",
            f"LINK_EXISTING_PROFILE: {report.linked_existing}",
            f"CREATE_USER_AND_STAFF_PROFILE_AND_LINK: {report.profiles_to_create}",
            f"SKIP_ALREADY_CONFIRMED: {report.skipped_confirmed}",
            f"SKIP_LEFT_UNRESOLVED: {report.skipped_unresolved}",
            f"INPUT_CONFLICT: {report.input_conflict_count}",
            f"MANUAL_REVIEW: {report.manual_review_count}",
            f"SKIP_NOT_APPROVED: {report.skipped_not_approved}",
            f"APPROVED_TO_APPLY: {report.approved_apply_count}",
        ]
    )
    if report.input_conflicts:
        lines.append("")
        lines.append("Input conflicts (duplicate raw extracted names):")
        for raw_name, emails in sorted(report.input_conflicts.items()):
            lines.append(f"- {raw_name!r}: {', '.join(emails)}")
    if report.parse_issues:
        lines.append("")
        lines.append("Parse issues:")
        lines.extend(f"- {issue}" for issue in report.parse_issues)
    return "\n".join(lines)


def _upsert_teams_verified_alias(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    raw_name: str,
    profile: StaffProfile,
) -> tuple[bool, bool]:
    from apps.exams_invigilation.services import staff_alias_services

    before = InvigilationStaffNameAlias.objects.filter(
        normalized_name=invigilator_identity_key(raw_name),
        unit=cycle.unit or "",
        branch=cycle.branch or "",
        status=InvigilationStaffNameAlias.STATUS_ACTIVE,
    ).first()
    staff_alias_services.create_or_update_alias(
        user=user,
        cycle=cycle,
        raw_name=raw_name,
        staff_profile=profile,
        source=ALIAS_SOURCE,
        notes=ALIAS_NOTES,
    )
    after = InvigilationStaffNameAlias.objects.filter(
        normalized_name=invigilator_identity_key(raw_name),
        unit=cycle.unit or "",
        branch=cycle.branch or "",
        status=InvigilationStaffNameAlias.STATUS_ACTIVE,
    ).first()
    if not after:
        return False, False
    if before and before.pk == after.pk:
        return False, True
    return True, not bool(before)


@transaction.atomic
def _apply_teams_verified_row(
    *,
    user: AbstractBaseUser,
    cycle: InvigilationCycle,
    mapping: TeamsVerifiedMappingRow,
    row: TeamsVerifiedReconciliationRow,
) -> dict[str, int]:
    stats = {
        "profiles_created": 0,
        "profiles_linked": 0,
        "aliases_created": 0,
        "aliases_updated": 0,
        "assignments_updated": 0,
        "chart_rows_updated": 0,
    }

    profile: StaffProfile | None = None
    if row.action == ACTION_LINK and row.profile_id:
        profile = StaffProfile.objects.select_related("user").filter(pk=row.profile_id).first()
        if not profile:
            raise ValueError(f"StaffProfile {row.profile_id} not found.")
        _fill_blank_profile_fields(profile, mapping)
        stats["profiles_linked"] = 1
    elif row.action == ACTION_CREATE:
        entry = _mapping_to_teams_entry(mapping)
        _, profile = _create_user_and_profile(entry, overwrite_existing=False)
        stats["profiles_created"] = 1
        log_invigilation(
            user,
            "INVIGILATION_TEAMS_VERIFIED_PROFILE_CREATED",
            "StaffProfile",
            profile.pk,
            after={
                "email": profile.email,
                "name": profile.name,
                "unit": profile.unit,
                "branch": profile.branch,
                "raw_extracted_name": mapping.raw_extracted_name,
            },
        )
    else:
        return stats

    identity_key = invigilator_identity_key(mapping.raw_extracted_name)
    match = _find_cycle_match(cycle, mapping.raw_extracted_name)
    if not match:
        match = InvigilationStaffNameMatch.objects.filter(
            cycle=cycle,
            normalized_name=identity_key,
        ).first()
    if match:
        match.staff_profile = profile
        match.status = InvigilationStaffNameMatch.STATUS_CONFIRMED
        match.confirmed_by = user
        match.confirmed_at = timezone.now()
        if match.normalized_name != identity_key:
            conflict = InvigilationStaffNameMatch.objects.filter(
                cycle=cycle,
                normalized_name=identity_key,
            ).exclude(pk=match.pk).first()
            if conflict and conflict.status == InvigilationStaffNameMatch.STATUS_PENDING:
                if len(conflict.raw_name) > len(match.raw_name):
                    match.raw_name = conflict.raw_name
                conflict.delete()
            if not InvigilationStaffNameMatch.objects.filter(
                cycle=cycle,
                normalized_name=identity_key,
            ).exclude(pk=match.pk).exists():
                match.normalized_name = identity_key
        match.save()

    for equivalent in equivalent_pending_records(
        cycle,
        identity_key=identity_key,
        exclude_record_id=match.pk if match else None,
    ):
        equivalent.staff_profile = profile
        equivalent.status = InvigilationStaffNameMatch.STATUS_CONFIRMED
        equivalent.confirmed_by = user
        equivalent.confirmed_at = timezone.now()
        equivalent.save()

    assignment_updates, chart_updates = _apply_profile_to_cycle_names(
        cycle,
        normalized_name=identity_key,
        profile=profile,
        match_status=InvigilationAssignment.MATCH_CONFIRMED,
    )
    stats["assignments_updated"] = assignment_updates
    stats["chart_rows_updated"] = chart_updates

    for raw_variant in collect_raw_variants_for_identity(cycle, identity_key):
        created, _updated = _upsert_teams_verified_alias(
            user=user,
            cycle=cycle,
            raw_name=raw_variant,
            profile=profile,
        )
        if created:
            stats["aliases_created"] += 1
        else:
            stats["aliases_updated"] += 1

    return stats


@transaction.atomic
def run_teams_verified_reconciliation(
    *,
    cycle: InvigilationCycle,
    input_path: Path,
    apply: bool = False,
    actor: AbstractBaseUser | None = None,
    approved_raw_names: set[str] | None = None,
) -> TeamsVerifiedReconciliationReport:
    report = build_teams_verified_reconciliation_report(cycle=cycle, input_path=input_path)
    if approved_raw_names is not None:
        apply_approved_raw_name_filter(report.rows, approved_raw_names)
        _recount_report_actions(report)

    audit_actor = actor or _command_audit_actor()

    if apply and approved_raw_names is None:
        raise ValueError("Apply requires --approved-raw-names with an explicit approval manifest.")

    if audit_actor and not apply:
        log_invigilation(
            audit_actor,
            "INVIGILATION_TEAMS_VERIFIED_STAFF_RECONCILIATION_DRY_RUN",
            "InvigilationCycle",
            cycle.pk,
            after={
                "apply": apply,
                "input_file": input_path.name,
                "parsed_rows": report.parsed_rows,
                "linked_existing": report.linked_existing,
                "profiles_to_create": report.profiles_to_create,
                "skipped_confirmed": report.skipped_confirmed,
                "skipped_unresolved": report.skipped_unresolved,
                "input_conflicts": report.input_conflict_count,
                "manual_review": report.manual_review_count,
                "skipped_not_approved": report.skipped_not_approved,
                "approved_apply_count": report.approved_apply_count,
            },
        )

    if not apply:
        return report

    if not audit_actor:
        raise ValueError("No audit actor available for apply.")

    mapping_by_raw = {row.raw_extracted_name: row for row in parse_teams_verified_mapping_file(
        input_path.read_text(encoding="utf-8", errors="replace")
    ).rows}

    for row in report.rows:
        if row.action not in {ACTION_LINK, ACTION_CREATE}:
            report.skipped_apply_count += 1
            continue
        mapping = mapping_by_raw.get(row.raw_extracted_name)
        if not mapping:
            report.skipped_apply_count += 1
            continue
        try:
            stats = _apply_teams_verified_row(
                user=audit_actor,
                cycle=cycle,
                mapping=mapping,
                row=row,
            )
        except Exception as exc:
            row.detail = f"Apply failed: {exc}"
            report.skipped_apply_count += 1
            continue

        report.applied_linked += stats["profiles_linked"]
        report.applied_created += stats["profiles_created"]
        report.aliases_created += stats["aliases_created"]
        report.aliases_updated += stats["aliases_updated"]
        report.assignments_updated += stats["assignments_updated"]
        report.chart_rows_updated += stats["chart_rows_updated"]

    log_invigilation(
        audit_actor,
        "INVIGILATION_TEAMS_VERIFIED_MATCH_APPLIED",
        "InvigilationCycle",
        cycle.pk,
        after={
            "cycle_id": cycle.pk,
            "rows_linked_existing": report.applied_linked,
            "profiles_created": report.applied_created,
            "aliases_created": report.aliases_created,
            "aliases_updated": report.aliases_updated,
            "assignments_updated": report.assignments_updated,
            "chart_rows_updated": report.chart_rows_updated,
            "skipped_apply_count": report.skipped_apply_count,
            "input_conflict_count": report.input_conflict_count,
            "manual_review_count": report.manual_review_count,
            "skipped_not_approved": report.skipped_not_approved,
            "approved_apply_count": report.approved_apply_count,
        },
    )
    return report
