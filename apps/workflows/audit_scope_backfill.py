"""AuditLog scope field backfill helpers (BS-2C)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.catalog.leadership_course_scope import (
    leadership_department_label_matches,
    leadership_unit_label_matches,
)
from apps.workflows.audit_log import AuditScopeSnapshot, resolve_audit_scope
from apps.workflows.models import AuditLog

REASON_ALREADY_SCOPED = "already_scoped"
REASON_CONFLICT = "conflict"
REASON_UNRESOLVED = "unresolved"
REASON_CANDIDATE = "candidate"


@dataclass
class AuditLogScopeBackfillCandidate:
    log_id: int
    entity_type: str
    entity_id: str
    resolved: AuditScopeSnapshot
    updates: dict[str, str]


@dataclass
class AuditLogScopeBackfillReport:
    total_scanned: int = 0
    already_scoped: int = 0
    candidates: list[AuditLogScopeBackfillCandidate] = field(default_factory=list)
    unresolved: list[tuple[int, str, str]] = field(default_factory=list)
    conflicts: list[tuple[int, str, str]] = field(default_factory=list)
    applied: int = 0
    by_entity_type: dict[str, dict[str, int]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))

    def note(self, entity_type: str, bucket: str) -> None:
        self.by_entity_type[entity_type or "(blank)"][bucket] += 1


def _scope_field_populated(value: str) -> bool:
    return bool((value or "").strip())


def _has_meaningful_scope(log: AuditLog) -> bool:
    return _scope_field_populated(log.scope_branch)


def _scope_has_any_field(log: AuditLog) -> bool:
    return any(
        _scope_field_populated(getattr(log, field_name, ""))
        for field_name in (
            "scope_branch",
            "scope_unit",
            "scope_department",
            "scope_course_code",
            "scope_specialization",
        )
    )


def _scope_conflicts(log: AuditLog, resolved: AuditScopeSnapshot) -> bool:
    if _scope_field_populated(log.scope_branch) and resolved.branch:
        if not branches_equivalent(log.scope_branch, resolved.branch):
            return True
    if _scope_field_populated(log.scope_unit) and resolved.unit:
        if not leadership_unit_label_matches(log.scope_unit, resolved.unit):
            return True
    if _scope_field_populated(log.scope_department) and resolved.department:
        if not leadership_department_label_matches(log.scope_department, resolved.department):
            return True
    if _scope_field_populated(log.scope_course_code) and resolved.course_code:
        if (log.scope_course_code or "").strip().casefold() != resolved.course_code.casefold():
            return True
    if _scope_field_populated(log.scope_specialization) and resolved.specialization:
        existing = (log.scope_specialization or "").strip().casefold()
        candidate = resolved.specialization.casefold()
        if existing != candidate and existing not in candidate and candidate not in existing:
            return True
    return False


def _build_scope_updates(log: AuditLog, resolved: AuditScopeSnapshot) -> dict[str, str]:
    mapping = {
        "scope_branch": resolved.branch,
        "scope_unit": resolved.unit,
        "scope_department": resolved.department,
        "scope_course_code": resolved.course_code,
        "scope_specialization": resolved.specialization,
    }
    updates: dict[str, str] = {}
    for field_name, candidate in mapping.items():
        if not _scope_field_populated(candidate):
            continue
        if _scope_field_populated(getattr(log, field_name, "")):
            continue
        updates[field_name] = candidate.strip()
    return updates


def _resolved_has_safe_values(resolved: AuditScopeSnapshot) -> bool:
    return any(
        _scope_field_populated(value)
        for value in (
            resolved.branch,
            resolved.unit,
            resolved.department,
            resolved.course_code,
            resolved.specialization,
        )
    )


def classify_audit_log_scope_backfill(log: AuditLog) -> tuple[str, AuditScopeSnapshot | None, dict[str, str]]:
    """
    Classify one AuditLog row for scope backfill.

    Returns (reason, resolved_scope_or_none, updates_dict).
    """
    resolved = resolve_audit_scope(
        log.entity_type,
        log.entity_id,
        before=log.before,
        after=log.after,
        profile_fallback=False,
    )

    if _has_meaningful_scope(log):
        if _scope_conflicts(log, resolved):
            return REASON_CONFLICT, resolved, {}
        if not _build_scope_updates(log, resolved):
            return REASON_ALREADY_SCOPED, resolved, {}
        if resolved.branch and not _scope_field_populated(log.scope_branch):
            updates = _build_scope_updates(log, resolved)
            if updates:
                return REASON_CANDIDATE, resolved, updates
        return REASON_ALREADY_SCOPED, resolved, {}

    if _scope_has_any_field(log) and not _scope_field_populated(log.scope_branch):
        if _scope_conflicts(log, resolved):
            return REASON_CONFLICT, resolved, {}
        updates = _build_scope_updates(log, resolved)
        if updates:
            return REASON_CANDIDATE, resolved, updates
        if not _resolved_has_safe_values(resolved):
            return REASON_UNRESOLVED, resolved, {}
        return REASON_ALREADY_SCOPED, resolved, {}

    if not _resolved_has_safe_values(resolved):
        return REASON_UNRESOLVED, resolved, {}

    if _scope_conflicts(log, resolved):
        return REASON_CONFLICT, resolved, {}

    updates = _build_scope_updates(log, resolved)
    if not updates:
        return REASON_ALREADY_SCOPED, resolved, {}
    return REASON_CANDIDATE, resolved, updates


def build_audit_log_scope_backfill_report(
    *,
    entity_type: str | None = None,
    limit: int | None = None,
) -> AuditLogScopeBackfillReport:
    qs = AuditLog.objects.all().order_by("id")
    if entity_type:
        qs = qs.filter(entity_type=entity_type)
    if limit is not None:
        qs = qs[:limit]

    report = AuditLogScopeBackfillReport()
    for log in qs:
        report.total_scanned += 1
        reason, resolved, updates = classify_audit_log_scope_backfill(log)
        et = (log.entity_type or "").strip() or "(blank)"

        if reason == REASON_ALREADY_SCOPED:
            report.already_scoped += 1
            report.note(et, "already_scoped")
        elif reason == REASON_CONFLICT:
            report.conflicts.append((log.pk, et, "scope_mismatch"))
            report.note(et, "conflicts")
        elif reason == REASON_UNRESOLVED:
            report.unresolved.append((log.pk, et, REASON_UNRESOLVED))
            report.note(et, "unresolved")
        elif reason == REASON_CANDIDATE and resolved is not None:
            report.candidates.append(
                AuditLogScopeBackfillCandidate(
                    log_id=log.pk,
                    entity_type=et,
                    entity_id=str(log.entity_id),
                    resolved=resolved,
                    updates=updates,
                )
            )
            report.note(et, "candidates")
    return report


def apply_audit_log_scope_backfill(report: AuditLogScopeBackfillReport) -> int:
    applied = 0
    for candidate in report.candidates:
        if not candidate.updates:
            continue
        updated = AuditLog.objects.filter(pk=candidate.log_id).update(**candidate.updates)
        applied += updated
    report.applied = applied
    return applied
