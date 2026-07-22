"""Official Staff Timetable DOCX generation (COURSE-WORKSPACE-H2B-E / H2B-G).

Uses the shared CDP ``docx_template_engine`` and the official Word template under
``MEDIA_ROOT / course_workspace_templates /``. Does not use ReportLab, PDF, or
docxtpl. Top workload rows are generated from the canonical weekly workload
summary (not legacy project/committee fields).
"""

from __future__ import annotations

import io
import re
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from docx import Document
from docx.shared import Pt

from apps.cdp_builder.docx_template_engine import replace_placeholders_in_document
from apps.course_workspace.models import StaffSemesterTimetable
from apps.course_workspace.timetable_constants import (
    AUDIT_STAFF_TIMETABLE_DOCX_GENERATED,
    DAY_MON,
    DAY_SUN,
    DAY_THU,
    DAY_TUE,
    DAY_WED,
    DENSE_GRID_BLOCK_THRESHOLD,
    DOCX_NOT_APPROVED_MESSAGE,
    DOCX_ONE_PAGE_WARNING,
    DOCX_READY_HELPER,
    DOCX_TEMPLATE_MISSING_MESSAGE,
    DOCX_TOTAL_WEEKLY_LABEL,
    DOCX_UNDER_REVISION_MESSAGE,
    DOCX_WILL_GENERATE_HELPER,
    DOCX_WILL_REFRESH_HELPER,
    DOCX_WORKLOAD_OVERFLOW_WARNING,
    DOCX_PRE_SIGNATURE_WARNING,
    GRID_END_MINUTES,
    GRID_SLOT_MINUTES,
    GRID_START_MINUTES,
    LONG_COURSE_TITLE_CHARS,
    STAFF_TIMETABLE_DOCX_GENERATOR_VERSION,
    STAFF_TIMETABLE_DOCX_STAFF_NAME_FONT_PT,
    STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME,
    STATUS_APPROVED,
    STATUS_REVISION_DRAFT,
    TEMPLATE_STATIC_COURSE_ROWS,
    TEMPLATE_STATIC_WORKLOAD_SLOTS,
    WORKLOAD_OVERFLOW_ROW_THRESHOLD,
)
from apps.course_workspace.timetable_helpers import (
    build_weekly_workload_summary,
    course_line_display_label,
    iter_grid_slot_starts,
)
from apps.course_workspace.timetable_signatures import read_signature_bytes
from apps.course_workspace.timetable_services import (
    _log_timetable,
    _timetable_audit_payload,
    is_grid_placement_complete,
    user_can_view_staff_timetable,
)

DAY_PLACEHOLDER_PREFIX = {
    DAY_SUN: "sunday",
    DAY_MON: "monday",
    DAY_TUE: "tuesday",
    DAY_WED: "wednesday",
    DAY_THU: "thursday",
}

DAY_COL_INDEX = {
    DAY_SUN: 1,
    DAY_MON: 2,
    DAY_TUE: 3,
    DAY_WED: 4,
    DAY_THU: 5,
}

_COURSE_LABEL_RE = re.compile(
    r"^COURSE CODE COURSE NAME\s+\d+$",
    re.IGNORECASE,
)
_PROJECT_LABEL = "PROJECT SUPERVISION"
_COMMITTEE_LABEL = "COMMITTEE"


@dataclass(frozen=True)
class DocxGenerationEligibility:
    ok: bool
    error: str = ""
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class DocxGenerationResult:
    ok: bool
    timetable: StaffSemesterTimetable | None = None
    error: str = ""
    warnings: tuple[str, ...] = ()
    data: bytes | None = None


def get_staff_timetable_templates_dir() -> Path:
    """Settings/media-based template directory (never an absolute Windows path)."""
    return Path(settings.MEDIA_ROOT) / "course_workspace_templates"


def get_staff_timetable_output_dir() -> Path:
    return Path(settings.MEDIA_ROOT) / "course_workspace_timetables"


def resolve_staff_timetable_template_path() -> Path:
    """
    Resolve the official template under MEDIA_ROOT.

    Raises FileNotFoundError when the media template is missing.
    """
    path = get_staff_timetable_templates_dir() / STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME
    if not path.is_file():
        raise FileNotFoundError(
            f"Staff timetable template not found under MEDIA_ROOT "
            f"(course_workspace_templates/{STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME})."
        )
    return path


def template_file_exists() -> bool:
    try:
        resolve_staff_timetable_template_path()
        return True
    except FileNotFoundError:
        return False


def _format_hours(value) -> str:
    if value is None:
        return "0"
    d = Decimal(str(value))
    if d == d.to_integral():
        return str(int(d))
    return format(d.normalize(), "f").rstrip("0").rstrip(".") or "0"


def _minutes_hhmm(minutes: int) -> str:
    h, m = divmod(int(minutes), 60)
    return f"{h:02d}{m:02d}"


def grid_slot_placeholder_key(day: str, start_minutes: int, end_minutes: int) -> str:
    prefix = DAY_PLACEHOLDER_PREFIX[day]
    return f"{prefix}_{_minutes_hhmm(start_minutes)}_{_minutes_hhmm(end_minutes)}"


def _course_display_label(line, *, role_key: str | None = None) -> str:
    return course_line_display_label(line, role_key=role_key)


def _staff_position_specialization(profile) -> str:
    designation = (getattr(profile, "designation", None) or "").strip()
    specialization = (getattr(profile, "specialization", None) or "").strip()
    if designation and specialization:
        return f"{designation} / {specialization}"
    return designation or specialization


def _staff_email(profile) -> str:
    email = (getattr(profile, "email", None) or "").strip()
    if email:
        return email
    user = getattr(profile, "user", None)
    if user is not None:
        return (getattr(user, "email", None) or "").strip()
    return ""


def workload_summary_font_pt(row_count: int) -> float | None:
    """Compact font size for top workload rows as count grows (None = template default)."""
    if row_count <= 5:
        return None
    if row_count <= 8:
        return 8.0
    if row_count <= 10:
        return 7.0
    return 6.5


def collect_one_page_warnings(timetable: StaffSemesterTimetable) -> list[str]:
    """Non-blocking fidelity warnings (do not block generation)."""
    summary = build_weekly_workload_summary(timetable)
    lines = list(timetable.course_lines.select_related("course_offering__course"))
    block_count = timetable.grid_blocks.count()
    warnings: list[str] = []
    if len(summary.rows) > WORKLOAD_OVERFLOW_ROW_THRESHOLD:
        warnings.append(DOCX_WORKLOAD_OVERFLOW_WARNING)
    reasons: list[str] = []
    if len(lines) > TEMPLATE_STATIC_COURSE_ROWS:
        reasons.append("additional course rows")
    if len(lines) > 4:
        reasons.append("many course rows")
    if block_count >= DENSE_GRID_BLOCK_THRESHOLD:
        reasons.append("dense grid content")
    for line in lines:
        title = (line.course_offering.course.title or "").strip()
        if len(title) >= LONG_COURSE_TITLE_CHARS:
            reasons.append("long course title")
            break
    if reasons:
        warnings.append(DOCX_ONE_PAGE_WARNING)
    return warnings


def is_staff_timetable_docx_stale(timetable: StaffSemesterTimetable) -> bool:
    """
    True when an existing generated DOCX should be refreshed for an APPROVED timetable.

    Stale when generator version mismatches (including blank), last approval is newer
    than generation, or a captured signature is newer than generation (H2B-H).
    """
    if not timetable.generated_docx or not timetable.generated_at:
        return False
    version = (getattr(timetable, "generated_docx_version", None) or "").strip()
    if version != STAFF_TIMETABLE_DOCX_GENERATOR_VERSION:
        return True
    reviewed_at = timetable.reviewed_at
    if reviewed_at is not None and timetable.generated_at < reviewed_at:
        return True
    staff_signed = getattr(timetable, "staff_signed_at", None)
    if staff_signed is not None and timetable.generated_at < staff_signed:
        return True
    pc_signed = getattr(timetable, "pc_signed_at", None)
    if pc_signed is not None and timetable.generated_at < pc_signed:
        return True
    return False


def staff_timetable_missing_signatures_warning(
    timetable: StaffSemesterTimetable,
) -> str:
    """Non-blocking warning for approved timetables created before signature capture."""
    if timetable.status != STATUS_APPROVED:
        return ""
    has_staff = bool(getattr(timetable, "staff_signature", None))
    has_pc = bool(getattr(timetable, "pc_signature", None))
    if has_staff and has_pc:
        return ""
    return DOCX_PRE_SIGNATURE_WARNING


def staff_timetable_docx_status_helper(timetable: StaffSemesterTimetable) -> str:
    """Staff-facing helper for the approved detail Official DOCX action."""
    if timetable.status != STATUS_APPROVED:
        return ""
    if not timetable.generated_docx or not timetable.generated_at:
        return DOCX_WILL_GENERATE_HELPER
    if is_staff_timetable_docx_stale(timetable):
        return DOCX_WILL_REFRESH_HELPER
    return DOCX_READY_HELPER


def build_staff_timetable_docx_images(
    timetable: StaffSemesterTimetable,
) -> dict[str, bytes]:
    """Image placeholder payloads (empty bytes clear the placeholder safely)."""
    return {
        "staff_signature": read_signature_bytes(timetable.staff_signature) or b"",
        "pc_signature": read_signature_bytes(timetable.pc_signature) or b"",
    }


def assess_docx_generation_eligibility(
    user,
    timetable: StaffSemesterTimetable,
) -> DocxGenerationEligibility:
    """
    Generation is approved-only for all users (including superuser).

    Superuser may view any timetable, but DOCX generation still requires
    APPROVED status, complete grid placement, and a present media template.
    """
    if not user_can_view_staff_timetable(user, timetable):
        return DocxGenerationEligibility(ok=False, error="Not allowed.")
    if timetable.status != STATUS_APPROVED:
        if timetable.status == STATUS_REVISION_DRAFT or bool(timetable.generated_docx):
            return DocxGenerationEligibility(
                ok=False, error=DOCX_UNDER_REVISION_MESSAGE
            )
        return DocxGenerationEligibility(ok=False, error=DOCX_NOT_APPROVED_MESSAGE)
    if not is_grid_placement_complete(timetable):
        from apps.course_workspace.timetable_constants import GRID_INCOMPLETE_MESSAGE

        return DocxGenerationEligibility(ok=False, error=GRID_INCOMPLETE_MESSAGE)
    if not template_file_exists():
        return DocxGenerationEligibility(ok=False, error=DOCX_TEMPLATE_MISSING_MESSAGE)
    warnings = tuple(collect_one_page_warnings(timetable))
    return DocxGenerationEligibility(ok=True, warnings=warnings)


def build_staff_timetable_docx_context(timetable: StaffSemesterTimetable) -> dict[str, str]:
    profile = timetable.staff_profile
    summary = build_weekly_workload_summary(timetable)
    ctx: dict[str, str] = {
        "staff_name": (profile.name or "").strip(),
        "staff_position_specialization": _staff_position_specialization(profile),
        "office": (getattr(profile, "office", None) or "").strip(),
        "email": _staff_email(profile),
        "semester_label": (timetable.term.term_label or "").strip(),
        "department": (getattr(profile, "department", None) or "").strip(),
        "unit": (timetable.unit or getattr(profile, "unit", None) or "").strip(),
        # Legacy placeholders blanked — top table is filled structurally (H2B-G).
        "project_hours": "",
        "committee_hours": "",
        "total_contact_hours": _format_hours(summary.weekly_workload_hours_total),
        "course_contact_hours": _format_hours(summary.course_contact_hours_total),
        "weekly_workload_hours": _format_hours(summary.weekly_workload_hours_total),
        "sunday_time_in_out": (timetable.sunday_time_in_out or "").strip(),
        "monday_time_in_out": (timetable.monday_time_in_out or "").strip(),
        "tuesday_time_in_out": (timetable.tuesday_time_in_out or "").strip(),
        "wednesday_time_in_out": (timetable.wednesday_time_in_out or "").strip(),
        "thursday_time_in_out": (timetable.thursday_time_in_out or "").strip(),
    }

    for i in (1, 2):
        ctx.setdefault(f"course_{i}_hours", "")

    for day in DAY_PLACEHOLDER_PREFIX:
        for start in iter_grid_slot_starts(
            grid_start=GRID_START_MINUTES,
            grid_end=GRID_END_MINUTES,
            slot=GRID_SLOT_MINUTES,
        ):
            end = start + GRID_SLOT_MINUTES
            ctx[grid_slot_placeholder_key(day, start, end)] = ""

    for block in timetable.grid_blocks.all():
        day = block.day
        if day not in DAY_PLACEHOLDER_PREFIX:
            continue
        first = True
        for start in iter_grid_slot_starts(
            grid_start=max(block.start_minutes, GRID_START_MINUTES),
            grid_end=min(block.end_minutes, GRID_END_MINUTES),
            slot=GRID_SLOT_MINUTES,
        ):
            end = start + GRID_SLOT_MINUTES
            if end > block.end_minutes:
                break
            key = grid_slot_placeholder_key(day, start, end)
            ctx[key] = (block.label or "").strip() if first else ""
            first = False

    return ctx


def _set_cell_plain_text(
    cell,
    text: str,
    *,
    font_pt: float | None = None,
    bold: bool = False,
) -> None:
    text = str(text or "")
    if not cell.paragraphs:
        return
    for para in cell.paragraphs:
        for child in list(para._p):
            para._p.remove(child)
    run = cell.paragraphs[0].add_run(text)
    run.bold = bold
    if font_pt is not None:
        run.font.size = Pt(font_pt)


def _unique_row_cells(row):
    """Return logical cells without duplicate merged references."""
    seen = []
    out = []
    for cell in row.cells:
        tc = cell._tc
        if any(tc is prior for prior in seen):
            continue
        seen.append(tc)
        out.append(cell)
    return out


def _right_label_hours_cells(row):
    """Return (label_cell, hours_cell) for the right-side workload band."""
    logical = _unique_row_cells(row)
    if len(logical) >= 2:
        return logical[-2], logical[-1]
    if len(logical) == 1:
        return logical[0], logical[0]
    return None, None


def _find_summary_table(doc: Document):
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                upper = (cell.text or "").upper()
                stripped = (cell.text or "").strip()
                if _PROJECT_LABEL in upper or _COURSE_LABEL_RE.match(stripped):
                    return table
                if "TOTAL CONTACT HOURS" in upper or DOCX_TOTAL_WEEKLY_LABEL in upper:
                    return table
    return doc.tables[0] if doc.tables else None


def _find_grid_table(doc: Document):
    for table in doc.tables:
        if not table.rows:
            continue
        header = " ".join(c.text for c in table.rows[0].cells).upper()
        if "SUNDAY" in header and "THURSDAY" in header:
            return table
    return doc.tables[1] if len(doc.tables) > 1 else None


def _is_workload_slot_row(texts: list[str]) -> bool:
    if not texts:
        return False
    label = texts[-2] if len(texts) >= 2 else texts[0]
    label_u = (label or "").strip().upper()
    if _COURSE_LABEL_RE.match((label or "").strip()):
        return True
    if label_u == _PROJECT_LABEL or label_u == _COMMITTEE_LABEL:
        return True
    # After rewrite, non-total right labels are workload slots
    if label_u.startswith("TOTAL "):
        return False
    # Identity-only rows (department/unit) have no right label content typically
    return False


def _workload_band_indices(table) -> tuple[list[int], int | None]:
    """Return (workload_slot_row_indices, total_row_index)."""
    slot_rows: list[int] = []
    total_idx = None
    for ri, row in enumerate(table.rows):
        texts = [(c.text or "").strip() for c in _unique_row_cells(row)]
        joined_u = " | ".join(texts).upper()
        if "TOTAL CONTACT HOURS" in joined_u or DOCX_TOTAL_WEEKLY_LABEL in joined_u:
            total_idx = ri
            continue
        if _is_workload_slot_row(texts):
            slot_rows.append(ri)
            continue
        # Heuristic: right-band rows with a non-empty hours-ish last cell placeholder
        if len(texts) >= 2:
            last = texts[-1]
            label = texts[-2]
            if (
                "{{" in last
                or last.replace(".", "", 1).isdigit()
                or label.upper() in {_PROJECT_LABEL, _COMMITTEE_LABEL}
                or _COURSE_LABEL_RE.match(label)
            ):
                if not label.upper().startswith("TOTAL "):
                    slot_rows.append(ri)
    if not slot_rows and total_idx is None and len(table.rows) >= 7:
        slot_rows = [2, 3, 4, 5]
        total_idx = 6
    return slot_rows, total_idx


def _left_identity_cells(row):
    """Logical cells on the left identity side (everything except right label/hours)."""
    logical = _unique_row_cells(row)
    label_cell, hours_cell = _right_label_hours_cells(row)
    right_tcs = []
    if label_cell is not None:
        right_tcs.append(label_cell._tc)
    if hours_cell is not None:
        right_tcs.append(hours_cell._tc)
    return [
        c
        for c in logical
        if not any(c._tc is rtc for rtc in right_tcs)
    ]


def _cell_has_staff_name_placeholder(cell) -> bool:
    text = cell.text or ""
    return "staff_name" in text and "{{" in text


def _clear_duplicate_staff_name_placeholders(table, band_indices) -> None:
    """
    Extra workload rows are cloned from the first slot row and copy ``{{ staff_name }}``.
    Keep the first distinct left-band cell; clear other distinct cells only.

    Uses XML element identity (``is``), not ``id()``, because transient cell wrappers
    can reuse ``id()`` values and skip clearing cloned rows.
    """
    kept_tc = None
    for row_idx in band_indices:
        row = table.rows[row_idx]
        for cell in _left_identity_cells(row):
            if not _cell_has_staff_name_placeholder(cell):
                continue
            tc = cell._tc
            if kept_tc is None:
                kept_tc = tc
                continue
            if tc is not kept_tc:
                _set_cell_plain_text(cell, "")


def _dedupe_filled_staff_name_cells(
    doc: Document, timetable: StaffSemesterTimetable
) -> None:
    """After placeholder fill, blank any extra left-band cells that still equal staff name."""
    name = (timetable.staff_profile.name or "").strip()
    if not name:
        return
    table = _find_summary_table(doc)
    if table is None:
        return
    kept_tc = None
    for row in table.rows:
        for cell in _left_identity_cells(row):
            if (cell.text or "").strip() != name:
                continue
            tc = cell._tc
            if kept_tc is None:
                kept_tc = tc
                continue
            if tc is not kept_tc:
                _set_cell_plain_text(cell, "")


def _apply_staff_name_typography(doc: Document, timetable: StaffSemesterTimetable) -> None:
    """
    Keep the filled staff name bold and large like the official template placeholder.

    Placeholder replacement can leave the value in a small first run fragment; enforce
    typography on the unique summary-table cell that holds the staff name.
    """
    name = (timetable.staff_profile.name or "").strip()
    if not name:
        return
    table = _find_summary_table(doc)
    if table is None:
        return
    seen = []
    for row in table.rows:
        for cell in row.cells:
            tc = cell._tc
            if any(tc is prior for prior in seen):
                continue
            seen.append(tc)
            if (cell.text or "").strip() != name:
                continue
            _set_cell_plain_text(
                cell,
                name,
                font_pt=STAFF_TIMETABLE_DOCX_STAFF_NAME_FONT_PT,
                bold=True,
            )
            return


def _apply_workload_summary_rows(doc: Document, timetable: StaffSemesterTimetable) -> None:
    """
    Replace legacy course/project/committee/total right-band with dynamic
    weekly workload summary rows (H2B-G).
    """
    table = _find_summary_table(doc)
    if table is None:
        return

    summary = build_weekly_workload_summary(timetable)
    workload_rows = list(summary.rows)
    font_pt = workload_summary_font_pt(len(workload_rows))

    slot_rows, total_idx = _workload_band_indices(table)
    if total_idx is None:
        return
    if not slot_rows:
        return

    needed = len(workload_rows)
    style_row_idx = slot_rows[0]
    insert_before = table.rows[total_idx]._tr
    style_tr = table.rows[style_row_idx]._tr

    extra = max(0, needed - TEMPLATE_STATIC_WORKLOAD_SLOTS)
    for _ in range(extra):
        new_tr = deepcopy(style_tr)
        insert_before.addprevious(new_tr)

    # Contiguous band from first original slot through (new) total - 1
    first_slot = slot_rows[0]
    # total_idx shifts by `extra`
    total_idx = total_idx + extra
    band_indices = list(range(first_slot, total_idx))

    # Drop duplicated {{ staff_name }} left cells before placeholder fill.
    _clear_duplicate_staff_name_placeholders(table, band_indices)

    for offset, row_idx in enumerate(band_indices):
        row = table.rows[row_idx]
        label_cell, hours_cell = _right_label_hours_cells(row)
        if label_cell is None:
            continue
        if offset < needed:
            item = workload_rows[offset]
            _set_cell_plain_text(label_cell, item.label, font_pt=font_pt)
            _set_cell_plain_text(hours_cell, item.hours_display, font_pt=font_pt)
        else:
            _set_cell_plain_text(label_cell, "", font_pt=font_pt)
            _set_cell_plain_text(hours_cell, "", font_pt=font_pt)

    total_row = table.rows[total_idx]
    label_cell, hours_cell = _right_label_hours_cells(total_row)
    if label_cell is not None:
        _set_cell_plain_text(
            label_cell, DOCX_TOTAL_WEEKLY_LABEL, font_pt=font_pt, bold=True
        )
        _set_cell_plain_text(
            hours_cell,
            _format_hours(summary.weekly_workload_hours_total),
            font_pt=font_pt,
            bold=True,
        )


def _apply_vertical_grid_merges(doc: Document, timetable: StaffSemesterTimetable) -> None:
    """
    Vertically merge occupied half-hour cells for each grid block.

    Fidelity note: merge is best-effort; failures are swallowed so generation
    still succeeds with label-in-first-slot / blank remaining slots.
    """
    table = _find_grid_table(doc)
    if table is None:
        return
    slot_starts = iter_grid_slot_starts(
        grid_start=GRID_START_MINUTES,
        grid_end=GRID_END_MINUTES,
        slot=GRID_SLOT_MINUTES,
    )
    start_to_row = {start: idx + 1 for idx, start in enumerate(slot_starts)}

    for block in timetable.grid_blocks.all():
        col = DAY_COL_INDEX.get(block.day)
        if col is None:
            continue
        starts = [
            s
            for s in range(block.start_minutes, block.end_minutes, GRID_SLOT_MINUTES)
            if s in start_to_row
        ]
        if not starts:
            continue
        first_row = start_to_row.get(starts[0])
        last_row = start_to_row.get(starts[-1])
        if first_row is None or last_row is None or last_row <= first_row:
            continue
        try:
            cell_a = table.cell(first_row, col)
            cell_b = table.cell(last_row, col)
            cell_a.merge(cell_b)
        except Exception:
            continue


def render_staff_timetable_docx_bytes(timetable: StaffSemesterTimetable) -> bytes:
    from docx.shared import Inches

    template_path = resolve_staff_timetable_template_path()
    doc = Document(str(template_path))
    _apply_workload_summary_rows(doc, timetable)
    context = build_staff_timetable_docx_context(timetable)
    images = build_staff_timetable_docx_images(timetable)
    replace_placeholders_in_document(
        doc,
        context,
        images=images,
        image_widths={
            "staff_signature": Inches(1.35),
            "pc_signature": Inches(1.35),
        },
    )
    _dedupe_filled_staff_name_cells(doc, timetable)
    _apply_staff_name_typography(doc, timetable)
    _apply_vertical_grid_merges(doc, timetable)
    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


def _docx_filename(timetable: StaffSemesterTimetable) -> str:
    code = (timetable.staff_profile.name or "staff").strip().replace(" ", "_")
    term = (timetable.term.term_label or "term").strip().replace(" ", "_")
    return f"staff_timetable_{code}_{term}_{timetable.pk}.docx"


def generate_and_store_staff_timetable_docx(
    user,
    timetable: StaffSemesterTimetable,
) -> DocxGenerationResult:
    eligibility = assess_docx_generation_eligibility(user, timetable)
    if not eligibility.ok:
        return DocxGenerationResult(ok=False, error=eligibility.error)

    try:
        data = render_staff_timetable_docx_bytes(timetable)
    except FileNotFoundError:
        return DocxGenerationResult(ok=False, error=DOCX_TEMPLATE_MISSING_MESSAGE)
    except Exception as exc:
        return DocxGenerationResult(
            ok=False,
            error=f"Could not generate the official timetable DOCX: {exc}",
        )

    before = _timetable_audit_payload(timetable)
    filename = _docx_filename(timetable)
    with transaction.atomic():
        if timetable.generated_docx:
            timetable.generated_docx.delete(save=False)
        timetable.generated_docx.save(filename, ContentFile(data), save=False)
        timetable.generated_at = timezone.now()
        timetable.generated_by = user
        timetable.generated_docx_version = STAFF_TIMETABLE_DOCX_GENERATOR_VERSION
        timetable.save(
            update_fields=[
                "generated_docx",
                "generated_at",
                "generated_by",
                "generated_docx_version",
                "updated_at",
            ]
        )
        _log_timetable(
            user,
            AUDIT_STAFF_TIMETABLE_DOCX_GENERATED,
            timetable,
            before=before,
            after=_timetable_audit_payload(timetable),
        )

    return DocxGenerationResult(
        ok=True,
        timetable=timetable,
        warnings=eligibility.warnings,
        data=data,
    )
