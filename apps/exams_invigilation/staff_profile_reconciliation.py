"""Parse Teams-derived staff exports and reconcile/create StaffProfile records (INVIG-1Q)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction

from apps.accounts.committee_reconciliation import _profiles_for_name
from apps.accounts.hr_roster import clean_email, is_valid_email
from apps.accounts.models import Role, StaffProfile
from apps.accounts.staff_org import CANONICAL_ENGINEERING_DEPT, UNIT_ALIASES
from apps.accounts.utas_branches import branch_from_config_value
from apps.exams_invigilation.audit import log_invigilation

User = get_user_model()

SKIP_LINES = {
    "contact information",
    "show more contact information",
    "send a quick message",
    "•",
}

TEAMS_UNIT_ALIASES: dict[str, str] = {
    "civil & arch": "Civil & Architectural Engineering",
    "civil and arch": "Civil & Architectural Engineering",
    "civil & architectural engineering": "Civil & Architectural Engineering",
    "mechanical": "Mechanical & Chemical Engineering",
    "mechanical & chemical engineering": "Mechanical & Chemical Engineering",
    "electrical, electronics & computer engineering": "Electrical, Electronics & Computer Engineering",
    "electrical & electronics engineering": "Electrical, Electronics & Computer Engineering",
    "eece": "Electrical, Electronics & Computer Engineering",
    "mathematics": "Mathematics",
    "computer engineering": "Computer Engineering",
}

JOB_TITLE_HINTS = (
    "lecturer",
    "head of unit",
    "hou",
    "hod",
    "professor",
    "assistant",
    "technician",
    "coordinator",
)


@dataclass
class TeamsStaffEntry:
    full_name: str
    email: str = ""
    chat_id: str = ""
    job_title: str = ""
    department_path: str = ""
    department: str = ""
    unit: str = ""
    branch: str = ""
    mobile: str = ""
    work_phone: str = ""
    source_block: int = 0


@dataclass
class ReconciliationRowOutcome:
    status: str
    full_name: str
    email: str = ""
    chat_id: str = ""
    job_title: str = ""
    department: str = ""
    profile_id: int | None = None
    user_id: int | None = None
    profile_name: str = ""
    username: str = ""
    user_email: str = ""
    role_label: str = ""
    unit: str = ""
    branch: str = ""
    reason: str = ""
    action: str = ""
    source_block: int = 0


@dataclass
class ReconciliationSummary:
    total_entries_parsed: int = 0
    matched_by_email: int = 0
    matched_by_name: int = 0
    possible_duplicates: int = 0
    missing_user: int = 0
    missing_profile: int = 0
    missing_email: int = 0
    unit_inferred: int = 0
    safe_to_create: int = 0
    needs_manual_review: int = 0
    created: int = 0
    skipped_conflict: int = 0
    skipped_existing: int = 0


@dataclass
class ReconciliationReport:
    summary: ReconciliationSummary = field(default_factory=ReconciliationSummary)
    outcomes: list[ReconciliationRowOutcome] = field(default_factory=list)
    entries: list[TeamsStaffEntry] = field(default_factory=list)


def default_input_path(custom_path: str | Path | None = None) -> Path:
    if custom_path:
        path = Path(custom_path)
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        return path
    return Path(settings.BASE_DIR) / "staff_profile_reconciliation_input.txt"


def _is_noise_line(line: str) -> bool:
    text = (line or "").strip()
    if not text:
        return True
    lowered = text.casefold()
    if lowered in SKIP_LINES:
        return True
    if lowered.startswith("work hours:"):
        return True
    if "same time zone" in lowered or "your time zone" in lowered:
        return True
    if lowered.startswith("last seen"):
        return True
    if lowered.startswith("offline") or lowered.startswith("free on"):
        return True
    if re.match(r"^\d{1,2}:\d{2}\s*[ap]m", lowered):
        return True
    return False


def _looks_like_name(line: str) -> bool:
    text = (line or "").strip()
    if not text or _is_noise_line(text):
        return False
    lowered = text.casefold()
    if lowered in {"email", "chat", "mobile", "work phone", "work location", "company", "job title", "department"}:
        return False
    if lowered.startswith("engineering department"):
        return False
    if any(hint in lowered for hint in JOB_TITLE_HINTS) and len(text.split()) <= 4:
        return False
    return bool(re.search(r"[A-Za-z]", text))


def _extract_email(lines: list[str], start_index: int) -> tuple[str, str]:
    email = ""
    chat_id = ""
    i = start_index
    while i < len(lines):
        label = lines[i].strip().casefold()
        if label == "email" and i + 1 < len(lines):
            email = clean_email(lines[i + 1])
            i += 2
            continue
        if label == "chat" and i + 1 < len(lines):
            chat_id = clean_email(lines[i + 1])
            i += 2
            continue
        if label in {"work phone", "work location", "company", "job title", "department", "show more contact information"}:
            break
        if _looks_like_name(lines[i]) and i > start_index + 2:
            break
        i += 1
    return email, chat_id


def _infer_org_fields(department_path: str, company: str, work_location: str) -> tuple[str, str, str]:
    department = ""
    unit = ""
    branch = branch_from_config_value(company or work_location or "") or (company or work_location or "").strip()

    path = (department_path or "").strip()
    if "/" in path:
        left, right = path.split("/", 1)
        department = CANONICAL_ENGINEERING_DEPT if "engineering" in left.casefold() else left.strip()
        unit_key = right.strip().casefold()
        unit = TEAMS_UNIT_ALIASES.get(unit_key, "")
        if not unit:
            unit = UNIT_ALIASES.get(right.strip(), right.strip())
    elif path:
        if "engineering" in path.casefold():
            department = CANONICAL_ENGINEERING_DEPT
        else:
            department = path

    return department, unit, branch


def parse_teams_staff_export(text: str) -> list[TeamsStaffEntry]:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    entries: list[TeamsStaffEntry] = []
    block_number = 0
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.casefold() != "email":
            i += 1
            continue

        block_number += 1
        email, chat_id = _extract_email(lines, i)

        context: list[str] = []
        j = i - 1
        while j >= 0:
            prev = lines[j].strip()
            if not prev:
                if context:
                    break
                j -= 1
                continue
            if prev.casefold() == "contact information":
                j -= 1
                continue
            if _is_noise_line(prev):
                j -= 1
                continue
            context.insert(0, prev)
            if len(context) >= 8:
                break
            j -= 1

        full_name = ""
        job_title = ""
        department_path = ""
        company = ""
        work_location = ""
        mobile = ""
        work_phone = ""

        for ctx_line in context:
            lowered = ctx_line.casefold()
            if lowered.startswith("engineering department"):
                department_path = ctx_line.strip()
                continue
            if any(hint == lowered or hint in lowered for hint in JOB_TITLE_HINTS) and len(ctx_line.split()) <= 5:
                if not job_title:
                    job_title = ctx_line.strip()
                continue
            if _looks_like_name(ctx_line) and not full_name:
                full_name = ctx_line.strip()

        k = i
        while k < len(lines):
            label = lines[k].strip().casefold()
            if label == "mobile" and k + 1 < len(lines):
                mobile = lines[k + 1].strip()
                k += 2
                continue
            if label == "work phone" and k + 1 < len(lines):
                work_phone = lines[k + 1].strip()
                k += 2
                continue
            if label == "work location" and k + 1 < len(lines):
                work_location = lines[k + 1].strip()
                k += 2
                continue
            if label == "company" and k + 1 < len(lines):
                company = lines[k + 1].strip()
                k += 2
                continue
            if label == "department" and k + 1 < len(lines):
                department_path = lines[k + 1].strip()
                k += 2
                continue
            if label == "job title" and k + 1 < len(lines):
                job_title = job_title or lines[k + 1].strip()
                k += 2
                continue
            if label == "email" and k > i:
                break
            k += 1

        department, unit, branch = _infer_org_fields(department_path, company, work_location)
        if full_name or email or chat_id:
            entries.append(
                TeamsStaffEntry(
                    full_name=full_name,
                    email=email,
                    chat_id=chat_id,
                    job_title=job_title,
                    department_path=department_path,
                    department=department,
                    unit=unit,
                    branch=branch,
                    mobile=mobile,
                    work_phone=work_phone,
                    source_block=block_number,
                )
            )
        i += 1
    return entries


def _default_lecturer_role() -> Role:
    role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
    return role


def _command_audit_actor():
    return User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()


def _find_profile_by_email(email: str) -> StaffProfile | None:
    if not email:
        return None
    profile = StaffProfile.objects.filter(email__iexact=email).select_related("user").first()
    if profile:
        return profile
    user = User.objects.filter(email__iexact=email).first()
    if user:
        return StaffProfile.objects.filter(user=user).select_related("user").first()
    local = email.split("@", 1)[0].strip()
    if local:
        user = User.objects.filter(username__iexact=local).first()
        if user:
            return StaffProfile.objects.filter(user=user).select_related("user").first()
    return None


def _enrich_outcome_from_entry(outcome: ReconciliationRowOutcome, entry: TeamsStaffEntry) -> None:
    outcome.chat_id = entry.chat_id if entry.chat_id and entry.chat_id.casefold() != (entry.email or "").casefold() else ""
    outcome.job_title = entry.job_title
    outcome.department = entry.department or entry.department_path


def _enrich_outcome_from_profile(outcome: ReconciliationRowOutcome, profile: StaffProfile) -> None:
    outcome.profile_id = profile.pk
    outcome.profile_name = profile.name or ""
    outcome.unit = profile.unit or outcome.unit
    outcome.branch = profile.branch or outcome.branch
    outcome.department = profile.department or outcome.department
    outcome.role_label = profile.designation or (profile.role.name if profile.role_id else "")
    outcome.user_id = profile.user_id
    if profile.user_id:
        user = profile.user
        outcome.username = user.username or ""
        outcome.user_email = user.email or ""


def _classify_entry(entry: TeamsStaffEntry) -> ReconciliationRowOutcome:
    identifier = entry.email or entry.chat_id
    if not identifier:
        return ReconciliationRowOutcome(
            status="MISSING_EMAIL",
            full_name=entry.full_name,
            email="",
            unit=entry.unit,
            branch=entry.branch,
            reason="No email or chat identifier in Teams export block",
            source_block=entry.source_block,
        )

    if not is_valid_email(identifier):
        return ReconciliationRowOutcome(
            status="NEEDS_MANUAL_REVIEW",
            full_name=entry.full_name,
            email=identifier,
            unit=entry.unit,
            branch=entry.branch,
            reason="Identifier is not a valid email",
            source_block=entry.source_block,
        )

    by_email = _find_profile_by_email(identifier)
    if by_email:
        outcome = ReconciliationRowOutcome(
            status="MATCHED_BY_EMAIL",
            full_name=entry.full_name,
            email=identifier,
            unit=by_email.unit or entry.unit,
            branch=by_email.branch or entry.branch,
            reason="Existing StaffProfile matched by email",
            source_block=entry.source_block,
            action="EXISTS_NO_CHANGE",
        )
        _enrich_outcome_from_entry(outcome, entry)
        _enrich_outcome_from_profile(outcome, by_email)
        return outcome

    by_name = _profiles_for_name(entry.full_name, identifier)
    if len(by_name) > 1:
        return ReconciliationRowOutcome(
            status="POSSIBLE_DUPLICATE",
            full_name=entry.full_name,
            email=identifier,
            reason=f"Multiple profiles share normalized name ({len(by_name)} matches)",
            source_block=entry.source_block,
        )
    if len(by_name) == 1:
        profile = by_name[0]
        if profile.email and profile.email.casefold() != identifier.casefold():
            return ReconciliationRowOutcome(
                status="NEEDS_MANUAL_REVIEW",
                full_name=entry.full_name,
                email=identifier,
                profile_id=profile.pk,
                user_id=profile.user_id,
                unit=entry.unit,
                branch=entry.branch,
                reason="Normalized name match with different email",
                source_block=entry.source_block,
            )
        return ReconciliationRowOutcome(
            status="MATCHED_BY_NAME",
            full_name=entry.full_name,
            email=identifier,
            profile_id=profile.pk,
            user_id=profile.user_id,
            unit=profile.unit or entry.unit,
            branch=profile.branch or entry.branch,
            reason="Existing StaffProfile matched by normalized name",
            source_block=entry.source_block,
        )

    user = User.objects.filter(email__iexact=identifier).first()
    if user and not StaffProfile.objects.filter(user=user).exists():
        return ReconciliationRowOutcome(
            status="MISSING_PROFILE",
            full_name=entry.full_name,
            email=identifier,
            user_id=user.pk,
            unit=entry.unit,
            branch=entry.branch,
            reason="User exists without StaffProfile",
            source_block=entry.source_block,
        )

    if not entry.full_name.strip():
        return ReconciliationRowOutcome(
            status="NEEDS_MANUAL_REVIEW",
            full_name=entry.full_name,
            email=identifier,
            unit=entry.unit,
            branch=entry.branch,
            reason="Missing full name in Teams export block",
            source_block=entry.source_block,
        )

    if not entry.unit or not entry.branch:
        return ReconciliationRowOutcome(
            status="NEEDS_MANUAL_REVIEW",
            full_name=entry.full_name,
            email=identifier,
            unit=entry.unit,
            branch=entry.branch,
            reason="Unit or branch could not be inferred confidently",
            source_block=entry.source_block,
        )

    return ReconciliationRowOutcome(
        status="SAFE_TO_CREATE",
        full_name=entry.full_name,
        email=identifier,
        unit=entry.unit,
        branch=entry.branch,
        reason="Ready to create User + StaffProfile",
        source_block=entry.source_block,
        action="CREATE_USER_AND_STAFF_PROFILE",
    )


def build_reconciliation_report(entries: list[TeamsStaffEntry]) -> ReconciliationReport:
    report = ReconciliationReport()
    report.summary.total_entries_parsed = len(entries)
    seen_emails: dict[str, int] = {}

    for entry in entries:
        outcome = _classify_entry(entry)
        _enrich_outcome_from_entry(outcome, entry)
        if outcome.status == "SAFE_TO_CREATE" and not outcome.action:
            outcome.action = "CREATE_USER_AND_STAFF_PROFILE"
        identifier = (outcome.email or "").casefold()
        if identifier:
            seen_emails[identifier] = seen_emails.get(identifier, 0) + 1
        report.outcomes.append(outcome)

    for outcome in report.outcomes:
        email_key = (outcome.email or "").casefold()
        if email_key and seen_emails.get(email_key, 0) > 1 and outcome.status != "POSSIBLE_DUPLICATE":
            outcome.status = "POSSIBLE_DUPLICATE"
            outcome.reason = "Duplicate email/chat identifier in input file"

        status = outcome.status
        summary = report.summary
        if status == "MATCHED_BY_EMAIL":
            summary.matched_by_email += 1
        elif status == "MATCHED_BY_NAME":
            summary.matched_by_name += 1
        elif status == "POSSIBLE_DUPLICATE":
            summary.possible_duplicates += 1
        elif status == "MISSING_USER":
            summary.missing_user += 1
        elif status == "MISSING_PROFILE":
            summary.missing_profile += 1
        elif status == "MISSING_EMAIL":
            summary.missing_email += 1
        elif status == "SAFE_TO_CREATE":
            summary.safe_to_create += 1
        elif status == "NEEDS_MANUAL_REVIEW":
            summary.needs_manual_review += 1

    report.entries = entries
    return report


def _table_row(cells: list[str], widths: list[int]) -> str:
    return " | ".join(cell[: width - 1].ljust(width) for cell, width in zip(cells, widths, strict=False))


def format_verbose_matched_by_email_table(report: ReconciliationReport) -> str:
    rows = [o for o in report.outcomes if o.status == "MATCHED_BY_EMAIL"]
    if not rows:
        return "Matched by email: (none)"

    headers = [
        "Input name",
        "Input email",
        "User id",
        "Username",
        "User email",
        "Profile id",
        "Profile name",
        "Unit",
        "Department",
        "Branch",
        "Role/Title",
        "Action",
    ]
    widths = [28, 34, 8, 22, 34, 10, 28, 24, 28, 10, 18, 18]
    lines = [
        "Matched by email",
        "=" * (sum(widths) + 3 * (len(widths) - 1)),
        _table_row(headers, widths),
        _table_row(["-" * (w - 1) for w in widths], widths),
    ]
    for outcome in rows:
        lines.append(
            _table_row(
                [
                    outcome.full_name or "(no name)",
                    outcome.email,
                    str(outcome.user_id or ""),
                    outcome.username,
                    outcome.user_email,
                    str(outcome.profile_id or ""),
                    outcome.profile_name,
                    outcome.unit,
                    outcome.department,
                    outcome.branch,
                    outcome.role_label,
                    outcome.action or "EXISTS_NO_CHANGE",
                ],
                widths,
            )
        )
    lines.append(f"\nTotal matched by email: {len(rows)}")
    return "\n".join(lines)


def format_verbose_safe_create_table(report: ReconciliationReport) -> str:
    rows = [o for o in report.outcomes if o.status == "SAFE_TO_CREATE"]
    if not rows:
        return "Safe to create: (none)"

    headers = [
        "Input name",
        "Email",
        "Chat email",
        "Department/Section",
        "Job title",
        "Inferred unit",
        "Branch",
        "Action",
    ]
    widths = [32, 34, 34, 30, 16, 28, 10, 30]
    lines = [
        "Safe to create",
        "=" * (sum(widths) + 3 * (len(widths) - 1)),
        _table_row(headers, widths),
        _table_row(["-" * (w - 1) for w in widths], widths),
    ]
    for outcome in rows:
        lines.append(
            _table_row(
                [
                    outcome.full_name or "(no name)",
                    outcome.email,
                    outcome.chat_id or "—",
                    outcome.department,
                    outcome.job_title,
                    outcome.unit,
                    outcome.branch,
                    outcome.action or "CREATE_USER_AND_STAFF_PROFILE",
                ],
                widths,
            )
        )
    lines.append(f"\nTotal safe to create: {len(rows)}")
    return "\n".join(lines)


def format_verbose_manual_review_table(report: ReconciliationReport) -> str:
    rows = [o for o in report.outcomes if o.status == "NEEDS_MANUAL_REVIEW"]
    if not rows:
        return "Manual review: (none)"

    lines = ["Manual review (not changed automatically)", "=" * 60]
    for outcome in rows:
        lines.append(
            f"- {outcome.full_name or '(no name)'} <{outcome.email}> — {outcome.reason}"
        )
    lines.append(f"\nTotal manual review: {len(rows)}")
    return "\n".join(lines)


def format_verbose_report(report: ReconciliationReport) -> str:
    sections = [
        format_verbose_matched_by_email_table(report),
        "",
        format_verbose_safe_create_table(report),
        "",
        format_verbose_manual_review_table(report),
    ]
    return "\n".join(sections)


def format_reconciliation_report(report: ReconciliationReport) -> str:
    summary = report.summary
    lines = [
        "Invigilation staff profile reconciliation",
        "=======================================",
        f"Total entries parsed: {summary.total_entries_parsed}",
        f"Matched by email: {summary.matched_by_email}",
        f"Matched by normalized name: {summary.matched_by_name}",
        f"Possible duplicates: {summary.possible_duplicates}",
        f"Missing User: {summary.missing_user}",
        f"Missing StaffProfile (user only): {summary.missing_profile}",
        f"Missing email/chat identifier: {summary.missing_email}",
        f"Safe to create: {summary.safe_to_create}",
        f"Needs manual review: {summary.needs_manual_review}",
        "",
        "Row outcomes:",
    ]
    for outcome in report.outcomes:
        lines.append(
            f"- [{outcome.status}] {outcome.full_name or '(no name)'} "
            f"<{outcome.email or 'no-email'}> — {outcome.reason}"
        )
    if report.summary.created or report.summary.skipped_conflict or report.summary.skipped_existing:
        lines.extend(
            [
                "",
                f"Created: {summary.created}",
                f"Skipped (conflict): {summary.skipped_conflict}",
                f"Skipped (already exists): {summary.skipped_existing}",
            ]
        )
    return "\n".join(lines)


@transaction.atomic
def _create_user_and_profile(entry: TeamsStaffEntry, *, overwrite_existing: bool = False) -> tuple[User, StaffProfile]:
    email = entry.email or entry.chat_id
    username = email.split("@", 1)[0].strip()
    name = entry.full_name.strip()
    parts = name.split(None, 1)
    first_name = parts[0] if parts else ""
    last_name = parts[1] if len(parts) > 1 else ""

    existing_user = User.objects.filter(email__iexact=email).first()
    if existing_user:
        profile = StaffProfile.objects.filter(user=existing_user).first()
        if profile and not overwrite_existing:
            raise ValueError("StaffProfile already exists for user")
        if profile and overwrite_existing:
            profile.name = name or profile.name
            profile.email = email
            if entry.unit:
                profile.unit = entry.unit
            if entry.branch:
                profile.branch = entry.branch
            if entry.department:
                profile.department = entry.department
            if entry.job_title:
                profile.designation = entry.job_title
            profile.save()
            return existing_user, profile
        if not profile:
            profile = StaffProfile.objects.create(
                user=existing_user,
                name=name,
                email=email,
                branch=entry.branch,
                department=entry.department or CANONICAL_ENGINEERING_DEPT,
                unit=entry.unit,
                designation=entry.job_title,
                role=_default_lecturer_role(),
            )
            return existing_user, profile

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
        branch=entry.branch,
        department=entry.department or CANONICAL_ENGINEERING_DEPT,
        unit=entry.unit,
        designation=entry.job_title,
        office="",
        extension=entry.work_phone,
        specialization="",
        role=_default_lecturer_role(),
        initial_code="",
    )
    return user, profile


def run_staff_profile_reconciliation(
    *,
    input_path: Path,
    apply: bool = False,
    overwrite_existing: bool = False,
    only_safe: bool = True,
    actor: User | None = None,
) -> ReconciliationReport:
    text = input_path.read_text(encoding="utf-8", errors="replace")
    entries = parse_teams_staff_export(text)
    report = build_reconciliation_report(entries)

    audit_actor = actor or _command_audit_actor()
    if audit_actor and not apply:
        log_invigilation(
            audit_actor,
            "INVIGILATION_STAFF_PROFILE_RECONCILIATION_DRY_RUN",
            "InvigilationStaffReconciliation",
            input_path.name,
            after={
                "apply": apply,
                "total_entries_parsed": report.summary.total_entries_parsed,
                "safe_to_create": report.summary.safe_to_create,
                "needs_manual_review": report.summary.needs_manual_review,
                "possible_duplicates": report.summary.possible_duplicates,
            },
        )

    if not apply:
        return report

    for entry, outcome in zip(entries, report.outcomes, strict=False):
        if only_safe and outcome.status != "SAFE_TO_CREATE":
            continue

        if not only_safe and outcome.status == "MISSING_PROFILE" and (entry.email or entry.chat_id):
            try:
                user = (
                    User.objects.get(pk=outcome.user_id)
                    if outcome.user_id
                    else User.objects.get(email__iexact=entry.email or entry.chat_id)
                )
                profile = StaffProfile.objects.create(
                    user=user,
                    name=entry.full_name,
                    email=entry.email or entry.chat_id,
                    branch=entry.branch,
                    department=entry.department or CANONICAL_ENGINEERING_DEPT,
                    unit=entry.unit,
                    designation=entry.job_title,
                    role=_default_lecturer_role(),
                )
                outcome.status = "CREATED_PROFILE"
                outcome.profile_id = profile.pk
                report.summary.created += 1
                if audit_actor:
                    log_invigilation(
                        audit_actor,
                        "INVIGILATION_STAFF_PROFILE_CREATED",
                        "StaffProfile",
                        profile.pk,
                        after={"email": profile.email, "name": profile.name, "source": "missing_profile"},
                    )
            except Exception as exc:
                outcome.status = "SKIPPED_CONFLICT"
                outcome.reason = str(exc)
                report.summary.skipped_conflict += 1
                if audit_actor:
                    log_invigilation(
                        audit_actor,
                        "INVIGILATION_STAFF_PROFILE_SKIPPED_CONFLICT",
                        "StaffProfile",
                        entry.email or entry.chat_id,
                        after={"reason": outcome.reason, "full_name": entry.full_name},
                    )
            continue

        if outcome.status != "SAFE_TO_CREATE":
            continue

        try:
            user, profile = _create_user_and_profile(entry, overwrite_existing=overwrite_existing)
            outcome.status = "CREATED"
            outcome.user_id = user.pk
            outcome.profile_id = profile.pk
            report.summary.created += 1
            if audit_actor:
                log_invigilation(
                    audit_actor,
                    "INVIGILATION_STAFF_PROFILE_CREATED",
                    "StaffProfile",
                    profile.pk,
                    after={
                        "email": profile.email,
                        "name": profile.name,
                        "unit": profile.unit,
                        "branch": profile.branch,
                    },
                )
        except ValueError as exc:
            outcome.status = "SKIPPED_EXISTING"
            outcome.reason = str(exc)
            report.summary.skipped_existing += 1
        except Exception as exc:
            outcome.status = "SKIPPED_CONFLICT"
            outcome.reason = str(exc)
            report.summary.skipped_conflict += 1
            if audit_actor:
                log_invigilation(
                    audit_actor,
                    "INVIGILATION_STAFF_PROFILE_SKIPPED_CONFLICT",
                    "StaffProfile",
                    entry.email or entry.chat_id,
                    after={"reason": outcome.reason, "full_name": entry.full_name},
                )

    return report
