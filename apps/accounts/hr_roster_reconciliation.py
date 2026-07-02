"""HR roster vs StaffProfile dry-run reconciliation (CR-2A)."""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

from apps.accounts.committee_reconciliation import build_reconciliation_report, normalize_person_name
from apps.accounts.hr_identity_resolution import load_accepted_variant_map
from apps.accounts.committee_seed import eece_muscat_s2_2526
from apps.accounts.hr_roster import (
    HRRosterEntry,
    HRRosterParseResult,
    clean_person_name,
    engineering_department_aliases,
    normalize_person_name as hr_normalize_person_name,
    resolve_profile_unit,
)
from apps.accounts.models import StaffProfile
from apps.accounts.role_resolution import get_effective_role_key
from apps.accounts.utas_branches import UtasBranch, branch_from_config_value
from apps.final_year_projects.org import units_equivalent

EXPORT_FILES = {
    "matched": "hr_roster_matched.csv",
    "hr_missing": "hr_missing_in_db.csv",
    "db_missing": "db_missing_in_hr.csv",
    "email_name_mismatches": "hr_email_name_mismatches.csv",
    "scope_role_mismatches": "hr_scope_role_mismatches.csv",
    "unit_head_intake": "unit_head_staff_details_intake.csv",
    "committee_crosscheck": "committee_hr_crosscheck.csv",
}


@dataclass
class ReconciliationRow:
    section: str = ""
    hr_full_name: str = ""
    hr_email: str = ""
    hr_unit: str = ""
    hr_branch: str = ""
    hr_department: str = ""
    hr_is_hod: bool = False
    hr_is_hou: bool = False
    profile_id: int | None = None
    db_name: str = ""
    db_email: str = ""
    db_unit: str = ""
    db_branch: str = ""
    db_department: str = ""
    db_role: str = ""
    reason: str = ""


@dataclass
class CommitteeCrosscheckRow:
    committee_source_name: str
    normalized_name: str
    status: str
    hr_full_name: str = ""
    hr_email: str = ""
    profile_id: int | None = None
    profile_name: str = ""
    reason: str = ""


@dataclass
class HRReconciliationSummary:
    hr_rows_read: int = 0
    hr_rows_without_valid_email: int = 0
    matched_in_db: int = 0
    hr_missing_in_db: int = 0
    db_missing_in_hr: int = 0
    email_mismatch: int = 0
    name_mismatch: int = 0
    scope_mismatch: int = 0
    role_or_title_mismatch: int = 0
    no_linked_user: int = 0
    optional_details_missing: int = 0
    committee_pdf_missing_found_in_hr: int = 0
    committee_pdf_missing_still_missing: int = 0
    accepted_email_variants: int = 0


@dataclass
class HRReconciliationReport:
    summary: HRReconciliationSummary = field(default_factory=HRReconciliationSummary)
    hr_in_db_matched: list[ReconciliationRow] = field(default_factory=list)
    hr_missing_in_db: list[ReconciliationRow] = field(default_factory=list)
    db_missing_in_hr: list[ReconciliationRow] = field(default_factory=list)
    email_mismatch: list[ReconciliationRow] = field(default_factory=list)
    name_mismatch: list[ReconciliationRow] = field(default_factory=list)
    scope_mismatch: list[ReconciliationRow] = field(default_factory=list)
    role_or_title_mismatch: list[ReconciliationRow] = field(default_factory=list)
    no_linked_user: list[ReconciliationRow] = field(default_factory=list)
    optional_profile_details_missing: list[ReconciliationRow] = field(default_factory=list)
    committee_crosscheck: list[CommitteeCrosscheckRow] = field(default_factory=list)
    accepted_email_variants: list[ReconciliationRow] = field(default_factory=list)
    export_paths: dict[str, str] = field(default_factory=dict)


def default_export_dir() -> Path:
    return Path(settings.BASE_DIR) / "tmp"


def _canonical_branch(value: str) -> str:
    return branch_from_config_value(value) or (value or "").strip()


def _profile_in_engineering_muscat(profile: StaffProfile) -> bool:
    branch = _canonical_branch(profile.branch or "")
    if branch != UtasBranch.MUSCAT:
        return False
    dept = (profile.department or "").strip()
    if dept and dept not in engineering_department_aliases():
        unit = resolve_profile_unit(profile.unit or "")
        if unit not in {
            "Civil & Architectural Engineering",
            "Electrical, Electronics & Computer Engineering",
            "Mechanical & Chemical Engineering",
            "Mathematics",
        }:
            return False
    return True


def _base_row_from_hr(entry: HRRosterEntry) -> ReconciliationRow:
    return ReconciliationRow(
        hr_full_name=entry.full_name,
        hr_email=entry.email,
        hr_unit=entry.unit,
        hr_branch=entry.branch,
        hr_department=entry.department,
        hr_is_hod=entry.is_hod,
        hr_is_hou=entry.is_hou,
    )


def _attach_profile(row: ReconciliationRow, profile: StaffProfile) -> ReconciliationRow:
    row.profile_id = profile.pk
    row.db_name = profile.name
    row.db_email = profile.email
    row.db_unit = profile.unit or ""
    row.db_branch = profile.branch or ""
    row.db_department = profile.department or ""
    row.db_role = get_effective_role_key(profile.user) or ""
    return row


def _scope_matches(entry: HRRosterEntry, profile: StaffProfile) -> bool:
    profile_branch = _canonical_branch(profile.branch or "")
    if profile_branch and profile_branch != UtasBranch.MUSCAT:
        return False
    if entry.unit and profile.unit:
        if not units_equivalent(entry.unit, profile.unit):
            return False
    dept = (profile.department or "").strip()
    if dept and dept not in engineering_department_aliases() and entry.department not in {dept, ""}:
        return False
    return True


def _role_matches(entry: HRRosterEntry, profile: StaffProfile) -> bool:
    role_key = get_effective_role_key(profile.user) or ""
    if entry.is_hod:
        return role_key == "HOD"
    if entry.is_hou:
        return role_key == "HOU"
    return True


def _index_profiles(profiles) -> tuple[dict[str, StaffProfile], dict[str, list[StaffProfile]]]:
    by_email: dict[str, StaffProfile] = {}
    by_name: dict[str, list[StaffProfile]] = defaultdict(list)
    for profile in profiles:
        email = (profile.email or "").strip().casefold()
        if email:
            by_email.setdefault(email, profile)
        by_name[hr_normalize_person_name(profile.name)].append(profile)
    return by_email, by_name


def build_hr_reconciliation_report(
    parse_result: HRRosterParseResult,
    *,
    resolution_csv_path: Path | None = None,
) -> HRReconciliationReport:
    report = HRReconciliationReport()
    summary = report.summary
    summary.hr_rows_read = len(parse_result.entries)
    summary.hr_rows_without_valid_email = len(parse_result.rows_without_valid_email)

    accepted_variants = load_accepted_variant_map(resolution_csv_path)

    profiles = list(
        StaffProfile.objects.select_related("user", "role").filter(user__isnull=False).order_by("pk")
    )
    engineering_profiles = [profile for profile in profiles if _profile_in_engineering_muscat(profile)]
    by_email, by_name = _index_profiles(engineering_profiles)
    matched_profile_ids: set[int] = set()

    for entry in parse_result.entries:
        profile = by_email.get(entry.email)
        row = _base_row_from_hr(entry)

        if profile:
            matched_profile_ids.add(profile.pk)
            _attach_profile(row, profile)
            row.section = "HR_IN_DB_MATCHED"
            report.hr_in_db_matched.append(row)
            summary.matched_in_db += 1

            if clean_person_name(profile.name).casefold() != clean_person_name(entry.full_name).casefold():
                name_row = ReconciliationRow(
                    section="NAME_MISMATCH",
                    hr_full_name=entry.full_name,
                    hr_email=entry.email,
                    profile_id=profile.pk,
                    db_name=profile.name,
                    db_email=profile.email,
                    reason="Same email but DB name differs from HR roster",
                )
                report.name_mismatch.append(name_row)
                summary.name_mismatch += 1

            if not _scope_matches(entry, profile):
                scope_row = _attach_profile(_base_row_from_hr(entry), profile)
                scope_row.section = "SCOPE_MISMATCH"
                scope_row.reason = "Branch, unit, or department differs between HR roster and DB profile"
                report.scope_mismatch.append(scope_row)
                summary.scope_mismatch += 1

            if not _role_matches(entry, profile):
                role_row = _attach_profile(_base_row_from_hr(entry), profile)
                role_row.section = "ROLE_OR_TITLE_MISMATCH"
                role_row.reason = "HR HoD/HoU marker does not match DB effective role"
                report.role_or_title_mismatch.append(role_row)
                summary.role_or_title_mismatch += 1

            user = getattr(profile, "user", None)
            if not user or not user.is_active:
                no_user_row = _attach_profile(_base_row_from_hr(entry), profile)
                no_user_row.section = "NO_LINKED_USER"
                no_user_row.reason = "StaffProfile exists but no active linked User"
                report.no_linked_user.append(no_user_row)
                summary.no_linked_user += 1

            if not (profile.office or "").strip() or not (profile.extension or "").strip() or not (
                profile.designation or ""
            ).strip():
                optional_row = _attach_profile(_base_row_from_hr(entry), profile)
                optional_row.section = "OPTIONAL_PROFILE_DETAILS_MISSING"
                optional_row.reason = "Office, extension, or designation missing in DB profile"
                report.optional_profile_details_missing.append(optional_row)
                summary.optional_details_missing += 1
            continue

        resolution = accepted_variants.get(entry.email)
        if resolution:
            db_profile = by_email.get(resolution.db_email)
            if not db_profile:
                db_profile = StaffProfile.objects.filter(email__iexact=resolution.db_email).select_related(
                    "user", "role"
                ).first()
            if db_profile:
                variant_row = _base_row_from_hr(entry)
                _attach_profile(variant_row, db_profile)
                variant_row.section = "ACCEPTED_EMAIL_VARIANT"
                variant_row.reason = (
                    f"Reviewed HR/DB email variant; keeping DB email {db_profile.email}"
                )
                report.accepted_email_variants.append(variant_row)
                summary.accepted_email_variants += 1
                matched_profile_ids.add(db_profile.pk)
                continue

        name_candidates = by_name.get(hr_normalize_person_name(entry.full_name), [])
        if len(name_candidates) == 1 and entry.email not in accepted_variants:
            candidate = name_candidates[0]
            email_row = _base_row_from_hr(entry)
            _attach_profile(email_row, candidate)
            email_row.section = "EMAIL_MISMATCH"
            email_row.reason = "Similar name in DB but email differs from HR roster"
            report.email_mismatch.append(email_row)
            summary.email_mismatch += 1

        missing_row = _base_row_from_hr(entry)
        missing_row.section = "HR_MISSING_IN_DB"
        missing_row.reason = "No StaffProfile/User match by HR email"
        report.hr_missing_in_db.append(missing_row)
        summary.hr_missing_in_db += 1

    hr_emails = {entry.email for entry in parse_result.entries}
    for profile in engineering_profiles:
        email = (profile.email or "").strip().casefold()
        if email in hr_emails:
            continue
        row = ReconciliationRow(
            section="DB_MISSING_IN_HR",
            profile_id=profile.pk,
            db_name=profile.name,
            db_email=profile.email,
            db_unit=profile.unit or "",
            db_branch=profile.branch or "",
            db_department=profile.department or "",
            db_role=get_effective_role_key(profile.user) or "",
            reason="Engineering/Muscat StaffProfile not present in HR roster",
        )
        report.db_missing_in_hr.append(row)
        summary.db_missing_in_hr += 1

        role_key = get_effective_role_key(profile.user) or ""
        if role_key in {"HOD", "HOU"}:
            role_row = ReconciliationRow(
                section="ROLE_OR_TITLE_MISMATCH",
                profile_id=profile.pk,
                db_name=profile.name,
                db_email=profile.email,
                db_role=role_key,
                reason="DB role is HoD/HoU but HR roster has no matching marker",
            )
            report.role_or_title_mismatch.append(role_row)
            summary.role_or_title_mismatch += 1

    _build_committee_crosscheck(report, parse_result, by_email, by_name)
    return report


def _build_committee_crosscheck(
    report: HRReconciliationReport,
    parse_result: HRRosterParseResult,
    by_email: dict[str, StaffProfile],
    by_name: dict[str, list[StaffProfile]],
) -> None:
    committee_report = build_reconciliation_report(eece_muscat_s2_2526)
    hr_by_email = {entry.email: entry for entry in parse_result.entries}
    hr_by_name: dict[str, list[HRRosterEntry]] = defaultdict(list)
    for entry in parse_result.entries:
        hr_by_name[hr_normalize_person_name(entry.full_name)].append(entry)

    for person in committee_report.missing_profile_unique_people:
        norm = person.normalized_name or normalize_person_name(person.source_name)
        hr_entry = None
        if person.email:
            hr_entry = hr_by_email.get(person.email.strip().casefold())
        if not hr_entry:
            candidates = hr_by_name.get(norm, [])
            if len(candidates) == 1:
                hr_entry = candidates[0]
            elif len(candidates) > 1:
                report.committee_crosscheck.append(
                    CommitteeCrosscheckRow(
                        committee_source_name=person.source_name,
                        normalized_name=norm,
                        status="COMMITTEE_NAME_VARIANT_AMBIGUOUS_IN_HR",
                        reason="Multiple HR roster matches for committee PDF name",
                    )
                )
                report.summary.committee_pdf_missing_still_missing += 1
                continue

        profile = by_email.get(hr_entry.email) if hr_entry else None
        if not profile:
            profile_candidates = by_name.get(norm, [])
            if len(profile_candidates) == 1:
                profile = profile_candidates[0]

        if hr_entry and profile:
            report.committee_crosscheck.append(
                CommitteeCrosscheckRow(
                    committee_source_name=person.source_name,
                    normalized_name=norm,
                    status="COMMITTEE_PDF_MISSING_BUT_ALREADY_IN_DB",
                    hr_full_name=hr_entry.full_name,
                    hr_email=hr_entry.email,
                    profile_id=profile.pk,
                    profile_name=profile.name,
                    reason="Committee PDF reconciliation missed existing DB profile; HR roster confirms identity",
                )
            )
            report.summary.committee_pdf_missing_found_in_hr += 1
        elif hr_entry:
            status = "COMMITTEE_PDF_MISSING_FOUND_IN_HR"
            if hr_normalize_person_name(hr_entry.full_name) != norm:
                status = "COMMITTEE_NAME_VARIANT_LIKELY_MATCHED_IN_HR"
            report.committee_crosscheck.append(
                CommitteeCrosscheckRow(
                    committee_source_name=person.source_name,
                    normalized_name=norm,
                    status=status,
                    hr_full_name=hr_entry.full_name,
                    hr_email=hr_entry.email,
                    reason="Committee PDF name appears in HR roster",
                )
            )
            report.summary.committee_pdf_missing_found_in_hr += 1
        else:
            report.committee_crosscheck.append(
                CommitteeCrosscheckRow(
                    committee_source_name=person.source_name,
                    normalized_name=norm,
                    status="COMMITTEE_PDF_MISSING_NOT_IN_HR",
                    reason="Committee PDF missing person not found in HR roster",
                )
            )
            report.summary.committee_pdf_missing_still_missing += 1


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def export_hr_reconciliation_csvs(
    report: HRReconciliationReport,
    parse_result: HRRosterParseResult,
    export_dir: Path | None = None,
) -> dict[str, str]:
    target_dir = export_dir or default_export_dir()
    paths: dict[str, str] = {}

    matched_fields = [
        "hr_full_name",
        "hr_email",
        "hr_unit",
        "profile_id",
        "db_name",
        "db_email",
        "db_unit",
        "db_role",
    ]
    _write_csv(
        target_dir / EXPORT_FILES["matched"],
        matched_fields,
        [
            {
                "hr_full_name": row.hr_full_name,
                "hr_email": row.hr_email,
                "hr_unit": row.hr_unit,
                "profile_id": row.profile_id or "",
                "db_name": row.db_name,
                "db_email": row.db_email,
                "db_unit": row.db_unit,
                "db_role": row.db_role,
            }
            for row in report.hr_in_db_matched
        ],
    )
    paths["matched"] = str(target_dir / EXPORT_FILES["matched"])

    missing_fields = ["hr_full_name", "hr_email", "hr_unit", "hr_branch", "hr_department", "hr_is_hod", "hr_is_hou", "reason"]
    _write_csv(
        target_dir / EXPORT_FILES["hr_missing"],
        missing_fields,
        [
            {
                "hr_full_name": row.hr_full_name,
                "hr_email": row.hr_email,
                "hr_unit": row.hr_unit,
                "hr_branch": row.hr_branch,
                "hr_department": row.hr_department,
                "hr_is_hod": row.hr_is_hod,
                "hr_is_hou": row.hr_is_hou,
                "reason": row.reason,
            }
            for row in report.hr_missing_in_db
        ],
    )
    paths["hr_missing"] = str(target_dir / EXPORT_FILES["hr_missing"])

    db_missing_fields = ["profile_id", "db_name", "db_email", "db_unit", "db_branch", "db_department", "db_role", "reason"]
    _write_csv(
        target_dir / EXPORT_FILES["db_missing"],
        db_missing_fields,
        [
            {
                "profile_id": row.profile_id or "",
                "db_name": row.db_name,
                "db_email": row.db_email,
                "db_unit": row.db_unit,
                "db_branch": row.db_branch,
                "db_department": row.db_department,
                "db_role": row.db_role,
                "reason": row.reason,
            }
            for row in report.db_missing_in_hr
        ],
    )
    paths["db_missing"] = str(target_dir / EXPORT_FILES["db_missing"])

    mismatch_fields = [
        "section",
        "hr_full_name",
        "hr_email",
        "profile_id",
        "db_name",
        "db_email",
        "reason",
    ]
    _write_csv(
        target_dir / EXPORT_FILES["email_name_mismatches"],
        mismatch_fields,
        [
            {
                "section": row.section,
                "hr_full_name": row.hr_full_name,
                "hr_email": row.hr_email,
                "profile_id": row.profile_id or "",
                "db_name": row.db_name,
                "db_email": row.db_email,
                "reason": row.reason,
            }
            for row in report.email_mismatch + report.name_mismatch
        ],
    )
    paths["email_name_mismatches"] = str(target_dir / EXPORT_FILES["email_name_mismatches"])

    scope_role_fields = [
        "section",
        "hr_full_name",
        "hr_email",
        "hr_unit",
        "hr_is_hod",
        "hr_is_hou",
        "profile_id",
        "db_name",
        "db_email",
        "db_unit",
        "db_branch",
        "db_department",
        "db_role",
        "reason",
    ]
    _write_csv(
        target_dir / EXPORT_FILES["scope_role_mismatches"],
        scope_role_fields,
        [
            {
                "section": row.section,
                "hr_full_name": row.hr_full_name,
                "hr_email": row.hr_email,
                "hr_unit": row.hr_unit,
                "hr_is_hod": row.hr_is_hod,
                "hr_is_hou": row.hr_is_hou,
                "profile_id": row.profile_id or "",
                "db_name": row.db_name,
                "db_email": row.db_email,
                "db_unit": row.db_unit,
                "db_branch": row.db_branch,
                "db_department": row.db_department,
                "db_role": row.db_role,
                "reason": row.reason,
            }
            for row in report.scope_mismatch + report.role_or_title_mismatch
        ],
    )
    paths["scope_role_mismatches"] = str(target_dir / EXPORT_FILES["scope_role_mismatches"])

    intake_fields = [
        "full_name",
        "email",
        "branch",
        "department",
        "unit",
        "current_db_name",
        "current_db_email",
        "designation",
        "office_number",
        "extension",
        "employee_id",
        "current_role",
        "is_hod",
        "is_hou",
        "notes",
        "confirmed_by",
        "confirmation_date",
    ]
    matched_by_email = {row.hr_email: row for row in report.hr_in_db_matched}
    intake_rows = []
    for entry in parse_result.entries:
        if not (entry.is_hod or entry.is_hou):
            continue
        matched = matched_by_email.get(entry.email)
        profile = None
        if matched and matched.profile_id:
            profile = StaffProfile.objects.filter(pk=matched.profile_id).first()
        intake_rows.append(
            {
                "full_name": entry.full_name,
                "email": entry.email,
                "branch": entry.branch,
                "department": entry.department,
                "unit": entry.unit,
                "current_db_name": profile.name if profile else "",
                "current_db_email": profile.email if profile else "",
                "designation": profile.designation if profile else "",
                "office_number": profile.office if profile else "",
                "extension": profile.extension if profile else "",
                "employee_id": "",
                "current_role": get_effective_role_key(profile.user) if profile else "",
                "is_hod": entry.is_hod,
                "is_hou": entry.is_hou,
                "notes": "",
                "confirmed_by": "",
                "confirmation_date": "",
            }
        )
    _write_csv(target_dir / EXPORT_FILES["unit_head_intake"], intake_fields, intake_rows)
    paths["unit_head_intake"] = str(target_dir / EXPORT_FILES["unit_head_intake"])

    committee_fields = [
        "committee_source_name",
        "normalized_name",
        "status",
        "hr_full_name",
        "hr_email",
        "profile_id",
        "profile_name",
        "reason",
    ]
    _write_csv(
        target_dir / EXPORT_FILES["committee_crosscheck"],
        committee_fields,
        [
            {
                "committee_source_name": row.committee_source_name,
                "normalized_name": row.normalized_name,
                "status": row.status,
                "hr_full_name": row.hr_full_name,
                "hr_email": row.hr_email,
                "profile_id": row.profile_id or "",
                "profile_name": row.profile_name,
                "reason": row.reason,
            }
            for row in report.committee_crosscheck
        ],
    )
    paths["committee_crosscheck"] = str(target_dir / EXPORT_FILES["committee_crosscheck"])

    report.export_paths = paths
    return paths


def format_hr_reconciliation_report(report: HRReconciliationReport) -> str:
    summary = report.summary
    lines = [
        "HR roster reconciliation (dry-run)",
        "",
        "## SUMMARY",
        f"HR rows read={summary.hr_rows_read}",
        f"HR rows without valid email={summary.hr_rows_without_valid_email}",
        f"matched in DB={summary.matched_in_db}",
        f"HR missing in DB={summary.hr_missing_in_db}",
        f"DB missing in HR={summary.db_missing_in_hr}",
        f"email mismatch={summary.email_mismatch}",
        f"name mismatch={summary.name_mismatch}",
        f"scope mismatch={summary.scope_mismatch}",
        f"HoD/HoU mismatch={summary.role_or_title_mismatch}",
        f"no linked user={summary.no_linked_user}",
        f"optional details missing={summary.optional_details_missing}",
        f"committee PDF missing found via HR={summary.committee_pdf_missing_found_in_hr}",
        f"committee PDF missing still missing={summary.committee_pdf_missing_still_missing}",
        f"accepted email variants={summary.accepted_email_variants}",
        "",
    ]
    sections = [
        ("HR_IN_DB_MATCHED", report.hr_in_db_matched),
        ("ACCEPTED_EMAIL_VARIANTS", report.accepted_email_variants),
        ("HR_MISSING_IN_DB", report.hr_missing_in_db),
        ("DB_MISSING_IN_HR", report.db_missing_in_hr),
        ("EMAIL_MISMATCH", report.email_mismatch),
        ("NAME_MISMATCH", report.name_mismatch),
        ("SCOPE_MISMATCH", report.scope_mismatch),
        ("ROLE_OR_TITLE_MISMATCH", report.role_or_title_mismatch),
        ("NO_LINKED_USER", report.no_linked_user),
        ("OPTIONAL_PROFILE_DETAILS_MISSING", report.optional_profile_details_missing),
    ]
    for title, rows in sections:
        lines.append(f"## {title} ({len(rows)})")
        if not rows:
            lines.append("(none)")
        for row in rows[:50]:
            detail = f"- {row.hr_full_name or row.db_name}"
            if row.hr_email or row.db_email:
                detail += f" | {row.hr_email or row.db_email}"
            if row.reason:
                detail += f" | {row.reason}"
            lines.append(detail)
        if len(rows) > 50:
            lines.append(f"... and {len(rows) - 50} more")
        lines.append("")

    lines.append(f"## COMMITTEE_CROSSCHECK ({len(report.committee_crosscheck)})")
    if not report.committee_crosscheck:
        lines.append("(none)")
    else:
        for row in report.committee_crosscheck[:50]:
            lines.append(f"- {row.committee_source_name} → {row.status} | {row.reason}")
    return "\n".join(lines)
