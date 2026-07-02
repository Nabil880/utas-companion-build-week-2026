"""Branch backfill helpers for legacy CourseAuditRequest rows (CA-2B)."""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db.models import Q

from .models import CourseAuditRequest

REASON_ALREADY_POPULATED = "already_populated"
REASON_NO_CDP_DOCUMENT = "cdp_document_missing"
REASON_CDP_BRANCH_BLANK = "cdp_branch_blank"
REASON_CANDIDATE = "candidate"


@dataclass
class CourseAuditBranchBackfillReport:
    total_requests: int = 0
    blank_branch_count: int = 0
    already_populated_count: int = 0
    candidates: list[tuple[int, str, int]] = field(default_factory=list)
    unresolved: list[tuple[int, str]] = field(default_factory=list)


def _branch_blank(value: str | None) -> bool:
    return not (value or "").strip()


def classify_course_audit_branch_backfill(req: CourseAuditRequest) -> tuple[str, str | None]:
    """
    Classify one request for branch backfill.

    Returns (reason, proposed_branch). proposed_branch is set only for candidates.
    """
    if not _branch_blank(req.branch):
        return REASON_ALREADY_POPULATED, None
    if not req.cdp_document_id:
        return REASON_NO_CDP_DOCUMENT, None
    doc = req.cdp_document
    if doc is None:
        return REASON_NO_CDP_DOCUMENT, None
    cdp_branch = (doc.branch or "").strip()
    if not cdp_branch:
        return REASON_CDP_BRANCH_BLANK, None
    return REASON_CANDIDATE, cdp_branch


def build_course_audit_branch_backfill_report(
    queryset=None,
) -> CourseAuditBranchBackfillReport:
    """Scan Course Audit requests and classify branch backfill outcomes."""
    qs = queryset if queryset is not None else CourseAuditRequest.objects.all()
    qs = qs.select_related("cdp_document").order_by("id")

    report = CourseAuditBranchBackfillReport(total_requests=qs.count())
    for req in qs:
        if not _branch_blank(req.branch):
            report.already_populated_count += 1
            continue
        report.blank_branch_count += 1
        reason, branch = classify_course_audit_branch_backfill(req)
        if reason == REASON_CANDIDATE and branch:
            report.candidates.append((req.pk, branch, int(req.cdp_document_id)))
        else:
            report.unresolved.append((req.pk, reason))
    return report


def apply_course_audit_branch_backfill(report: CourseAuditBranchBackfillReport) -> int:
    """Persist branch from linked CDP for safe candidates only."""
    updated = 0
    for req_id, _branch, _cdp_id in report.candidates:
        req = (
            CourseAuditRequest.objects.filter(pk=req_id)
            .filter(Q(branch="") | Q(branch__isnull=True))
            .select_related("cdp_document")
            .first()
        )
        if not req:
            continue
        reason, proposed = classify_course_audit_branch_backfill(req)
        if reason != REASON_CANDIDATE or not proposed:
            continue
        req.branch = proposed
        req.save(update_fields=["branch", "updated_at"])
        updated += 1
    return updated
