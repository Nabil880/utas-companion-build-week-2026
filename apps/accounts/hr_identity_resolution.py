"""Reviewed HR identity resolutions (CR-2C)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction

from apps.accounts.hr_missing_staff_import import (
    HRMissingCSVRow,
    _apply_scope,
    create_hr_staff_profile_from_row,
    existing_staff_by_email,
)
from apps.accounts.hr_roster import clean_email, clean_person_name, is_valid_email
from apps.accounts.models import StaffProfile

User = get_user_model()

DEFAULT_RESOLUTION_CSV = "apps/accounts/data/hr_identity_resolution_review.csv"
FALLBACK_RESOLUTION_CSV = "tmp/hr_identity_resolution_review.csv"

ACTION_ACCEPTED_VARIANT = "ACCEPTED_VARIANT"
ACTION_KEEP_DB_EMAIL = "KEEP_DB_EMAIL"
ACTION_CREATE_SEPARATE_PROFILE = "CREATE_SEPARATE_PROFILE"
ACTION_SKIP = "SKIP"

ACCEPTED_VARIANT_ACTIONS = {ACTION_ACCEPTED_VARIANT, ACTION_KEEP_DB_EMAIL}

REQUIRED_COLUMNS = (
    "hr_email",
    "hr_full_name",
    "db_email",
    "action",
)


@dataclass
class IdentityResolutionRow:
    hr_email: str
    hr_full_name: str
    db_email: str
    action: str
    hr_unit: str = ""
    hr_branch: str = ""
    hr_department: str = ""
    hr_is_hod: bool = False
    hr_is_hou: bool = False
    notes: str = ""
    source_line: int = 0


@dataclass
class ResolutionOutcome:
    status: str
    hr_email: str
    hr_full_name: str = ""
    db_email: str = ""
    action: str = ""
    profile_id: int | None = None
    user_id: int | None = None
    reason: str = ""
    source_line: int = 0


@dataclass
class ResolutionSummary:
    rows_read: int = 0
    accepted_variants: int = 0
    separate_profiles_created: int = 0
    skipped: int = 0
    conflicts: int = 0
    already_applied: int = 0
    failed: int = 0


@dataclass
class ResolutionReport:
    summary: ResolutionSummary = field(default_factory=ResolutionSummary)
    outcomes: list[ResolutionOutcome] = field(default_factory=list)


def default_resolution_csv_path(custom_path: str | Path | None = None) -> Path:
    if custom_path:
        path = Path(custom_path)
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        return path
    configured = getattr(settings, "HR_IDENTITY_RESOLUTION_CSV", "") or ""
    if configured:
        path = Path(configured)
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        return path
    tmp_path = Path(settings.BASE_DIR) / FALLBACK_RESOLUTION_CSV
    if tmp_path.exists():
        return tmp_path
    return Path(settings.BASE_DIR) / DEFAULT_RESOLUTION_CSV


def _parse_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().casefold()
    return text in {"true", "1", "yes"}


def _normalize_action(raw: str) -> str:
    text = (raw or "").strip().upper().replace(" ", "_")
    if text in {"KEEP_DB_EMAIL", "KEEP_DB", "ACCEPTED_VARIANT", "ACCEPTED_EMAIL_VARIANT"}:
        return ACTION_ACCEPTED_VARIANT
    if text in {"CREATE_SEPARATE_PROFILE", "CREATE_PROFILE", "CREATE"}:
        return ACTION_CREATE_SEPARATE_PROFILE
    if text == "SKIP":
        return ACTION_SKIP
    return text


def load_identity_resolution_csv(path: Path) -> list[IdentityResolutionRow]:
    if not path.exists():
        raise FileNotFoundError(f"Identity resolution CSV not found: {path}")

    rows: list[IdentityResolutionRow] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("CSV has no header row")
        missing_cols = [col for col in REQUIRED_COLUMNS if col not in reader.fieldnames]
        if missing_cols:
            raise ValueError(f"CSV missing required columns: {', '.join(missing_cols)}")

        for line_number, raw in enumerate(reader, start=2):
            rows.append(
                IdentityResolutionRow(
                    hr_email=clean_email(raw.get("hr_email", "")),
                    hr_full_name=clean_person_name(raw.get("hr_full_name", "")),
                    db_email=clean_email(raw.get("db_email", "")),
                    action=_normalize_action(raw.get("action", "")),
                    hr_unit=(raw.get("hr_unit") or "").strip(),
                    hr_branch=(raw.get("hr_branch") or "").strip(),
                    hr_department=(raw.get("hr_department") or "").strip(),
                    hr_is_hod=_parse_bool(raw.get("hr_is_hod")),
                    hr_is_hou=_parse_bool(raw.get("hr_is_hou")),
                    notes=(raw.get("notes") or "").strip(),
                    source_line=line_number,
                )
            )
    return rows


def load_accepted_variant_map(path: Path | None = None) -> dict[str, IdentityResolutionRow]:
    csv_path = path or default_resolution_csv_path()
    if not csv_path.exists():
        return {}
    try:
        rows = load_identity_resolution_csv(csv_path)
    except (FileNotFoundError, ValueError):
        return {}
    accepted: dict[str, IdentityResolutionRow] = {}
    for row in rows:
        if row.action in ACCEPTED_VARIANT_ACTIONS and row.hr_email:
            accepted[row.hr_email] = row
    return accepted


def format_resolution_report(report: ResolutionReport) -> str:
    summary = report.summary
    lines = [
        "HR identity resolution",
        "",
        f"rows read={summary.rows_read}",
        f"accepted variants={summary.accepted_variants}",
        f"separate profiles created={summary.separate_profiles_created}",
        f"skipped={summary.skipped}",
        f"conflicts={summary.conflicts}",
        f"already applied={summary.already_applied}",
        f"failed={summary.failed}",
        "",
    ]
    grouped: dict[str, list[ResolutionOutcome]] = {}
    for outcome in report.outcomes:
        grouped.setdefault(outcome.status, []).append(outcome)

    for status in (
        "accepted_variant",
        "separate_profile_created",
        "already_applied",
        "skipped",
        "conflict",
        "failed",
    ):
        rows = grouped.get(status, [])
        lines.append(f"## {status.upper()} ({len(rows)})")
        if not rows:
            lines.append("(none)")
        else:
            for row in rows[:50]:
                detail = f"- {row.hr_full_name or row.hr_email} | HR {row.hr_email}"
                if row.db_email:
                    detail += f" | DB {row.db_email}"
                if row.reason:
                    detail += f" | {row.reason}"
                lines.append(detail)
            if len(rows) > 50:
                lines.append(f"... and {len(rows) - 50} more")
        lines.append("")
    return "\n".join(lines)


def _resolution_to_hr_row(resolution: IdentityResolutionRow) -> HRMissingCSVRow:
    return HRMissingCSVRow(
        hr_full_name=resolution.hr_full_name,
        hr_email=resolution.hr_email,
        hr_unit=resolution.hr_unit,
        hr_branch=resolution.hr_branch,
        hr_department=resolution.hr_department,
        hr_is_hod=resolution.hr_is_hod,
        hr_is_hou=resolution.hr_is_hou,
        source_line=resolution.source_line,
    )


def _profile_id_for(entity) -> int | None:
    if isinstance(entity, StaffProfile):
        return entity.pk
    return None


def _user_id_for(entity) -> int | None:
    if isinstance(entity, StaffProfile):
        return entity.user_id
    if isinstance(entity, User):
        return entity.pk
    return None


def run_identity_resolutions(*, csv_path: Path, apply: bool = False) -> ResolutionReport:
    report = ResolutionReport()
    summary = report.summary
    rows = load_identity_resolution_csv(csv_path)
    summary.rows_read = len(rows)

    for resolution in rows:
        if resolution.action == ACTION_SKIP:
            report.outcomes.append(
                ResolutionOutcome(
                    status="skipped",
                    hr_email=resolution.hr_email,
                    hr_full_name=resolution.hr_full_name,
                    db_email=resolution.db_email,
                    action=resolution.action,
                    reason=resolution.notes or "Skipped by review CSV",
                    source_line=resolution.source_line,
                )
            )
            summary.skipped += 1
            continue

        if resolution.action in ACCEPTED_VARIANT_ACTIONS:
            if not resolution.db_email:
                report.outcomes.append(
                    ResolutionOutcome(
                        status="conflict",
                        hr_email=resolution.hr_email,
                        hr_full_name=resolution.hr_full_name,
                        db_email=resolution.db_email,
                        action=resolution.action,
                        reason="ACCEPTED_VARIANT requires db_email",
                        source_line=resolution.source_line,
                    )
                )
                summary.conflicts += 1
                continue

            db_entity = existing_staff_by_email(resolution.db_email)
            if db_entity is None:
                report.outcomes.append(
                    ResolutionOutcome(
                        status="conflict",
                        hr_email=resolution.hr_email,
                        hr_full_name=resolution.hr_full_name,
                        db_email=resolution.db_email,
                        action=resolution.action,
                        reason="DB profile not found for accepted variant",
                        source_line=resolution.source_line,
                    )
                )
                summary.conflicts += 1
                continue

            hr_entity = existing_staff_by_email(resolution.hr_email)
            if hr_entity is not None:
                report.outcomes.append(
                    ResolutionOutcome(
                        status="already_applied",
                        hr_email=resolution.hr_email,
                        hr_full_name=resolution.hr_full_name,
                        db_email=resolution.db_email,
                        action=resolution.action,
                        profile_id=_profile_id_for(hr_entity) or _profile_id_for(db_entity),
                        user_id=_user_id_for(hr_entity) or _user_id_for(db_entity),
                        reason="HR email profile already exists; accepted variant unchanged",
                        source_line=resolution.source_line,
                    )
                )
                summary.already_applied += 1
                continue

            report.outcomes.append(
                ResolutionOutcome(
                    status="accepted_variant",
                    hr_email=resolution.hr_email,
                    hr_full_name=resolution.hr_full_name,
                    db_email=resolution.db_email,
                    action=resolution.action,
                    profile_id=_profile_id_for(db_entity),
                    user_id=_user_id_for(db_entity),
                    reason="Reviewed HR/DB email variant; no DB mutation",
                    source_line=resolution.source_line,
                )
            )
            summary.accepted_variants += 1
            continue

        if resolution.action == ACTION_CREATE_SEPARATE_PROFILE:
            if not is_valid_email(resolution.hr_email):
                report.outcomes.append(
                    ResolutionOutcome(
                        status="conflict",
                        hr_email=resolution.hr_email,
                        hr_full_name=resolution.hr_full_name,
                        db_email=resolution.db_email,
                        action=resolution.action,
                        reason="Invalid HR email",
                        source_line=resolution.source_line,
                    )
                )
                summary.conflicts += 1
                continue

            existing_hr = existing_staff_by_email(resolution.hr_email)
            if existing_hr is not None:
                report.outcomes.append(
                    ResolutionOutcome(
                        status="already_applied",
                        hr_email=resolution.hr_email,
                        hr_full_name=resolution.hr_full_name,
                        db_email=resolution.db_email,
                        action=resolution.action,
                        profile_id=_profile_id_for(existing_hr),
                        user_id=_user_id_for(existing_hr),
                        reason="User/StaffProfile already exists for HR email",
                        source_line=resolution.source_line,
                    )
                )
                summary.already_applied += 1
                continue

            hr_row = _resolution_to_hr_row(resolution)
            scoped = _apply_scope(hr_row)
            if not scoped:
                report.outcomes.append(
                    ResolutionOutcome(
                        status="conflict",
                        hr_email=resolution.hr_email,
                        hr_full_name=resolution.hr_full_name,
                        db_email=resolution.db_email,
                        action=resolution.action,
                        reason="Branch, department, or unit could not be mapped",
                        source_line=resolution.source_line,
                    )
                )
                summary.conflicts += 1
                continue

            username = resolution.hr_email.split("@", 1)[0].strip()
            if username and User.objects.filter(username__iexact=username).exclude(
                email__iexact=resolution.hr_email
            ).exists():
                report.outcomes.append(
                    ResolutionOutcome(
                        status="conflict",
                        hr_email=resolution.hr_email,
                        hr_full_name=resolution.hr_full_name,
                        db_email=resolution.db_email,
                        action=resolution.action,
                        reason=f"Username {username!r} already taken",
                        source_line=resolution.source_line,
                    )
                )
                summary.conflicts += 1
                continue

            if not apply:
                report.outcomes.append(
                    ResolutionOutcome(
                        status="separate_profile_created",
                        hr_email=resolution.hr_email,
                        hr_full_name=resolution.hr_full_name,
                        db_email=resolution.db_email,
                        action=resolution.action,
                        reason="Would create separate User + StaffProfile (dry-run)",
                        source_line=resolution.source_line,
                    )
                )
                summary.separate_profiles_created += 1
                continue

            try:
                with transaction.atomic():
                    user, profile = create_hr_staff_profile_from_row(scoped, ignore_name_match=True)
                report.outcomes.append(
                    ResolutionOutcome(
                        status="separate_profile_created",
                        hr_email=resolution.hr_email,
                        hr_full_name=resolution.hr_full_name,
                        db_email=resolution.db_email,
                        action=resolution.action,
                        user_id=user.pk,
                        profile_id=profile.pk,
                        reason="Created separate User + StaffProfile",
                        source_line=resolution.source_line,
                    )
                )
                summary.separate_profiles_created += 1
            except Exception as exc:
                report.outcomes.append(
                    ResolutionOutcome(
                        status="failed",
                        hr_email=resolution.hr_email,
                        hr_full_name=resolution.hr_full_name,
                        db_email=resolution.db_email,
                        action=resolution.action,
                        reason=str(exc),
                        source_line=resolution.source_line,
                    )
                )
                summary.failed += 1
            continue

        report.outcomes.append(
            ResolutionOutcome(
                status="conflict",
                hr_email=resolution.hr_email,
                hr_full_name=resolution.hr_full_name,
                db_email=resolution.db_email,
                action=resolution.action,
                reason=f"Unknown action: {resolution.action}",
                source_line=resolution.source_line,
            )
        )
        summary.conflicts += 1

    return report
