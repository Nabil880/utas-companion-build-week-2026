"""Import missing Engineering staff from HR reconciliation CSV (CR-2B)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction

from apps.accounts.hr_roster import (
    clean_email,
    clean_person_name,
    engineering_department_aliases,
    is_valid_email,
    normalize_person_name,
)
from apps.accounts.models import Role, StaffProfile
from apps.accounts.staff_org import (
    CANONICAL_ENGINEERING_DEPT,
    DEPARTMENT_ALIASES,
    UNIT_ALIASES,
    UNIT_CODES_FOR_SPECIALIZATION_LOOKUP,
    UNITS_BY_DEPARTMENT,
)
from apps.accounts.utas_branches import UtasBranch, branch_from_config_value
from apps.final_year_projects.org import units_equivalent

User = get_user_model()

DEFAULT_IMPORT_CSV = "tmp/hr_missing_in_db.csv"

REQUIRED_COLUMNS = (
    "hr_full_name",
    "hr_email",
    "hr_unit",
    "hr_branch",
    "hr_department",
    "hr_is_hod",
    "hr_is_hou",
)


@dataclass
class HRMissingCSVRow:
    hr_full_name: str
    hr_email: str
    hr_unit: str
    hr_branch: str
    hr_department: str
    hr_is_hod: bool
    hr_is_hou: bool
    source_line: int = 0
    canonical_branch: str = ""
    canonical_department: str = ""
    canonical_unit: str = ""


@dataclass
class ImportRowOutcome:
    status: str
    email: str
    full_name: str = ""
    user_id: int | None = None
    profile_id: int | None = None
    reason: str = ""
    source_line: int = 0


@dataclass
class ImportSummary:
    rows_read: int = 0
    unique_emails: int = 0
    created: int = 0
    already_exists: int = 0
    duplicate_rows_skipped: int = 0
    duplicate_conflicts: int = 0
    needs_review_name_match: int = 0
    invalid_email: int = 0
    scope_error: int = 0
    failed: int = 0


@dataclass
class ImportReport:
    summary: ImportSummary = field(default_factory=ImportSummary)
    outcomes: list[ImportRowOutcome] = field(default_factory=list)


def default_import_csv_path(custom_path: str | Path | None = None) -> Path:
    if custom_path:
        path = Path(custom_path)
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        return path
    configured = getattr(settings, "HR_MISSING_IMPORT_CSV", "") or ""
    if configured:
        path = Path(configured)
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        return path
    return Path(settings.BASE_DIR) / DEFAULT_IMPORT_CSV


def _parse_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().casefold()
    return text in {"true", "1", "yes"}


def _row_signature(row: HRMissingCSVRow) -> tuple:
    return (
        clean_person_name(row.hr_full_name).casefold(),
        (row.hr_unit or "").strip().casefold(),
        (row.hr_department or "").strip().casefold(),
        (row.hr_branch or "").strip().casefold(),
        row.hr_is_hod,
        row.hr_is_hou,
    )


def resolve_hr_department(raw: str) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    canonical = DEPARTMENT_ALIASES.get(text, text)
    if canonical == CANONICAL_ENGINEERING_DEPT or canonical in engineering_department_aliases():
        return CANONICAL_ENGINEERING_DEPT
    return None


def resolve_hr_unit(raw: str) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    mapped = UNIT_ALIASES.get(text, text)
    mapped = UNIT_CODES_FOR_SPECIALIZATION_LOOKUP.get(mapped, mapped)
    allowed = set(UNITS_BY_DEPARTMENT.get(CANONICAL_ENGINEERING_DEPT, []))
    if mapped in allowed:
        return mapped
    return None


def resolve_hr_branch(raw: str) -> str | None:
    return branch_from_config_value(raw)


def load_hr_missing_csv(path: Path) -> list[HRMissingCSVRow]:
    if not path.exists():
        raise FileNotFoundError(f"HR missing-in-DB CSV not found: {path}")

    rows: list[HRMissingCSVRow] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("CSV has no header row")
        missing_cols = [col for col in REQUIRED_COLUMNS if col not in reader.fieldnames]
        if missing_cols:
            raise ValueError(f"CSV missing required columns: {', '.join(missing_cols)}")

        for line_number, raw in enumerate(reader, start=2):
            rows.append(
                HRMissingCSVRow(
                    hr_full_name=clean_person_name(raw.get("hr_full_name", "")),
                    hr_email=clean_email(raw.get("hr_email", "")),
                    hr_unit=(raw.get("hr_unit") or "").strip(),
                    hr_branch=(raw.get("hr_branch") or "").strip(),
                    hr_department=(raw.get("hr_department") or "").strip(),
                    hr_is_hod=_parse_bool(raw.get("hr_is_hod")),
                    hr_is_hou=_parse_bool(raw.get("hr_is_hou")),
                    source_line=line_number,
                )
            )
    return rows


def deduplicate_rows(rows: list[HRMissingCSVRow]) -> tuple[list[HRMissingCSVRow], list[ImportRowOutcome]]:
    grouped: dict[str, list[HRMissingCSVRow]] = {}
    for row in rows:
        grouped.setdefault(row.hr_email, []).append(row)

    unique_rows: list[HRMissingCSVRow] = []
    skip_outcomes: list[ImportRowOutcome] = []

    for email, group in grouped.items():
        if len(group) == 1:
            unique_rows.append(group[0])
            continue

        signatures = {_row_signature(item) for item in group}
        if len(signatures) == 1:
            unique_rows.append(group[0])
            for duplicate in group[1:]:
                skip_outcomes.append(
                    ImportRowOutcome(
                        status="duplicate_rows_skipped",
                        email=email,
                        full_name=duplicate.hr_full_name,
                        reason="Duplicate identical email row skipped",
                        source_line=duplicate.source_line,
                    )
                )
            continue

        skip_outcomes.append(
            ImportRowOutcome(
                status="duplicate_rows_skipped",
                email=email,
                full_name=group[0].hr_full_name,
                reason="Conflicting duplicate email rows; no import for this email",
                source_line=group[0].source_line,
            )
        )
        for duplicate in group[1:]:
            skip_outcomes.append(
                ImportRowOutcome(
                    status="duplicate_rows_skipped",
                    email=email,
                    full_name=duplicate.hr_full_name,
                    reason="Conflicting duplicate email row",
                    source_line=duplicate.source_line,
                )
            )

    return unique_rows, skip_outcomes


def _apply_scope(row: HRMissingCSVRow) -> HRMissingCSVRow | None:
    branch = resolve_hr_branch(row.hr_branch)
    department = resolve_hr_department(row.hr_department)
    unit = resolve_hr_unit(row.hr_unit)
    if not branch or branch != UtasBranch.MUSCAT:
        return None
    if not department:
        return None
    if not unit:
        return None
    row.canonical_branch = branch
    row.canonical_department = department
    row.canonical_unit = unit
    return row


def existing_staff_by_email(email: str) -> StaffProfile | User | None:
    profile = StaffProfile.objects.filter(email__iexact=email).select_related("user").first()
    if profile:
        return profile
    user = User.objects.filter(email__iexact=email).first()
    if user:
        return user
    local = email.split("@", 1)[0].strip()
    if local:
        user = User.objects.filter(username__iexact=local).first()
        if user:
            return user
        profile = StaffProfile.objects.filter(user__username__iexact=local).select_related("user").first()
        if profile:
            return profile
    return None


def _name_match_needs_review(row: HRMissingCSVRow) -> StaffProfile | None:
    norm = normalize_person_name(row.hr_full_name)
    if not norm:
        return None
    unit = row.canonical_unit
    branch = row.canonical_branch
    for profile in StaffProfile.objects.select_related("user").all():
        if normalize_person_name(profile.name) != norm:
            continue
        profile_branch = branch_from_config_value(profile.branch) or (profile.branch or "").strip()
        if profile_branch and profile_branch != branch:
            continue
        profile_unit = resolve_hr_unit(profile.unit or "") or (profile.unit or "").strip()
        if unit and profile_unit and not units_equivalent(unit, profile_unit):
            continue
        profile_email = clean_email(profile.email or profile.user.email if profile.user else "")
        if profile_email and profile_email != row.hr_email:
            return profile
    return None


def role_for_hr_row(row: HRMissingCSVRow) -> Role | None:
    if row.hr_is_hod:
        key = "HOD"
    elif row.hr_is_hou:
        key = "HOU"
    else:
        key = "LECTURER"
    return Role.objects.filter(key=key).first()


def create_hr_staff_profile_from_row(
    row: HRMissingCSVRow,
    *,
    ignore_name_match: bool = False,
) -> tuple[User, StaffProfile]:
    """Create User + StaffProfile for a scoped HR row (CR-2B/2C)."""
    if not ignore_name_match:
        review_profile = _name_match_needs_review(row)
        if review_profile is not None:
            raise ValueError(
                f"Normalized name match with different email ({review_profile.email}); "
                "use ignore_name_match=True when reviewed as separate person"
            )
    return _create_user_and_profile(row)


def _create_user_and_profile(row: HRMissingCSVRow) -> tuple[User, StaffProfile]:
    email = row.hr_email
    username = email.split("@", 1)[0].strip()
    name = row.hr_full_name
    parts = name.split(None, 1)
    first_name = parts[0] if parts else ""
    last_name = parts[1] if len(parts) > 1 else ""

    user = User(
        username=username,
        email=email,
        first_name=first_name,
        last_name=last_name,
        is_active=True,
    )
    user.set_unusable_password()
    user.save()

    profile = StaffProfile.objects.create(
        user=user,
        name=name,
        email=email,
        branch=row.canonical_branch,
        department=row.canonical_department,
        unit=row.canonical_unit,
        designation="",
        office="",
        extension="",
        specialization="",
        role=role_for_hr_row(row),
        initial_code="",
    )
    return user, profile


def run_hr_missing_staff_import(
    *,
    csv_path: Path,
    apply: bool = False,
) -> ImportReport:
    report = ImportReport()
    summary = report.summary

    raw_rows = load_hr_missing_csv(csv_path)
    summary.rows_read = len(raw_rows)

    unique_rows, duplicate_outcomes = deduplicate_rows(raw_rows)
    report.outcomes.extend(duplicate_outcomes)
    for outcome in duplicate_outcomes:
        if "Conflicting duplicate" in outcome.reason:
            summary.duplicate_conflicts += 1
        else:
            summary.duplicate_rows_skipped += 1

    emails_seen: set[str] = set()
    rows_to_process: list[HRMissingCSVRow] = []
    for row in unique_rows:
        if row.hr_email in emails_seen:
            continue
        if any(
            outcome.email == row.hr_email and "Conflicting duplicate" in outcome.reason
            for outcome in duplicate_outcomes
        ):
            continue
        emails_seen.add(row.hr_email)
        rows_to_process.append(row)

    summary.unique_emails = len(rows_to_process)

    for row in rows_to_process:
        if not is_valid_email(row.hr_email):
            report.outcomes.append(
                ImportRowOutcome(
                    status="invalid_email",
                    email=row.hr_email,
                    full_name=row.hr_full_name,
                    reason="Invalid or missing email",
                    source_line=row.source_line,
                )
            )
            summary.invalid_email += 1
            continue

        scoped = _apply_scope(row)
        if not scoped:
            report.outcomes.append(
                ImportRowOutcome(
                    status="scope_error",
                    email=row.hr_email,
                    full_name=row.hr_full_name,
                    reason="Branch, department, or unit could not be mapped to canonical values",
                    source_line=row.source_line,
                )
            )
            summary.scope_error += 1
            continue

        existing = existing_staff_by_email(row.hr_email)
        if existing is not None:
            profile_id = existing.pk if isinstance(existing, StaffProfile) else None
            user_id = existing.pk if isinstance(existing, User) else getattr(existing, "user_id", None)
            if isinstance(existing, StaffProfile) and existing.user_id:
                user_id = existing.user_id
            report.outcomes.append(
                ImportRowOutcome(
                    status="already_exists",
                    email=row.hr_email,
                    full_name=row.hr_full_name,
                    user_id=user_id,
                    profile_id=profile_id,
                    reason="User or StaffProfile already exists for this email",
                    source_line=row.source_line,
                )
            )
            summary.already_exists += 1
            continue

        username = row.hr_email.split("@", 1)[0].strip()
        if username and User.objects.filter(username__iexact=username).exclude(email__iexact=row.hr_email).exists():
            report.outcomes.append(
                ImportRowOutcome(
                    status="already_exists",
                    email=row.hr_email,
                    full_name=row.hr_full_name,
                    reason=f"Username {username!r} already taken by a different email",
                    source_line=row.source_line,
                )
            )
            summary.already_exists += 1
            continue

        review_profile = _name_match_needs_review(scoped)
        if review_profile is not None:
            report.outcomes.append(
                ImportRowOutcome(
                    status="needs_review_name_match",
                    email=row.hr_email,
                    full_name=row.hr_full_name,
                    profile_id=review_profile.pk,
                    reason=(
                        f"Normalized name match in same branch/unit with different email "
                        f"({review_profile.email})"
                    ),
                    source_line=row.source_line,
                )
            )
            summary.needs_review_name_match += 1
            continue

        if not apply:
            report.outcomes.append(
                ImportRowOutcome(
                    status="created",
                    email=row.hr_email,
                    full_name=row.hr_full_name,
                    reason="Would create User + StaffProfile (dry-run)",
                    source_line=row.source_line,
                )
            )
            summary.created += 1
            continue

        try:
            with transaction.atomic():
                user, profile = _create_user_and_profile(scoped)
            report.outcomes.append(
                ImportRowOutcome(
                    status="created",
                    email=row.hr_email,
                    full_name=row.hr_full_name,
                    user_id=user.pk,
                    profile_id=profile.pk,
                    reason="Created User + StaffProfile",
                    source_line=row.source_line,
                )
            )
            summary.created += 1
        except Exception as exc:
            report.outcomes.append(
                ImportRowOutcome(
                    status="failed",
                    email=row.hr_email,
                    full_name=row.hr_full_name,
                    reason=str(exc),
                    source_line=row.source_line,
                )
            )
            summary.failed += 1

    return report


def export_import_report_csv(report: ImportReport, path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["status", "email", "full_name", "user_id", "profile_id", "reason", "source_line"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for outcome in report.outcomes:
            writer.writerow(
                {
                    "status": outcome.status,
                    "email": outcome.email,
                    "full_name": outcome.full_name,
                    "user_id": outcome.user_id or "",
                    "profile_id": outcome.profile_id or "",
                    "reason": outcome.reason,
                    "source_line": outcome.source_line,
                }
            )
    return str(path)


def format_import_report(report: ImportReport) -> str:
    summary = report.summary
    lines = [
        "HR missing staff import",
        "",
        f"rows read={summary.rows_read}",
        f"unique emails={summary.unique_emails}",
        f"created={summary.created}",
        f"already exists={summary.already_exists}",
        f"duplicate rows skipped={summary.duplicate_rows_skipped}",
        f"duplicate conflicts={summary.duplicate_conflicts}",
        f"needs review name match={summary.needs_review_name_match}",
        f"invalid email={summary.invalid_email}",
        f"scope error={summary.scope_error}",
        f"failed={summary.failed}",
        "",
    ]
    grouped: dict[str, list[ImportRowOutcome]] = {}
    for outcome in report.outcomes:
        grouped.setdefault(outcome.status, []).append(outcome)

    for status in (
        "created",
        "already_exists",
        "duplicate_rows_skipped",
        "needs_review_name_match",
        "invalid_email",
        "scope_error",
        "failed",
    ):
        rows = grouped.get(status, [])
        lines.append(f"## {status.upper()} ({len(rows)})")
        if not rows:
            lines.append("(none)")
        else:
            for row in rows[:50]:
                detail = f"- {row.full_name or row.email} | {row.email}"
                if row.reason:
                    detail += f" | {row.reason}"
                if row.source_line:
                    detail += f" | line {row.source_line}"
                lines.append(detail)
            if len(rows) > 50:
                lines.append(f"... and {len(rows) - 50} more")
        lines.append("")
    return "\n".join(lines)
