from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Literal, Tuple


IncludedFor = Literal["MID", "FINAL", "MID_AND_FINAL"]
TemplateUsedFor = Literal["MID", "FINAL"]


@dataclass
class CloInput:
    clo_no: str
    clo_text: str
    contact_hours: float
    included_for: IncludedFor


@dataclass
class CloCalculation:
    mid_weightage_exact: Optional[float]
    mid_marks_exact: Optional[float]
    mid_marks_display: Optional[int]
    final_weightage_exact: Optional[float]
    final_marks_exact: Optional[float]
    final_marks_display: Optional[int]


@dataclass
class ModerationTotals:
    total_contact_hours: float
    total_mid_weightage: float
    total_mid_marks_exact: float
    total_mid_marks_display: int
    total_final_weightage: Optional[float]
    total_final_marks_exact: Optional[float]
    total_final_marks_display: Optional[int]


@dataclass
class MappingRowInput:
    question_type: str
    section_label: str
    question_no: str
    clo_no: str
    cognitive_level: str
    marks: float


def _distribute_to_exact_total(exact_values: List[float], total: int) -> List[int]:
    """
    Given a list of non-negative exact floats and a target integer total, return integer allocations
    that sum exactly to total, using largest fractional remainder first.
    """
    if total < 0:
        raise ValueError("total must be non-negative")
    if not exact_values:
        return [0] * 0

    bases = [int(v) if v > 0 else 0 for v in exact_values]
    sum_base = sum(bases)
    remainder = total - sum_base

    # If sum_base > total (degenerate), fallback to proportional scaling then redistribute
    if remainder < 0:
        scale = total / sum_base if sum_base > 0 else 0
        exact_scaled = [v * scale for v in exact_values]
        bases = [int(v) if v > 0 else 0 for v in exact_scaled]
        sum_base = sum(bases)
        remainder = total - sum_base

    if remainder <= 0:
        return bases

    # Fractional parts for tie-breaking
    fracs = [(i, exact_values[i] - bases[i]) for i in range(len(exact_values))]
    fracs.sort(key=lambda x: x[1], reverse=True)

    out = bases[:]
    idx = 0
    while remainder > 0 and idx < len(fracs):
        i = fracs[idx][0]
        out[i] += 1
        remainder -= 1
        idx += 1
    return out


def calculate_course_outcomes(
    template_used_for: TemplateUsedFor,
    mid_marks_total: int,
    final_marks_total: int,
    clos: List[CloInput],
) -> Tuple[List[CloCalculation], ModerationTotals]:
    """
    Apply workbook-compatible MID and FINAL logic to a list of CLO rows.

    Returns per-CLO calculations and totals.
    """
    # Filter valid CLOs (positive contact hours and non-empty text)
    valid_indices = [
        i
        for i, clo in enumerate(clos)
        if clo.clo_text and clo.contact_hours is not None and clo.contact_hours > 0
    ]

    # MID calculations
    mid_eligible = [
        i
        for i in valid_indices
        if clos[i].included_for in ("MID", "MID_AND_FINAL")
    ]
    total_mid_contact = sum(clos[i].contact_hours for i in mid_eligible)

    mid_weightages = [0.0] * len(clos)
    mid_exact_marks = [0.0] * len(clos)

    if total_mid_contact > 0:
        for i in mid_eligible:
            w = clos[i].contact_hours / total_mid_contact
            mid_weightages[i] = w
            mid_exact_marks[i] = w * mid_marks_total

    # FINAL calculations: only CLOs with Included for = FINAL or MID & FINAL
    final_eligible = [
        i
        for i in valid_indices
        if clos[i].included_for in ("FINAL", "MID_AND_FINAL")
    ]
    final_indices = final_eligible
    total_final_contact = sum(clos[i].contact_hours for i in final_indices) if final_indices else 0.0

    final_weightages = [0.0] * len(clos)
    provisional_final = [0.0] * len(clos)
    residuals = [0.0] * len(clos)
    final_exact_marks = [0.0] * len(clos)

    if template_used_for == "FINAL" and total_final_contact > 0:
        for i in final_indices:
            w = clos[i].contact_hours / total_final_contact
            final_weightages[i] = w
            provisional_final[i] = w * final_marks_total
            residuals[i] = provisional_final[i] - mid_exact_marks[i]
        total_residual = sum(r for r in residuals if r > 0)
        if total_residual > 0:
            for i in final_indices:
                r = max(residuals[i], 0.0)
                final_exact_marks[i] = (r / total_residual) * final_marks_total

    # Convert exact marks to display ints with exact totals
    mid_display = None
    final_display = None
    if total_mid_contact > 0 and mid_marks_total > 0:
        mid_display = _distribute_to_exact_total(
            [mid_exact_marks[i] for i in mid_eligible], mid_marks_total
        )
    if (
        template_used_for == "FINAL"
        and total_final_contact > 0
        and final_marks_total > 0
    ):
        final_display = _distribute_to_exact_total(
            [final_exact_marks[i] for i in final_indices], final_marks_total
        )

    # Map back display arrays into full index space
    mid_display_full = [None] * len(clos)
    if mid_display is not None:
        for pos, i in enumerate(mid_eligible):
            mid_display_full[i] = mid_display[pos]

    final_display_full = [None] * len(clos)
    if final_display is not None:
        for pos, i in enumerate(final_indices):
            final_display_full[i] = final_display[pos]

    # Build per-CLO calculations
    results: List[CloCalculation] = []
    for i in range(len(clos)):
        mw = mid_weightages[i] if total_mid_contact > 0 and i in mid_eligible else None
        mm = mid_exact_marks[i] if mw is not None else None
        md = mid_display_full[i]
        fw = (
            final_weightages[i]
            if template_used_for == "FINAL" and total_final_contact > 0 and i in final_indices
            else None
        )
        fm = final_exact_marks[i] if fw is not None else None
        fd = final_display_full[i]
        results.append(
            CloCalculation(
                mid_weightage_exact=mw,
                mid_marks_exact=mm,
                mid_marks_display=md,
                final_weightage_exact=fw,
                final_marks_exact=fm,
                final_marks_display=fd,
            )
        )

    total_contact = sum(clos[i].contact_hours for i in valid_indices)
    total_mid_weight = sum(mid_weightages[i] for i in mid_eligible)
    total_mid_exact = sum(mid_exact_marks[i] for i in mid_eligible)
    total_mid_disp = sum(v for v in mid_display_full if isinstance(v, int)) if mid_display_full else 0

    total_final_weight = (
        sum(final_weightages[i] for i in final_indices)
        if template_used_for == "FINAL"
        else None
    )
    total_final_exact = (
        sum(final_exact_marks[i] for i in final_indices)
        if template_used_for == "FINAL"
        else None
    )
    total_final_disp = (
        sum(v for v in final_display_full if isinstance(v, int))
        if template_used_for == "FINAL"
        else None
    )

    totals = ModerationTotals(
        total_contact_hours=total_contact,
        total_mid_weightage=total_mid_weight,
        total_mid_marks_exact=total_mid_exact,
        total_mid_marks_display=total_mid_disp,
        total_final_weightage=total_final_weight,
        total_final_marks_exact=total_final_exact,
        total_final_marks_display=total_final_disp,
    )

    return results, totals


COGNITIVE_LOTS = {"REMEMBER", "UNDERSTAND"}
COGNITIVE_HOTS = {"APPLY", "ANALYZE", "EVALUATE", "CREATE"}


def calculate_mapping_matrix_cognitive_summary(rows: List[MappingRowInput]) -> dict:
    buckets = {
        "REMEMBER": 0.0,
        "UNDERSTAND": 0.0,
        "APPLY": 0.0,
        "ANALYZE": 0.0,
        "EVALUATE": 0.0,
        "CREATE": 0.0,
    }
    for r in rows:
        if r.cognitive_level in buckets:
            buckets[r.cognitive_level] += float(r.marks)

    remember = buckets["REMEMBER"]
    understand = buckets["UNDERSTAND"]
    apply_ = buckets["APPLY"]
    analyze = buckets["ANALYZE"]
    evaluate = buckets["EVALUATE"]
    create = buckets["CREATE"]

    lots = remember + understand
    hots = apply_ + analyze + evaluate + create
    total = lots + hots or 1.0

    lots_ratio = lots / total
    hots_ratio = hots / total

    return {
        "rememberMarks": remember,
        "understandMarks": understand,
        "applyMarks": apply_,
        "analyzeMarks": analyze,
        "evaluateMarks": evaluate,
        "createMarks": create,
        "lotsMarks": lots,
        "hotsMarks": hots,
        "totalMarks": total,
        "lotsRatio": lots_ratio,
        "hotsRatio": hots_ratio,
    }


def calculate_lots_hots_targets(level: str) -> Tuple[float, float]:
    level_norm = (level or "").strip().upper()
    if "BACHELOR" in level_norm:
        return 0.30, 0.70
    if "ADVANCED DIPLOMA" in level_norm:
        return 0.35, 0.65
    if "DIPLOMA SECOND YEAR" in level_norm:
        return 0.40, 0.60
    return 0.50, 0.50


def calculate_mapping_matrix_clo_summary(
    clos,
    rows: List[MappingRowInput],
) -> List[dict]:
    clo_map = {f"CLO{c.clo_no}": c for c in clos if c.clo_no}
    summary: List[dict] = []

    for label, clo in clo_map.items():
        total = lots = hots = 0.0
        for r in rows:
            if r.clo_no == label:
                m = float(r.marks)
                total += m
                if r.cognitive_level in COGNITIVE_LOTS:
                    lots += m
                else:
                    hots += m
        summary.append(
            {
                "cloNo": label,
                "totalMarks": total,
                "lotsMarks": lots,
                "hotsMarks": hots,
            }
        )
    return summary


def build_tos_preview(
    template_used_for: TemplateUsedFor,
    level: str,
    clos,
    rows: List[MappingRowInput],
    mid_marks_total: int,
    final_marks_total: int,
) -> dict:
    cog = calculate_mapping_matrix_cognitive_summary(rows)
    target_lots, target_hots = calculate_lots_hots_targets(level)
    clo_summary = calculate_mapping_matrix_clo_summary(clos, rows)

    tos_rows = []
    for clo in clos:
        label = f"CLO{clo.clo_no}"
        row_s = next((r for r in clo_summary if r["cloNo"] == label), None) or {
            "totalMarks": 0.0,
            "lotsMarks": 0.0,
            "hotsMarks": 0.0,
        }

        if template_used_for == "MID":
            weight_pct = clo.mid_weightage_exact or 0.0
            weighted_marks = clo.mid_marks_display or 0
            total_marks = mid_marks_total
        else:
            weight_pct = clo.final_weightage_exact or 0.0
            weighted_marks = clo.final_marks_display or 0
            total_marks = final_marks_total

        tos_rows.append(
            {
                "cloNo": label,
                "cloText": clo.clo_text,
                "weightagePct": weight_pct,
                "weightedMarks": weighted_marks,
                "actualAllottedMarks": row_s["totalMarks"],
                "lotsMarks": row_s["lotsMarks"],
                "hotsMarks": row_s["hotsMarks"],
                "examTotalMarks": total_marks,
            }
        )

    return {
        "rows": tos_rows,
        "cognitiveSummary": {
            **cog,
            "targetLotsRatio": target_lots,
            "targetHotsRatio": target_hots,
        },
    }

