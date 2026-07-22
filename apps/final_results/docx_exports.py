from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from django.conf import settings

from apps.final_results.charts import (
    render_component_averages_bar_chart_png,
    render_grade_distribution_bar_chart_png,
    stack_pngs_horizontally,
)
from apps.final_results.smr_docx_tables import (
    SMR_STUDENT_MARKS_TABLE_MARKER,
    post_render_inject_smr_student_marks_table,
    smr_component_averages_chart_rows_for_docx,
)

LEGACY_OFFICIAL_SMR_TEMPLATE = "merged_report.docx.docx"
# Landscape SMR printable text width (14400 twips ≈ 10 in), aligned with student marks table.
SMR_DOCX_CONTENT_WIDTH_MM = 254
SMR_GRADE_CHART_DISPLAY_HEIGHT_MM = 95
SMR_GRADE_CHART_PANEL_WIDTH_PX = 820
SMR_GRADE_CHART_PANEL_HEIGHT_PX = 600
SMR_COMPONENT_CHART_INLINE_MM = 170
SMR_COMPONENT_CHART_FONT_SCALE = 1.35


def resolve_official_smr_template_path() -> Path | None:
    """
    Resolve the official Student Marks Report DOCX template.

    Prefers FINAL_RESULTS_OFFICIAL_SMR_TEMPLATE (canonical), then legacy
    media/final_results/merged_report.docx.docx for backward compatibility.
    """
    configured = Path(getattr(settings, "FINAL_RESULTS_OFFICIAL_SMR_TEMPLATE", "") or "")
    if not configured.is_absolute():
        configured = Path(settings.BASE_DIR) / configured
    legacy = Path(settings.MEDIA_ROOT) / "final_results" / LEGACY_OFFICIAL_SMR_TEMPLATE
    for candidate in (configured, legacy):
        if candidate.exists():
            return candidate
    return None


def _inline_signature_from_field(tpl, field_file, *, width_mm: float = 35):
    """Build docxtpl ``InlineImage`` from an ``ImageField`` file, or ``None`` if absent."""
    from docxtpl import InlineImage
    from docx.shared import Mm

    if not field_file:
        return None
    try:
        field_file.open("rb")
        try:
            data = field_file.read()
        finally:
            field_file.close()
    except Exception:
        return None
    if not data:
        return None
    return InlineImage(tpl, io.BytesIO(data), width=Mm(width_mm))


def _apply_ac_verifier_render_rules(context: dict[str, Any]) -> dict[str, Any]:
    """Blank legacy AC verifier placeholders when the offering did not use the AC stage."""
    out = {**context}
    if out.get("show_ac_verifier_block"):
        return out
    for key in (
        "ac_verifier_signature_name",
        "ac_verifier_signature_date",
        "ac_verifier_signature_role",
        "ac_verifier_signature_image",
    ):
        out[key] = ""
    return out


def _attach_signature_images(tpl, context: dict[str, Any], offering) -> dict[str, Any]:
    """Add ``InlineImage`` for each captured signature; empty string when none (no image run in Word)."""
    out = {**context}
    for key, file_field in (
        ("lecturer_signature_image", offering.lecturer_signature_image),
        ("ac_verifier_signature_image", offering.ac_verifier_signature_image),
        ("pc_signature_image", offering.pc_signature_image),
        ("hou_signature_image", offering.hou_signature_image),
    ):
        img = _inline_signature_from_field(tpl, file_field)
        out[key] = img if img is not None else ""
    return out


def _attach_component_averages_chart(tpl, context: dict[str, Any]) -> dict[str, Any]:
    """Inject ``smr_component_averages_chart`` InlineImage when insight data exists."""
    from docxtpl import InlineImage
    from docx.shared import Mm

    out = {**context}
    chart_data = out.get("smr_component_averages_chart_data") or {}
    if not chart_data.get("has_data"):
        out["smr_component_averages_chart"] = ""
        return out

    rows = smr_component_averages_chart_rows_for_docx(chart_data)
    if not rows:
        out["smr_component_averages_chart"] = ""
        return out

    png = render_component_averages_bar_chart_png(
        rows=rows,
        title=str(chart_data.get("title") or "Component averages"),
        subtitle=str(
            chart_data.get("subtitle")
            or "Component average marks across entered theory and lab components."
        ),
        width=1100,
        font_scale=SMR_COMPONENT_CHART_FONT_SCALE,
    )
    if not png:
        out["smr_component_averages_chart"] = ""
        return out

    out["smr_component_averages_chart"] = InlineImage(
        tpl, io.BytesIO(png), width=Mm(SMR_COMPONENT_CHART_INLINE_MM)
    )
    return out


def render_student_marks_report_docx(
    *,
    template_path: Path,
    context: dict[str, Any],
    offering=None,
) -> bytes:
    """
    Render Student Marks Report DOCX from docxtpl template.

    Context should come from build_student_marks_report_context(offering)["docx"].

    When ``offering`` is passed, signature image placeholders are attached:
      lecturer_signature_image, ac_verifier_signature_image,
      pc_signature_image, hou_signature_image

    Missing signatures are rendered as empty text so Word does not reserve space for a
    placeholder image; use ``{% if lecturer_signature_image %}…{% endif %}`` in the
    template if you need to hide entire rows or cells.

    ``smr_student_marks_table`` uses ``{{p smr_student_marks_table}}`` with a paragraph
    marker replaced post-render by a native Word table (docxcompose/subdoc not available).
    """
    if not template_path.exists():
        raise FileNotFoundError(f"Student Marks Report template not found: {template_path}")
    try:
        from docxtpl import DocxTemplate, InlineImage
        from docx.shared import Mm
    except ImportError as e:
        raise ImportError(
            "Student Marks Report DOCX export requires docxtpl. Add docxtpl to requirements and rebuild."
        ) from e

    tpl = DocxTemplate(str(template_path))
    ctx = _apply_ac_verifier_render_rules(dict(context))
    smr_rows = list(ctx.get("smr_student_marks_rows") or [])
    ctx["smr_student_marks_table"] = SMR_STUDENT_MARKS_TABLE_MARKER

    detailed_rows = ctx.get("grade_distribution_rows_detailed") or []
    grouped_rows = ctx.get("grade_distribution_rows_grouped") or []
    if detailed_rows and grouped_rows:
        # Side-by-side pair; fonts sized for fixed printed mm (width + height on InlineImage).
        grade_chart_gap_px = 16
        panel_w = SMR_GRADE_CHART_PANEL_WIDTH_PX
        panel_h = SMR_GRADE_CHART_PANEL_HEIGHT_PX
        detailed_png = render_grade_distribution_bar_chart_png(
            rows=detailed_rows,
            title="Grade distribution (detailed)",
            width=panel_w,
            height=panel_h,
            display_height_mm=SMR_GRADE_CHART_DISPLAY_HEIGHT_MM,
        )
        grouped_png = render_grade_distribution_bar_chart_png(
            rows=grouped_rows,
            title="Grade distribution (grouped)",
            width=panel_w,
            height=panel_h,
            display_height_mm=SMR_GRADE_CHART_DISPLAY_HEIGHT_MM,
        )
        combined = stack_pngs_horizontally([detailed_png, grouped_png], gap=grade_chart_gap_px)
        if combined:
            ctx = {
                **ctx,
                "grade_distribution_chart": InlineImage(
                    tpl,
                    io.BytesIO(combined),
                    width=Mm(SMR_DOCX_CONTENT_WIDTH_MM),
                    height=Mm(SMR_GRADE_CHART_DISPLAY_HEIGHT_MM),
                ),
            }

    ctx = _attach_component_averages_chart(tpl, ctx)

    if offering is not None:
        ctx = _attach_signature_images(tpl, ctx, offering)

    tpl.render(ctx)
    buf = io.BytesIO()
    tpl.save(buf)
    body = buf.getvalue()
    if smr_rows:
        body = post_render_inject_smr_student_marks_table(body, smr_rows)
    return body
