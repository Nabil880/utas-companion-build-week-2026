"""
Bulk ZIP export of completed signed Advisory Audit forms (Phase 3B).
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from zipfile import ZIP_DEFLATED

from apps.accounts.models import StaffProfile
from apps.workflows.models import AuditLog

from .advisory_audit_docx import artifact_file_bytes
from .models import AdvisoryAuditAdvisorRow, AdvisoryAuditRun

_UNSAFE_CHARS = re.compile(r"[^\w.\-]+", re.ASCII)


def _slug_component(text: str, *, max_len: int = 40, fallback: str = "unknown") -> str:
    cleaned = _UNSAFE_CHARS.sub("_", (text or "").strip())
    cleaned = cleaned.strip("._") or fallback
    return cleaned[:max_len]


def _advisor_slug(row: AdvisoryAuditAdvisorRow) -> str:
    advisor = row.advisor
    profile = StaffProfile.objects.filter(user_id=advisor.id).only("name").first()
    if profile and profile.name:
        return _slug_component(profile.name.replace(" ", "_"), fallback="advisor")
    full = (advisor.get_full_name() or "").strip().replace(" ", "_")
    if full:
        return _slug_component(full, fallback="advisor")
    return _slug_component(getattr(advisor, "username", None) or f"advisor_{advisor.pk}")


def zip_entry_filename_for_row(row: AdvisoryAuditAdvisorRow) -> str:
    return f"advisory_audit_{_advisor_slug(row)}.docx"


def bulk_zip_filename_for_run(run: AdvisoryAuditRun) -> str:
    scope = run.scope_json or {}
    unit = _slug_component(run.scope_unit or scope.get("label") or scope.get("target_unit") or "unit", max_len=20)
    term = _slug_component(
        run.target_term_label or run.target_term_code or "term",
        max_len=24,
        fallback="term",
    )
    return f"advisory_audit_run_{run.pk}_{unit}_{term}_completed.zip"


def exportable_completed_rows(run: AdvisoryAuditRun):
    return (
        AdvisoryAuditAdvisorRow.objects.filter(
            run=run,
            status=AdvisoryAuditAdvisorRow.STATUS_COMPLETED,
            signed_docx_artifact__isnull=False,
        )
        .select_related("advisor", "signed_docx_artifact")
        .order_by("advisor__username", "pk")
    )


def advisory_audit_run_row_counts(run: AdvisoryAuditRun) -> dict[str, int]:
    total = AdvisoryAuditAdvisorRow.objects.filter(run=run).count()
    completed = exportable_completed_rows(run).count()
    zip_pending = max(0, total - completed)
    return {
        "total": total,
        "completed": completed,
        "pending": zip_pending,
        "zip_pending": zip_pending,
    }


@dataclass
class BulkZipBuildResult:
    zip_bytes: bytes | None = None
    completed_count: int = 0
    skipped_count: int = 0
    exported_advisor_row_ids: list[int] = field(default_factory=list)
    missing_file_row_ids: list[int] = field(default_factory=list)


def build_completed_forms_zip(*, run: AdvisoryAuditRun) -> BulkZipBuildResult:
    """
    Build a ZIP from frozen signed_docx_artifact files only (no DOCX regeneration).
    """
    rows = list(exportable_completed_rows(run))
    total = AdvisoryAuditAdvisorRow.objects.filter(run=run).count()
    skipped_count = max(0, total - len(rows))

    exported_ids: list[int] = []
    missing_ids: list[int] = []
    used_names: set[str] = set()
    buffer = io.BytesIO()

    with zipfile.ZipFile(buffer, "w", compression=ZIP_DEFLATED) as zf:
        for row in rows:
            content = artifact_file_bytes(row.signed_docx_artifact)
            if not content:
                missing_ids.append(row.pk)
                continue
            entry_name = zip_entry_filename_for_row(row)
            if entry_name in used_names:
                stem = entry_name.rsplit(".", 1)[0]
                entry_name = f"{stem}_{row.pk}.docx"
            used_names.add(entry_name)
            zf.writestr(entry_name, content)
            exported_ids.append(row.pk)

    if not exported_ids:
        return BulkZipBuildResult(
            zip_bytes=None,
            completed_count=0,
            skipped_count=skipped_count + len(missing_ids),
            exported_advisor_row_ids=[],
            missing_file_row_ids=missing_ids,
        )

    return BulkZipBuildResult(
        zip_bytes=buffer.getvalue(),
        completed_count=len(exported_ids),
        skipped_count=skipped_count + len(missing_ids),
        exported_advisor_row_ids=exported_ids,
        missing_file_row_ids=missing_ids,
    )


def log_advisory_audit_bulk_exported(
    *,
    run: AdvisoryAuditRun,
    actor,
    result: BulkZipBuildResult,
) -> None:
    AuditLog.objects.create(
        actor=actor,
        action="ADVISORY_AUDIT_BULK_EXPORTED",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        before=None,
        after={
            "run_id": run.pk,
            "completed_count": result.completed_count,
            "skipped_count": result.skipped_count,
            "exported_advisor_row_ids": result.exported_advisor_row_ids,
            "scope_unit": run.scope_unit,
        },
    )
