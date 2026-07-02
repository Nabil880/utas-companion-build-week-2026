"""
Reusable FYP workspace DOCX export infrastructure (C6J1+).
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from apps.cdp_builder.docx_template_engine import fill_docx_template

from .document_contexts import EXPORT_MODE_FINALIZED, EXPORT_MODE_WORKING_COPY

SUPERVISOR_MARK_LIST_TEMPLATE = "supervisor_mark_list_template.docx"
SUPERVISOR_MARK_LIST_EXPORT_TYPE = "supervisor_mark_list"
INTERIM_PRESENTATION_MARKS_TEMPLATE = "interim_presentation_marks_template.docx"
INTERIM_PRESENTATION_MARKS_EXPORT_TYPE = "interim_presentation_marks"
FINAL_PRESENTATION_POSTER_MARKS_TEMPLATE = "final_presentation_poster_marks_template.docx"
FINAL_PRESENTATION_POSTER_MARKS_EXPORT_TYPE = "final_presentation_poster_marks"
REPORT_REVIEW_COMMITTEE_MARKS_TEMPLATE = "report_review_committee_marks_template.docx"
REPORT_REVIEW_COMMITTEE_MARKS_EXPORT_TYPE = "report_review_committee_marks"
PROJECT_GROUP_LOGBOOK_TEMPLATE = "fyp_project_group_logbook_template.docx"
PROJECT_GROUP_LOGBOOK_EXPORT_TYPE = "project_group_logbook_entry"
WORKSPACE_BULK_DOCX_EXPORT_TYPE = "workspace_bulk_docx"


def require_fyp_docx_exports_enabled() -> bool:
    """True when workspace-level FYP DOCX exports are allowed (same gate as approved titles)."""
    return bool(
        getattr(settings, "FYP_ENABLE_DOCX_EXPORT", False)
        or getattr(settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False)
    )


def get_fyp_template_path(template_name: str) -> Path:
    """
    Resolve an official FYP template under settings.MEDIA_ROOT / fyp_templates.

    Raises FileNotFoundError with a safe message when missing.
    Raises ValueError for unsafe template names.
    """
    name = (template_name or "").strip()
    if not name or name != Path(name).name:
        raise ValueError("Invalid FYP template name.")
    media_root = Path(settings.MEDIA_ROOT)
    path = media_root / "fyp_templates" / name
    if not path.is_file():
        raise FileNotFoundError(
            f"FYP template not found: {name}. "
            f"Place the official .docx under {media_root / 'fyp_templates'}."
        )
    return path


def render_docx_template(template_name: str, context: dict, output_filename: str | None = None):
    """Fill template placeholders and return (bytes, filename)."""
    path = get_fyp_template_path(template_name)
    data = fill_docx_template(path, context)
    filename = output_filename or name_from_template(template_name)
    return data, filename


def name_from_template(template_name: str) -> str:
    stem = Path(template_name).stem
    return f"{stem}.docx"


def _safe_export_slug(workspace) -> str:
    raw = (workspace.reference_code or "").strip() or f"FYP-WS-{workspace.pk}"
    slug = re.sub(r"[^\w\-]+", "_", raw)
    return slug.strip("_") or f"FYP-WS-{workspace.pk}"


def _working_copy_filename(base_filename: str) -> str:
    if not base_filename.endswith(".docx"):
        return f"{base_filename}_WORKING_COPY"
    stem = base_filename[:-5]
    prefixes = (
        "FYP_Supervisor_Mark_List",
        "FYP_Interim_Presentation_Marks",
        "FYP_Final_Presentation_Poster_Marks",
        "FYP_Report_Review_Committee_Marks",
        "FYP_Project_Group_Logbook",
    )
    for prefix in prefixes:
        if stem.startswith(prefix + "_"):
            rest = stem[len(prefix) + 1 :]
            return f"{prefix}_WORKING_COPY_{rest}.docx"
    return f"{stem}_WORKING_COPY.docx"


def supervisor_mark_list_export_filename(workspace, *, working_copy: bool = False) -> str:
    date_str = timezone.localdate().isoformat()
    base = f"FYP_Supervisor_Mark_List_{_safe_export_slug(workspace)}_{date_str}.docx"
    return _working_copy_filename(base) if working_copy else base


def build_supervisor_mark_list_docx_bytes(workspace, *, mode: str = EXPORT_MODE_FINALIZED):
    """Build Supervisor Mark List DOCX bytes for a workspace assessment."""
    from .document_contexts import build_supervisor_mark_list_context

    working_copy = mode == EXPORT_MODE_WORKING_COPY
    context = build_supervisor_mark_list_context(workspace, mode=mode)
    filename = supervisor_mark_list_export_filename(workspace, working_copy=working_copy)
    return render_docx_template(SUPERVISOR_MARK_LIST_TEMPLATE, context, output_filename=filename)


def interim_presentation_marks_export_filename(workspace, *, working_copy: bool = False) -> str:
    date_str = timezone.localdate().isoformat()
    base = f"FYP_Interim_Presentation_Marks_{_safe_export_slug(workspace)}_{date_str}.docx"
    return _working_copy_filename(base) if working_copy else base


def build_interim_presentation_marks_docx_bytes(workspace, *, mode: str = EXPORT_MODE_FINALIZED):
    """Build Interim Presentation Marks DOCX bytes for a workspace assessment."""
    from .document_contexts import build_interim_presentation_marks_context

    working_copy = mode == EXPORT_MODE_WORKING_COPY
    context = build_interim_presentation_marks_context(workspace, mode=mode)
    filename = interim_presentation_marks_export_filename(workspace, working_copy=working_copy)
    return render_docx_template(
        INTERIM_PRESENTATION_MARKS_TEMPLATE,
        context,
        output_filename=filename,
    )


def final_presentation_poster_marks_export_filename(workspace, *, working_copy: bool = False) -> str:
    date_str = timezone.localdate().isoformat()
    base = (
        f"FYP_Final_Presentation_Poster_Marks_{_safe_export_slug(workspace)}_{date_str}.docx"
    )
    return _working_copy_filename(base) if working_copy else base


def build_final_presentation_poster_marks_docx_bytes(workspace, *, mode: str = EXPORT_MODE_FINALIZED):
    """Build Final Presentation / Poster Marks DOCX bytes for a workspace."""
    from .document_contexts import build_final_presentation_poster_marks_context

    working_copy = mode == EXPORT_MODE_WORKING_COPY
    context = build_final_presentation_poster_marks_context(workspace, mode=mode)
    filename = final_presentation_poster_marks_export_filename(
        workspace, working_copy=working_copy
    )
    return render_docx_template(
        FINAL_PRESENTATION_POSTER_MARKS_TEMPLATE,
        context,
        output_filename=filename,
    )


def report_review_committee_marks_export_filename(workspace, *, working_copy: bool = False) -> str:
    date_str = timezone.localdate().isoformat()
    base = f"FYP_Report_Review_Committee_Marks_{_safe_export_slug(workspace)}_{date_str}.docx"
    return _working_copy_filename(base) if working_copy else base


def build_report_review_committee_marks_docx_bytes(workspace, *, mode: str = EXPORT_MODE_FINALIZED):
    """Build Report Review Committee Final Report Marks DOCX bytes."""
    from .document_contexts import build_report_review_committee_marks_context

    if not require_fyp_docx_exports_enabled():
        raise ValueError("FYP DOCX exports are disabled.")
    working_copy = mode == EXPORT_MODE_WORKING_COPY
    context = build_report_review_committee_marks_context(workspace, mode=mode)
    filename = report_review_committee_marks_export_filename(
        workspace, working_copy=working_copy
    )
    return render_docx_template(
        REPORT_REVIEW_COMMITTEE_MARKS_TEMPLATE,
        context,
        output_filename=filename,
    )


def project_group_logbook_entry_export_filename(
    logbook_entry, *, working_copy: bool = False
) -> str:
    workspace = logbook_entry.workspace
    date_str = (
        logbook_entry.entry_date.isoformat()
        if logbook_entry.entry_date
        else timezone.localdate().isoformat()
    )
    base = (
        f"FYP_Project_Group_Logbook_{_safe_export_slug(workspace)}_"
        f"Meeting_{logbook_entry.entry_no}_{date_str}.docx"
    )
    return _working_copy_filename(base) if working_copy else base


def build_project_group_logbook_entry_docx_bytes(logbook_entry, *, mode: str = EXPORT_MODE_FINALIZED):
    """Build Project Group Logbook DOCX bytes for one logbook entry."""
    from .document_contexts import build_project_group_logbook_entry_context

    if not require_fyp_docx_exports_enabled():
        raise ValueError("FYP DOCX exports are disabled.")
    working_copy = mode == EXPORT_MODE_WORKING_COPY
    context = build_project_group_logbook_entry_context(logbook_entry, mode=mode)
    filename = project_group_logbook_entry_export_filename(
        logbook_entry, working_copy=working_copy
    )
    return render_docx_template(
        PROJECT_GROUP_LOGBOOK_TEMPLATE,
        context,
        output_filename=filename,
    )


def workspace_bulk_docx_export_filename(workspace) -> str:
    date_str = timezone.localdate().isoformat()
    return f"FYP_Workspace_Documents_{_safe_export_slug(workspace)}_{date_str}.zip"


@dataclass
class BulkDocxExportResult:
    zip_bytes: bytes
    included_filenames: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)


def _try_add_docx(
    buffers: list[tuple[str, bytes]],
    included: list[str],
    skipped: list[tuple[str, str]],
    export_type: str,
    build_fn,
) -> None:
    try:
        data, filename = build_fn()
        buffers.append((filename, data))
        included.append(filename)
    except (ValueError, FileNotFoundError) as exc:
        skipped.append((export_type, str(exc)))


def build_workspace_bulk_docx_zip_bytes(workspace, user) -> BulkDocxExportResult:
    """Build a ZIP of all available workspace DOCX exports for coordinator roles."""
    from . import permissions as perm
    from .models import (
        FYPProjectFinalPresentationAssessmentStatus,
        FYPProjectInterimPresentationAssessmentStatus,
        FYPProjectLogbookEntryStatus,
        FYPProjectReportReviewStatus,
        FYPProjectSupervisorAssessmentStatus,
    )

    if not require_fyp_docx_exports_enabled():
        raise ValueError("FYP DOCX exports are disabled.")
    if not perm.user_may_export_bulk_workspace_fyp_docx(user, workspace):
        raise ValueError("You cannot download the workspace DOCX bundle.")

    buffers: list[tuple[str, bytes]] = []
    included: list[str] = []
    skipped: list[tuple[str, str]] = []

    assessment = getattr(workspace, "supervisor_assessment", None)
    if assessment is not None:
        if assessment.status == FYPProjectSupervisorAssessmentStatus.FINALIZED:
            _try_add_docx(
                buffers,
                included,
                skipped,
                SUPERVISOR_MARK_LIST_EXPORT_TYPE,
                lambda: build_supervisor_mark_list_docx_bytes(
                    workspace, mode=EXPORT_MODE_FINALIZED
                ),
            )
        else:
            _try_add_docx(
                buffers,
                included,
                skipped,
                SUPERVISOR_MARK_LIST_EXPORT_TYPE,
                lambda: build_supervisor_mark_list_docx_bytes(
                    workspace, mode=EXPORT_MODE_WORKING_COPY
                ),
            )
    else:
        skipped.append((SUPERVISOR_MARK_LIST_EXPORT_TYPE, "No supervisor assessment record."))

    interim_assessment = getattr(workspace, "interim_presentation_assessment", None)
    if (
        interim_assessment is not None
        and interim_assessment.status == FYPProjectInterimPresentationAssessmentStatus.FINALIZED
    ):
        _try_add_docx(
            buffers,
            included,
            skipped,
            INTERIM_PRESENTATION_MARKS_EXPORT_TYPE,
            lambda: build_interim_presentation_marks_docx_bytes(
                workspace, mode=EXPORT_MODE_FINALIZED
            ),
        )
    elif workspace.interim_presentation_assignments.exists():
        _try_add_docx(
            buffers,
            included,
            skipped,
            INTERIM_PRESENTATION_MARKS_EXPORT_TYPE,
            lambda: build_interim_presentation_marks_docx_bytes(
                workspace, mode=EXPORT_MODE_WORKING_COPY
            ),
        )
    else:
        skipped.append(
            (INTERIM_PRESENTATION_MARKS_EXPORT_TYPE, "No interim presentation assignment.")
        )

    final_assessment = getattr(workspace, "final_presentation_assessment", None)
    if (
        final_assessment is not None
        and final_assessment.status == FYPProjectFinalPresentationAssessmentStatus.FINALIZED
    ):
        _try_add_docx(
            buffers,
            included,
            skipped,
            FINAL_PRESENTATION_POSTER_MARKS_EXPORT_TYPE,
            lambda: build_final_presentation_poster_marks_docx_bytes(
                workspace, mode=EXPORT_MODE_FINALIZED
            ),
        )
    elif workspace.final_presentation_assignments.exists():
        _try_add_docx(
            buffers,
            included,
            skipped,
            FINAL_PRESENTATION_POSTER_MARKS_EXPORT_TYPE,
            lambda: build_final_presentation_poster_marks_docx_bytes(
                workspace, mode=EXPORT_MODE_WORKING_COPY
            ),
        )
    else:
        skipped.append(
            (FINAL_PRESENTATION_POSTER_MARKS_EXPORT_TYPE, "No final presentation assignment.")
        )

    report_review = getattr(workspace, "report_review", None)
    if report_review is not None:
        if report_review.status == FYPProjectReportReviewStatus.FINALIZED:
            _try_add_docx(
                buffers,
                included,
                skipped,
                REPORT_REVIEW_COMMITTEE_MARKS_EXPORT_TYPE,
                lambda: build_report_review_committee_marks_docx_bytes(
                    workspace, mode=EXPORT_MODE_FINALIZED
                ),
            )
        else:
            _try_add_docx(
                buffers,
                included,
                skipped,
                REPORT_REVIEW_COMMITTEE_MARKS_EXPORT_TYPE,
                lambda: build_report_review_committee_marks_docx_bytes(
                    workspace, mode=EXPORT_MODE_WORKING_COPY
                ),
            )
    else:
        skipped.append((REPORT_REVIEW_COMMITTEE_MARKS_EXPORT_TYPE, "No report review record."))

    for entry in workspace.logbook_entries.order_by("entry_no", "pk"):
        if entry.status == FYPProjectLogbookEntryStatus.REVIEWED:
            _try_add_docx(
                buffers,
                included,
                skipped,
                f"{PROJECT_GROUP_LOGBOOK_EXPORT_TYPE}_{entry.entry_no}",
                lambda entry=entry: build_project_group_logbook_entry_docx_bytes(
                    entry, mode=EXPORT_MODE_FINALIZED
                ),
            )
        else:
            _try_add_docx(
                buffers,
                included,
                skipped,
                f"{PROJECT_GROUP_LOGBOOK_EXPORT_TYPE}_{entry.entry_no}",
                lambda entry=entry: build_project_group_logbook_entry_docx_bytes(
                    entry, mode=EXPORT_MODE_WORKING_COPY
                ),
            )

    if not buffers:
        raise ValueError("No available exports for this workspace.")

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        used_names: set[str] = set()
        for filename, data in buffers:
            unique_name = filename
            if unique_name in used_names:
                stem = Path(filename).stem
                suffix = Path(filename).suffix
                counter = 2
                while f"{stem}_{counter}{suffix}" in used_names:
                    counter += 1
                unique_name = f"{stem}_{counter}{suffix}"
            used_names.add(unique_name)
            archive.writestr(unique_name, data)

    return BulkDocxExportResult(
        zip_bytes=zip_buffer.getvalue(),
        included_filenames=included,
        skipped=skipped,
    )
