"""
Advisory Audit trial UI helpers (Phase 4A): status labels and run summaries.
Does not alter sampling, checks, or workflow rules.
"""

from __future__ import annotations

from .advisory_audit_bulk_zip import advisory_audit_run_row_counts, exportable_completed_rows
from .models import AdvisoryAuditAdvisorRow, AdvisoryAuditRun

ADVISOR_ROW_STATUS_LABELS: dict[str, str] = {
    AdvisoryAuditAdvisorRow.STATUS_REVIEW_READY: "Ready for registrar review",
    AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR: "Sent to advisor — pending review/signature",
    AdvisoryAuditAdvisorRow.STATUS_RETURNED_BY_ADVISOR: "Returned by advisor — registrar action needed",
    AdvisoryAuditAdvisorRow.STATUS_ADVISOR_SIGNED: "Advisor signed — processing",
    AdvisoryAuditAdvisorRow.STATUS_COMPLETED: "Completed — signed form available",
}


def advisor_row_status_label(row: AdvisoryAuditAdvisorRow) -> str:
    return ADVISOR_ROW_STATUS_LABELS.get(row.status, row.get_status_display())


def advisory_audit_run_status_summary(run: AdvisoryAuditRun) -> dict[str, int]:
    """
    Run-level counts for registrar trial UI. ``pending`` / ``zip_pending`` are
    advisors without a completed signed DOCX (included in bulk ZIP skip count).
    """
    counts = advisory_audit_run_row_counts(run)
    rows = AdvisoryAuditAdvisorRow.objects.filter(run=run)
    counts["review_ready"] = rows.filter(status=AdvisoryAuditAdvisorRow.STATUS_REVIEW_READY).count()
    counts["sent_to_advisor"] = rows.filter(status=AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR).count()
    counts["returned_by_advisor"] = rows.filter(
        status=AdvisoryAuditAdvisorRow.STATUS_RETURNED_BY_ADVISOR
    ).count()
    counts["zip_exportable"] = exportable_completed_rows(run).count()
    return counts
