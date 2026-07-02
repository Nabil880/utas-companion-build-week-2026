"""Ejada staff roster readiness reporting (Phase 2E-A)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

from apps.accounts.models import StaffProfile
from apps.accounts.role_resolution import get_effective_role_key
from apps.accounts.utas_branches import branch_from_config_value
from apps.ejada.models import EjadaCycle, EjadaRoleTemplate, EjadaStaffPlan
from apps.ejada.role_mapping import resolve_role_template_key_for_profile
from apps.ejada.scope import profile_matches_cycle_scope
from apps.final_year_projects.org import units_equivalent


@dataclass
class RosterReadinessRow:
    profile_id: int
    user_id: int | None
    name: str
    email: str
    branch: str
    unit: str
    department: str
    role: str
    has_active_user: bool
    has_usable_password: bool
    has_staff_plan: bool
    template_resolved: bool
    template_key: str
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def blockers_text(self) -> str:
        return "; ".join(self.blockers)

    @property
    def warnings_text(self) -> str:
        return "; ".join(self.warnings)

    @property
    def is_eligible(self) -> bool:
        if any(b in self.blockers for b in ("blank branch", "blank unit", "unit mismatch")):
            return False
        return self.template_resolved and self.has_active_user


@dataclass
class RosterReadinessSummary:
    branch: str
    unit: str
    cycle_id: int | None = None
    cycle_label: str = ""
    eligible_profiles: int = 0
    blocker_profiles: int = 0
    warning_profiles: int = 0
    already_issued: int = 0
    missing_plans: int = 0
    unresolved_templates: int = 0
    blank_branch: int = 0
    blank_unit: int = 0
    unit_mismatch: int = 0
    no_active_user: int = 0
    unusable_password: int = 0
    optional_fields_missing: int = 0


@dataclass
class RosterReadinessReport:
    summary: RosterReadinessSummary
    rows: list[RosterReadinessRow] = field(default_factory=list)


def default_export_path() -> Path:
    return Path(settings.BASE_DIR) / "tmp" / "ejada_roster_readiness.csv"


def resolve_ejada_cycle(
    *,
    branch: str,
    unit: str,
    cycle_id: int | None = None,
    academic_year: str = "",
    semester: str = "",
) -> EjadaCycle | None:
    if cycle_id:
        return EjadaCycle.objects.filter(pk=cycle_id).first()
    if academic_year and semester:
        return EjadaCycle.objects.filter(
            branch=branch,
            unit=unit,
            academic_year=academic_year.strip(),
            semester=semester.strip(),
        ).first()
    return None


def _optional_field_warnings(profile: StaffProfile) -> list[str]:
    warnings: list[str] = []
    if not (profile.designation or "").strip():
        warnings.append("designation missing")
    if not (profile.office or "").strip():
        warnings.append("office missing")
    if not (profile.extension or "").strip():
        warnings.append("extension missing")
    return warnings


def _profile_relevant_for_scope(profile: StaffProfile, branch: str, unit: str) -> bool:
    profile_branch = branch_from_config_value(profile.branch) or (profile.branch or "").strip()
    profile_unit = (profile.unit or "").strip()

    if profile_branch and profile_branch != branch:
        return False

    if not profile_branch and profile_unit and unit and units_equivalent(profile_unit, unit):
        return True
    if profile_branch == branch and not profile_unit:
        return True
    if profile_branch == branch and profile_unit and unit and not units_equivalent(profile_unit, unit):
        return True
    if profile_branch == branch and profile_unit and unit and units_equivalent(profile_unit, unit):
        return True
    return False


def build_roster_readiness_report(
    *,
    branch: str,
    unit: str,
    cycle: EjadaCycle | None = None,
) -> RosterReadinessReport:
    branch = (branch or "").strip()
    unit = (unit or "").strip()
    summary = RosterReadinessSummary(
        branch=branch,
        unit=unit,
        cycle_id=cycle.pk if cycle else None,
        cycle_label=cycle.display_title if cycle else "",
    )
    report = RosterReadinessReport(summary=summary)

    active_templates = set(EjadaRoleTemplate.objects.filter(active=True).values_list("key", flat=True))
    plan_profile_ids: set[int] = set()
    if cycle:
        plan_profile_ids = set(
            EjadaStaffPlan.objects.filter(cycle=cycle).values_list("staff_profile_id", flat=True)
        )

    fake_cycle = EjadaCycle(branch=branch, unit=unit, academic_year="", semester="")

    for profile in StaffProfile.objects.select_related("user", "role").order_by("name"):
        if not _profile_relevant_for_scope(profile, branch, unit):
            continue

        profile_branch = branch_from_config_value(profile.branch) or (profile.branch or "").strip()
        profile_unit = (profile.unit or "").strip()

        row = RosterReadinessRow(
            profile_id=profile.pk,
            user_id=profile.user_id,
            name=profile.name,
            email=profile.email or "",
            branch=profile.branch or "",
            unit=profile_unit,
            department=profile.department or "",
            role=get_effective_role_key(profile.user) or "",
            has_active_user=bool(profile.user_id and profile.user.is_active),
            has_usable_password=bool(profile.user_id and profile.user.has_usable_password()),
            has_staff_plan=profile.pk in plan_profile_ids,
            template_resolved=False,
            template_key="",
        )

        template_key = resolve_role_template_key_for_profile(profile)
        if template_key and template_key in active_templates:
            row.template_resolved = True
            row.template_key = template_key
        elif template_key:
            row.blockers.append("role template inactive or missing")
            summary.unresolved_templates += 1
        else:
            row.blockers.append("role/template cannot be resolved")
            summary.unresolved_templates += 1

        if not profile_branch:
            row.blockers.append("blank branch")
            summary.blank_branch += 1
        if not profile_unit:
            row.blockers.append("blank unit")
            summary.blank_unit += 1
        elif unit and not units_equivalent(profile_unit, unit):
            row.blockers.append("unit mismatch")
            summary.unit_mismatch += 1

        if not row.has_active_user:
            row.blockers.append("no linked active user")
            summary.no_active_user += 1

        if profile.user_id and not profile.user.has_usable_password():
            row.warnings.append("unusable password")
            summary.unusable_password += 1

        optional_warnings = _optional_field_warnings(profile)
        if optional_warnings:
            row.warnings.extend(optional_warnings)
            summary.optional_fields_missing += 1

        scope_ready = profile_matches_cycle_scope(profile, fake_cycle)
        issuance_ready = scope_ready and row.template_resolved and row.has_active_user

        if issuance_ready:
            summary.eligible_profiles += 1
            if cycle:
                if row.has_staff_plan:
                    summary.already_issued += 1
                else:
                    summary.missing_plans += 1
        else:
            summary.blocker_profiles += 1

        if row.warnings:
            summary.warning_profiles += 1

        report.rows.append(row)

    return report


def export_roster_readiness_csv(report: RosterReadinessReport, path: Path | None = None) -> str:
    target = path or default_export_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "profile_id",
        "user_id",
        "name",
        "email",
        "branch",
        "unit",
        "department",
        "role",
        "has_active_user",
        "has_usable_password",
        "has_staff_plan",
        "template_resolved",
        "template_key",
        "blockers",
        "warnings",
    ]
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in report.rows:
            writer.writerow(
                {
                    "profile_id": row.profile_id,
                    "user_id": row.user_id or "",
                    "name": row.name,
                    "email": row.email,
                    "branch": row.branch,
                    "unit": row.unit,
                    "department": row.department,
                    "role": row.role,
                    "has_active_user": row.has_active_user,
                    "has_usable_password": row.has_usable_password,
                    "has_staff_plan": row.has_staff_plan,
                    "template_resolved": row.template_resolved,
                    "template_key": row.template_key,
                    "blockers": row.blockers_text,
                    "warnings": row.warnings_text,
                }
            )
    return str(target)


def format_roster_readiness_report(report: RosterReadinessReport) -> str:
    summary = report.summary
    lines = [
        "Ejada roster readiness",
        "",
        f"branch={summary.branch}",
        f"unit={summary.unit}",
    ]
    if summary.cycle_label:
        lines.append(f"cycle={summary.cycle_label} (id={summary.cycle_id})")
    lines.extend(
        [
            "",
            "## SUMMARY",
            f"eligible profiles={summary.eligible_profiles}",
            f"profiles with blockers={summary.blocker_profiles}",
            f"profiles with warnings={summary.warning_profiles}",
            f"already issued={summary.already_issued}",
            f"missing plans={summary.missing_plans}",
            f"unresolved templates={summary.unresolved_templates}",
            f"blank branch={summary.blank_branch}",
            f"blank unit={summary.blank_unit}",
            f"unit mismatch={summary.unit_mismatch}",
            f"no active user={summary.no_active_user}",
            f"unusable password (warning)={summary.unusable_password}",
            f"optional fields missing (warning)={summary.optional_fields_missing}",
            "",
        ]
    )

    def _section(title: str, predicate) -> None:
        rows = [row for row in report.rows if predicate(row)]
        lines.append(f"## {title} ({len(rows)})")
        if not rows:
            lines.append("(none)")
        else:
            for row in rows[:50]:
                detail = f"- {row.name} | {row.email}"
                if row.blockers:
                    detail += f" | blockers: {row.blockers_text}"
                if row.warnings:
                    detail += f" | warnings: {row.warnings_text}"
                lines.append(detail)
            if len(rows) > 50:
                lines.append(f"... and {len(rows) - 50} more")
        lines.append("")

    _section("ELIGIBLE", lambda row: row.is_eligible)
    _section("BLOCKED", lambda row: row.blockers)
    _section("ALREADY_ISSUED", lambda row: row.is_eligible and row.has_staff_plan)
    _section("MISSING_PLAN", lambda row: row.is_eligible and not row.has_staff_plan)
    _section("UNRESOLVED_TEMPLATE", lambda row: not row.template_resolved)
    _section("WARNINGS_ONLY", lambda row: row.is_eligible and row.warnings)

    return "\n".join(lines)
