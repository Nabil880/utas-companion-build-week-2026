"""
Student Marks Report insight charts (on-page only, CGA-S3B / CGA-H2-1).

Component averages bar chart only; grade distribution and status donuts removed per HoU.
"""
from __future__ import annotations

from decimal import Decimal

from apps.final_results.calculations import (
    ComputedResultRow,
    get_active_theory_components,
    row_has_lab_gaps,
)
from apps.final_results.services import ensure_assessment_scheme

EMPTY_CHART_MESSAGE = "Not enough completed marks to show this chart."


def _bar_width_percent(value: Decimal, maximum: Decimal) -> str:
    if maximum <= 0:
        return "0"
    p = (value * Decimal("100")) / maximum
    capped = min(p, Decimal("100"))
    return str(int(capped.quantize(Decimal("1"))))


def _component_average_bar(
    offering,
    *,
    result_rows: list[ComputedResultRow],
) -> dict:
    scheme = ensure_assessment_scheme(offering)
    active_theory = get_active_theory_components(scheme)
    theory_labels = {c.label for c in active_theory}
    theory_items = ((scheme.get("components") or {}).get("theory") or {}).get("items") or {}
    lab_items = (((scheme.get("components") or {}).get("lab") or {}).get("items") or {})
    lab_enabled = bool(scheme.get("lab_enabled")) and bool(
        ((scheme.get("components") or {}).get("lab") or {}).get("enabled")
    )

    roster = list(
        offering.roster_entries.select_related("theory_marks", "lab_marks")
        .order_by("section_number", "student_number", "id")
    )
    result_by_id = {r.roster_entry.id: r for r in result_rows}

    bar_rows: list[dict] = []
    has_data = False

    for component in active_theory:
        cfg = theory_items.get(component.key) or {}
        try:
            max_mark = Decimal(str(cfg.get("weight") or "0"))
        except Exception:
            max_mark = Decimal("0")
        values: list[Decimal] = []
        for entry in roster:
            tm = getattr(entry, "theory_marks", None)
            raw = getattr(tm, component.field_name, None) if tm else None
            if raw is not None:
                values.append(Decimal(raw))
        if not values:
            continue
        has_data = True
        avg = sum(values, Decimal("0")) / Decimal(len(values))
        avg_q = avg.quantize(Decimal("0.01"))
        bar_rows.append(
            {
                "label": component.label,
                "value_display": str(avg_q),
                "max_display": str(max_mark.quantize(Decimal("0.01"))) if max_mark else "—",
                "included_count": len(values),
                "percent": _bar_width_percent(avg_q, max_mark) if max_mark > 0 else "0",
            }
        )

    if lab_enabled:
        lab_values: list[Decimal] = []
        for entry in roster:
            computed = result_by_id.get(entry.id)
            if computed is None or row_has_lab_gaps(computed, theory_labels):
                continue
            lab_values.append(computed.lab_total)
        if lab_values:
            has_data = True
            try:
                lab_max = Decimal(str((lab_items.get("lab_total") or {}).get("weight") or "0"))
            except Exception:
                lab_max = Decimal("0")
            avg = sum(lab_values, Decimal("0")) / Decimal(len(lab_values))
            avg_q = avg.quantize(Decimal("0.01"))
            bar_rows.append(
                {
                    "label": "Lab average",
                    "value_display": str(avg_q),
                    "max_display": str(lab_max.quantize(Decimal("0.01"))) if lab_max else "—",
                    "included_count": len(lab_values),
                    "percent": _bar_width_percent(avg_q, lab_max) if lab_max > 0 else "0",
                }
            )

    return {
        "title": "Component averages",
        "has_data": has_data,
        "empty_message": EMPTY_CHART_MESSAGE,
        "rows": bar_rows,
    }


def build_student_marks_report_insights_context(
    offering,
    *,
    result_rows: list[ComputedResultRow] | None = None,
    grade_distribution_rows: list[dict] | None = None,
) -> dict:
    from apps.final_results.calculations import calculate_offering_results

    if result_rows is None:
        result_rows = calculate_offering_results(offering)

    charts = {
        "component_average_bar_chart": _component_average_bar(offering, result_rows=result_rows),
    }
    return {
        "subtitle": "Component average marks across entered theory and lab components.",
        "charts": charts,
    }
