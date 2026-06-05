"""
CDP AI Review v3 — staged evidence validators and synthesis renderers (Phase AI-5A).
"""

from __future__ import annotations

import copy
from typing import Any

from .ai_review_v2_schema import (
    APPROVER_CHECKLIST_KEYS,
    APPROVER_RECOMMENDATIONS,
    APPROVER_RISK_LEVELS,
    CHECKLIST_ALLOWED,
    CREATOR_CHECKLIST_KEYS,
    CREATOR_FORBIDDEN_PHRASES,
    CREATOR_IMPROVEMENT_PRIORITY,
    CREATOR_IMPROVEMENT_SEVERITIES,
    RETURN_REMARKS_MIN_LEN,
    normalize_checklist_value,
)

THEORY_ROW_EVIDENCE_VERSION = "cdp_ai_theory_row_evidence_v1"
PRACTICAL_ROW_EVIDENCE_VERSION = "cdp_ai_practical_row_evidence_v1"
ASSESSMENT_ALIGNMENT_VERSION = "cdp_ai_assessment_alignment_v1"
RESOURCE_SUITABILITY_VERSION = "cdp_ai_resource_suitability_v1"
CREATOR_REVIEW_V3_VERSION = "cdp_ai_creator_review_v3"
APPROVER_REVIEW_V3_VERSION = "cdp_ai_approver_review_v3"
BUNDLE_VERSION = "cdp_ai_review_v3_bundle"

EVIDENCE_STRENGTH = frozenset({"strong", "adequate", "weak", "missing"})
OVERCLAIM_RISK = frozenset({"none", "low", "medium", "high"})
ROW_VERDICT = frozenset({"acceptable", "needs_clarification", "needs_revision"})
ASSESSMENT_TYPE = frozenset({"theory", "practical", "unclear"})
ALIGNMENT_STATUS = frozenset({"aligned", "partially_aligned", "weakly_aligned", "unclear"})
GAP_TYPE = frozenset(
    {
        "missing_assessment_method",
        "assessment_not_in_plan",
        "clo_not_assessed",
        "vague_assessment",
        "theory_practical_mismatch",
        "other",
    }
)
CLO_COVERAGE_STATUS = frozenset({"clearly_assessed", "partially_assessed", "weakly_assessed", "not_visible"})
RESOURCE_AREA = frozenset(
    {
        "textbooks",
        "books",
        "web",
        "software",
        "hardware",
        "topic_support",
        "practical_support",
        "references",
        "general",
    }
)

_RESOURCE_AREA_ALIASES: dict[str, str] = {
    "textbook": "textbooks",
    "textbooks": "textbooks",
    "book": "books",
    "books": "books",
    "reading": "books",
    "readings": "books",
    "web": "web",
    "website": "web",
    "websites": "web",
    "online": "web",
    "digital": "web",
    "software": "software",
    "hardware": "hardware",
    "equipment": "hardware",
    "lab_equipment": "hardware",
    "topic_support": "topic_support",
    "topic": "topic_support",
    "practical_support": "practical_support",
    "practical": "practical_support",
    "lab": "practical_support",
    "references": "references",
    "reference": "references",
    "reference_currency": "references",
    "reference_materials": "references",
    "reference_material": "references",
    "citations": "references",
    "literature": "books",
    "general": "general",
    "other": "general",
    "resources": "general",
    "resource": "general",
}
SYNTHESIS_AREA = frozenset(
    {
        "theory_weekly_plan",
        "practical_weekly_plan",
        "clo_coverage",
        "ga_mapping",
        "methods_assessment_alignment",
        "assessment_plan",
        "resources",
    }
)

_SYNTHESIS_AREA_ALIASES: dict[str, str] = {
    "theory_weekly_plan": "theory_weekly_plan",
    "theory": "theory_weekly_plan",
    "theory_row_evidence": "theory_weekly_plan",
    "theory_evidence": "theory_weekly_plan",
    "practical_weekly_plan": "practical_weekly_plan",
    "practical": "practical_weekly_plan",
    "practical_row_evidence": "practical_weekly_plan",
    "practical_evidence": "practical_weekly_plan",
    "clo_coverage": "clo_coverage",
    "clo": "clo_coverage",
    "ga_mapping": "ga_mapping",
    "ga": "ga_mapping",
    "methods_assessment_alignment": "methods_assessment_alignment",
    "assessment_alignment": "methods_assessment_alignment",
    "assessment_plan": "assessment_plan",
    "assessment": "assessment_plan",
    "resources": "resources",
    "resource_suitability": "resources",
    "resource": "resources",
    "references": "resources",
    "reference_resource_suitability": "resources",
}
WEEKLY_SECTION = frozenset({"theory", "practical"})
# Priority row cards may cite weekly rows or cross-cutting assessment/resource issues.
PRIORITY_ROW_SECTION = frozenset({"theory", "practical", "assessment", "resources", "general"})

_PRIORITY_ROW_SECTION_ALIASES: dict[str, str] = {
    "theory": "theory",
    "practical": "practical",
    "assessment": "assessment",
    "assessment_plan": "assessment",
    "methods_assessment_alignment": "assessment",
    "resources": "resources",
    "references": "resources",
    "reference": "resources",
    "general": "general",
    "overall": "general",
    "theory_weekly_plan": "theory",
    "practical_weekly_plan": "practical",
    "clo_coverage": "general",
    "ga_mapping": "general",
}


class CDPAIReviewV3ValidationError(Exception):
    """Raised when CDP AI Review v3 JSON fails validation."""


def _fail(msg: str) -> None:
    raise CDPAIReviewV3ValidationError(msg)


def _require_str(data: dict[str, Any], key: str) -> str:
    v = data.get(key)
    if not isinstance(v, str) or not v.strip():
        _fail(f"Field {key!r} must be a non-empty string.")
    return v


def _require_str_allow_empty(data: dict[str, Any], key: str) -> str:
    v = data.get(key)
    if not isinstance(v, str):
        _fail(f"Field {key!r} must be a string.")
    return v


def _require_enum(value: Any, *, field: str, allowed: frozenset[str]) -> str:
    v = str(value or "").strip().lower()
    if v not in allowed:
        _fail(f"Field {field!r} must be one of {sorted(allowed)}; got {value!r}.")
    return v


_ALIGNMENT_STATUS_ALIASES: dict[str, str] = {
    "aligned": "aligned",
    "partially_aligned": "partially_aligned",
    "partial": "partially_aligned",
    "partial_alignment": "partially_aligned",
    "weakly_aligned": "weakly_aligned",
    "weak": "weakly_aligned",
    "weak_alignment": "weakly_aligned",
    "misaligned": "weakly_aligned",
    "not_aligned": "weakly_aligned",
    "unclear": "unclear",
    "not_visible": "unclear",
    "missing": "unclear",
    "unknown": "unclear",
}

_ASSESSMENT_TYPE_ALIASES: dict[str, str] = {
    "theory": "theory",
    "practical": "practical",
    "unclear": "unclear",
    "unknown": "unclear",
    "mixed": "unclear",
}

_CLO_COVERAGE_ALIASES: dict[str, str] = {
    "clearly_assessed": "clearly_assessed",
    "clear": "clearly_assessed",
    "pass": "clearly_assessed",
    "partially_assessed": "partially_assessed",
    "partial": "partially_assessed",
    "weakly_assessed": "weakly_assessed",
    "weak": "weakly_assessed",
    "fail": "weakly_assessed",
    "not_visible": "not_visible",
    "not visible": "not_visible",
    "unclear": "not_visible",
    "missing": "not_visible",
}


def _normalize_alignment_status(value: Any, *, field: str) -> str:
    raw = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    normalized = _ALIGNMENT_STATUS_ALIASES.get(raw, raw if raw in ALIGNMENT_STATUS else "")
    if not normalized:
        _fail(f"Field {field!r} must be one of {sorted(ALIGNMENT_STATUS)}; got {value!r}.")
    return normalized


def _normalize_assessment_type(value: Any, *, field: str) -> str:
    raw = str(value or "").strip().lower().replace(" ", "_")
    normalized = _ASSESSMENT_TYPE_ALIASES.get(raw, raw if raw in ASSESSMENT_TYPE else "")
    if not normalized:
        _fail(f"Field {field!r} must be one of {sorted(ASSESSMENT_TYPE)}; got {value!r}.")
    return normalized


def _normalize_clo_coverage_status(value: Any, *, field: str) -> str:
    raw = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    normalized = _CLO_COVERAGE_ALIASES.get(raw, raw if raw in CLO_COVERAGE_STATUS else "")
    if not normalized:
        _fail(f"Field {field!r} must be one of {sorted(CLO_COVERAGE_STATUS)}; got {value!r}.")
    return normalized


def _normalize_synthesis_area(value: Any, *, field: str) -> str:
    raw = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    while "__" in raw:
        raw = raw.replace("__", "_")
    normalized = _SYNTHESIS_AREA_ALIASES.get(raw, raw if raw in SYNTHESIS_AREA else "")
    if not normalized:
        _fail(
            f"Field {field!r} must be one of {sorted(SYNTHESIS_AREA)} "
            f"(not pipeline stage names like resource_suitability); got {value!r}."
        )
    return normalized


def _normalize_resource_area(value: Any, *, field: str) -> str:
    raw = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    while "__" in raw:
        raw = raw.replace("__", "_")
    normalized = _RESOURCE_AREA_ALIASES.get(raw, raw if raw in RESOURCE_AREA else "")
    if not normalized:
        _fail(
            f"Field {field!r} must be one of {sorted(RESOURCE_AREA)} "
            f"(e.g. reference currency→references); got {value!r}."
        )
    return normalized


def _normalize_priority_row_section(value: Any, *, field: str) -> str:
    raw = str(value or "").strip().lower().replace(" ", "_")
    normalized = _PRIORITY_ROW_SECTION_ALIASES.get(raw, raw if raw in PRIORITY_ROW_SECTION else "")
    if not normalized:
        _fail(
            f"Field {field!r} must be one of {sorted(PRIORITY_ROW_SECTION)} "
            f"(common aliases: assessment_plan→assessment, references→resources); got {value!r}."
        )
    return normalized


def _require_list_of_str(data: dict[str, Any], key: str, *, min_len: int = 0) -> list[str]:
    v = data.get(key)
    if not isinstance(v, list):
        _fail(f"Field {key!r} must be a list.")
    out: list[str] = []
    for i, item in enumerate(v):
        if not isinstance(item, str):
            _fail(f"Field {key!r}[{i}] must be a string.")
        out.append(item)
    if len(out) < min_len:
        _fail(f"Field {key!r} must have at least {min_len} item(s).")
    return out


def _collect_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            out.extend(_collect_strings(v))
    elif isinstance(obj, list):
        for el in obj:
            out.extend(_collect_strings(el))
    return out


def _scan_creator_forbidden_phrases(data: dict[str, Any]) -> None:
    joined = "\n".join(_collect_strings(data)).lower()
    for phrase in CREATOR_FORBIDDEN_PHRASES:
        if phrase in joined:
            _fail(f"Creator-facing text must not contain the phrase {phrase!r}.")


def _validate_checklist(raw: Any, *, keys: tuple[str, ...]) -> dict[str, str]:
    if not isinstance(raw, dict):
        _fail("checklist must be an object.")
    out: dict[str, str] = {}
    for key in keys:
        if key not in raw:
            _fail(f"checklist missing required key {key!r}.")
        out[key] = normalize_checklist_value(raw[key])
    extra = set(raw.keys()) - set(keys)
    if extra:
        _fail(f"checklist has unknown keys: {sorted(extra)}.")
    return out


def _theory_row_placeholder(row_index: int, source: dict[str, Any]) -> dict[str, Any]:
    week_no = str(source.get("week_no") or row_index + 1)
    topic = str(source.get("topic") or f"Week {week_no}")
    return {
        "row_index": row_index,
        "week_no": week_no,
        "topic": topic,
        "claimed_clos": str(source.get("clos_covered") or ""),
        "claimed_gas": str(source.get("gas_covered") or ""),
        "clo_alignment": "weak",
        "ga_alignment": "weak",
        "methods_evidence": "weak",
        "assessment_evidence": "weak",
        "overclaim_risk": "medium",
        "row_verdict": "needs_clarification",
        "specific_issue": "This weekly row was omitted from the AI row review; verify the plan manually.",
        "required_improvement": "Confirm CLO/GA claims, teaching methods, and assessment evidence for this week.",
        "evidence_reasoning": "Placeholder row inserted because the staged reviewer returned an incomplete row_reviews list.",
    }


def _practical_row_placeholder(row_index: int, source: dict[str, Any]) -> dict[str, Any]:
    week_no = str(source.get("week_no") or row_index + 1)
    topic = str(source.get("topic") or f"Week {week_no}")
    return {
        "row_index": row_index,
        "week_no": week_no,
        "topic": topic,
        "claimed_clos": str(source.get("clos_covered") or ""),
        "claimed_gas": str(source.get("gas_covered") or ""),
        "hands_on_activity_evidence": "weak",
        "clo_alignment": "weak",
        "ga_alignment": "weak",
        "assessment_evidence": "weak",
        "theory_practical_connection": "weak",
        "overclaim_risk": "medium",
        "row_verdict": "needs_clarification",
        "specific_issue": "This practical row was omitted from the AI row review; verify the plan manually.",
        "required_improvement": "Confirm hands-on activity and assessment linkage for this week.",
        "evidence_reasoning": "Placeholder row inserted because the staged reviewer returned an incomplete row_reviews list.",
    }


def align_row_evidence_reviews(
    reviews: list[Any] | None,
    *,
    expected_row_count: int,
    input_rows: list[dict[str, Any]],
    section: str,
) -> list[dict[str, Any]]:
    """
    Re-index and pad row_reviews so validation can proceed when the model omits or mis-orders rows.
    """
    if expected_row_count <= 0:
        return []
    sec = (section or "").strip().lower()
    placeholder_fn = _theory_row_placeholder if sec == "theory" else _practical_row_placeholder
    by_index: dict[int, dict[str, Any]] = {}
    unindexed: list[dict[str, Any]] = []
    for row in reviews or []:
        if not isinstance(row, dict):
            continue
        ri = row.get("row_index")
        if isinstance(ri, int) and 0 <= ri < expected_row_count and ri not in by_index:
            patched = dict(row)
            patched["row_index"] = ri
            by_index[ri] = patched
        else:
            unindexed.append(dict(row))
    for row in unindexed:
        for i in range(expected_row_count):
            if i not in by_index:
                patched = dict(row)
                patched["row_index"] = i
                by_index[i] = patched
                break
    aligned: list[dict[str, Any]] = []
    for i in range(expected_row_count):
        if i in by_index:
            aligned.append(by_index[i])
            continue
        source = input_rows[i] if i < len(input_rows) else {}
        aligned.append(placeholder_fn(i, source))
    return aligned


def _validate_theory_row_review(row: Any, i: int) -> dict[str, Any]:
    if not isinstance(row, dict):
        _fail(f"row_reviews[{i}] must be an object.")
    for fk in ("week_no", "topic", "claimed_clos", "claimed_gas", "specific_issue", "required_improvement", "evidence_reasoning"):
        if fk not in row or not isinstance(row[fk], str):
            _fail(f"row_reviews[{i}].{fk} must be a string.")
    if "row_index" not in row or not isinstance(row["row_index"], int):
        _fail(f"row_reviews[{i}].row_index must be an integer.")
    out = copy.deepcopy(row)
    out["clo_alignment"] = _require_enum(row.get("clo_alignment"), field=f"row_reviews[{i}].clo_alignment", allowed=EVIDENCE_STRENGTH)
    out["ga_alignment"] = _require_enum(row.get("ga_alignment"), field=f"row_reviews[{i}].ga_alignment", allowed=EVIDENCE_STRENGTH)
    out["methods_evidence"] = _require_enum(row.get("methods_evidence"), field=f"row_reviews[{i}].methods_evidence", allowed=EVIDENCE_STRENGTH)
    out["assessment_evidence"] = _require_enum(row.get("assessment_evidence"), field=f"row_reviews[{i}].assessment_evidence", allowed=EVIDENCE_STRENGTH)
    out["overclaim_risk"] = _require_enum(row.get("overclaim_risk"), field=f"row_reviews[{i}].overclaim_risk", allowed=OVERCLAIM_RISK)
    out["row_verdict"] = _require_enum(row.get("row_verdict"), field=f"row_reviews[{i}].row_verdict", allowed=ROW_VERDICT)
    return out


def validate_theory_row_evidence_v1(data: dict[str, Any], *, expected_row_count: int) -> dict[str, Any]:
    if not isinstance(data, dict):
        _fail("Payload must be a JSON object.")
    if data.get("schema_version") != THEORY_ROW_EVIDENCE_VERSION:
        _fail(f"schema_version must be {THEORY_ROW_EVIDENCE_VERSION!r}.")
    _require_str(data, "overall_theory_judgement")
    reviews = data.get("row_reviews")
    if not isinstance(reviews, list):
        _fail("row_reviews must be a list.")
    if len(reviews) != expected_row_count:
        _fail(f"row_reviews must contain exactly {expected_row_count} item(s); got {len(reviews)}.")
    normalized_reviews: list[dict[str, Any]] = []
    for i, row in enumerate(reviews):
        nr = _validate_theory_row_review(row, i)
        if nr["row_index"] != i:
            _fail(f"row_reviews[{i}].row_index must be {i}.")
        normalized_reviews.append(nr)
    priority = data.get("theory_priority_rows")
    if not isinstance(priority, list):
        _fail("theory_priority_rows must be a list.")
    for j, pr in enumerate(priority):
        if not isinstance(pr, dict):
            _fail(f"theory_priority_rows[{j}] must be an object.")
        for fk in ("week_no", "topic", "reason"):
            if fk not in pr or not isinstance(pr[fk], str):
                _fail(f"theory_priority_rows[{j}].{fk} must be a string.")
    out = copy.deepcopy(data)
    out["row_reviews"] = normalized_reviews
    return out


def _validate_practical_row_review(row: Any, i: int) -> dict[str, Any]:
    if not isinstance(row, dict):
        _fail(f"row_reviews[{i}] must be an object.")
    for fk in ("week_no", "topic", "claimed_clos", "claimed_gas", "specific_issue", "required_improvement", "evidence_reasoning"):
        if fk not in row or not isinstance(row[fk], str):
            _fail(f"row_reviews[{i}].{fk} must be a string.")
    if "row_index" not in row or not isinstance(row["row_index"], int):
        _fail(f"row_reviews[{i}].row_index must be an integer.")
    out = copy.deepcopy(row)
    out["hands_on_activity_evidence"] = _require_enum(
        row.get("hands_on_activity_evidence"),
        field=f"row_reviews[{i}].hands_on_activity_evidence",
        allowed=EVIDENCE_STRENGTH,
    )
    out["clo_alignment"] = _require_enum(row.get("clo_alignment"), field=f"row_reviews[{i}].clo_alignment", allowed=EVIDENCE_STRENGTH)
    out["ga_alignment"] = _require_enum(row.get("ga_alignment"), field=f"row_reviews[{i}].ga_alignment", allowed=EVIDENCE_STRENGTH)
    out["assessment_evidence"] = _require_enum(row.get("assessment_evidence"), field=f"row_reviews[{i}].assessment_evidence", allowed=EVIDENCE_STRENGTH)
    out["theory_practical_connection"] = _require_enum(
        row.get("theory_practical_connection"),
        field=f"row_reviews[{i}].theory_practical_connection",
        allowed=EVIDENCE_STRENGTH,
    )
    out["overclaim_risk"] = _require_enum(row.get("overclaim_risk"), field=f"row_reviews[{i}].overclaim_risk", allowed=OVERCLAIM_RISK)
    out["row_verdict"] = _require_enum(row.get("row_verdict"), field=f"row_reviews[{i}].row_verdict", allowed=ROW_VERDICT)
    return out


def validate_practical_row_evidence_v1(data: dict[str, Any], *, expected_row_count: int) -> dict[str, Any]:
    if not isinstance(data, dict):
        _fail("Payload must be a JSON object.")
    if data.get("schema_version") != PRACTICAL_ROW_EVIDENCE_VERSION:
        _fail(f"schema_version must be {PRACTICAL_ROW_EVIDENCE_VERSION!r}.")
    _require_str(data, "overall_practical_judgement")
    reviews = data.get("row_reviews")
    if not isinstance(reviews, list):
        _fail("row_reviews must be a list.")
    if len(reviews) != expected_row_count:
        _fail(f"row_reviews must contain exactly {expected_row_count} item(s); got {len(reviews)}.")
    normalized_reviews: list[dict[str, Any]] = []
    for i, row in enumerate(reviews):
        nr = _validate_practical_row_review(row, i)
        if nr["row_index"] != i:
            _fail(f"row_reviews[{i}].row_index must be {i}.")
        normalized_reviews.append(nr)
    priority = data.get("practical_priority_rows")
    if not isinstance(priority, list):
        _fail("practical_priority_rows must be a list.")
    for j, pr in enumerate(priority):
        if not isinstance(pr, dict):
            _fail(f"practical_priority_rows[{j}] must be an object.")
        for fk in ("week_no", "topic", "reason"):
            if fk not in pr or not isinstance(pr[fk], str):
                _fail(f"practical_priority_rows[{j}].{fk} must be a string.")
    out = copy.deepcopy(data)
    out["row_reviews"] = normalized_reviews
    return out


def validate_assessment_alignment_v1(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        _fail("Payload must be a JSON object.")
    if data.get("schema_version") != ASSESSMENT_ALIGNMENT_VERSION:
        _fail(f"schema_version must be {ASSESSMENT_ALIGNMENT_VERSION!r}.")
    _require_str(data, "overall_assessment_judgement")
    apf = data.get("assessment_plan_findings")
    if not isinstance(apf, list):
        _fail("assessment_plan_findings must be a list.")
    for i, row in enumerate(apf):
        if not isinstance(row, dict):
            _fail(f"assessment_plan_findings[{i}] must be an object.")
        for fk in ("component", "weightage_percent", "claimed_clos", "issue", "required_improvement"):
            if fk not in row or not isinstance(row[fk], str):
                _fail(f"assessment_plan_findings[{i}].{fk} must be a string.")
        row["assessment_type"] = _normalize_assessment_type(
            row.get("assessment_type"), field=f"assessment_plan_findings[{i}].assessment_type"
        )
        row["alignment_status"] = _normalize_alignment_status(
            row.get("alignment_status"), field=f"assessment_plan_findings[{i}].alignment_status"
        )
    gaps = data.get("weekly_assessment_gaps")
    if not isinstance(gaps, list):
        _fail("weekly_assessment_gaps must be a list.")
    for i, row in enumerate(gaps):
        if not isinstance(row, dict):
            _fail(f"weekly_assessment_gaps[{i}] must be an object.")
        for fk in ("week_no", "topic", "issue", "required_improvement"):
            if fk not in row or not isinstance(row[fk], str):
                _fail(f"weekly_assessment_gaps[{i}].{fk} must be a string.")
        _require_enum(row.get("gap_type"), field=f"weekly_assessment_gaps[{i}].gap_type", allowed=GAP_TYPE)
    clo_cov = data.get("clo_assessment_coverage")
    if not isinstance(clo_cov, list):
        _fail("clo_assessment_coverage must be a list.")
    for i, row in enumerate(clo_cov):
        if not isinstance(row, dict):
            _fail(f"clo_assessment_coverage[{i}] must be an object.")
        for fk in ("clo", "evidence", "gap"):
            if fk not in row or not isinstance(row[fk], str):
                _fail(f"clo_assessment_coverage[{i}].{fk} must be a string.")
        row["coverage_status"] = _normalize_clo_coverage_status(
            row.get("coverage_status"), field=f"clo_assessment_coverage[{i}].coverage_status"
        )
    _require_list_of_str(data, "assessment_priority_actions")
    return copy.deepcopy(data)


def validate_resource_suitability_v1(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        _fail("Payload must be a JSON object.")
    if data.get("schema_version") != RESOURCE_SUITABILITY_VERSION:
        _fail(f"schema_version must be {RESOURCE_SUITABILITY_VERSION!r}.")
    _require_str(data, "overall_resource_judgement")
    _require_enum(data.get("resource_fit"), field="resource_fit", allowed=EVIDENCE_STRENGTH)
    findings = data.get("resource_findings")
    if not isinstance(findings, list):
        _fail("resource_findings must be a list.")
    resource_areas: list[str] = []
    for i, row in enumerate(findings):
        if not isinstance(row, dict):
            _fail(f"resource_findings[{i}] must be an object.")
        resource_areas.append(_normalize_resource_area(row.get("area"), field=f"resource_findings[{i}].area"))
        for fk in ("issue", "why_it_matters", "suggested_improvement"):
            if fk not in row or not isinstance(row[fk], str) or not str(row[fk]).strip():
                _fail(f"resource_findings[{i}].{fk} must be a non-empty string.")
    gaps = data.get("topics_with_resource_gaps")
    if not isinstance(gaps, list):
        _fail("topics_with_resource_gaps must be a list.")
    for i, row in enumerate(gaps):
        if not isinstance(row, dict):
            _fail(f"topics_with_resource_gaps[{i}] must be an object.")
        for fk in ("week_no", "topic", "gap", "suggested_resource_type"):
            if fk not in row or not isinstance(row[fk], str):
                _fail(f"topics_with_resource_gaps[{i}].{fk} must be a string.")
    _require_list_of_str(data, "resource_priority_actions")
    out = copy.deepcopy(data)
    out["resource_fit"] = str(data.get("resource_fit")).strip().lower()
    for i, area in enumerate(resource_areas):
        out["resource_findings"][i]["area"] = area
    return out


def validate_creator_review_v3(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        _fail("Payload must be a JSON object.")
    if data.get("schema_version") != CREATOR_REVIEW_V3_VERSION:
        _fail(f"schema_version must be {CREATOR_REVIEW_V3_VERSION!r}.")
    _require_str(data, "quick_summary")
    ip = _require_enum(data.get("improvement_priority"), field="improvement_priority", allowed=CREATOR_IMPROVEMENT_PRIORITY)
    _require_str(data, "creator_guidance")
    _require_str(data, "main_problem")
    _require_list_of_str(data, "strengths")
    pwr = data.get("priority_weekly_rows")
    if not isinstance(pwr, list):
        _fail("priority_weekly_rows must be a list.")
    priority_sections: list[str] = []
    for i, row in enumerate(pwr):
        if not isinstance(row, dict):
            _fail(f"priority_weekly_rows[{i}] must be an object.")
        priority_sections.append(
            _normalize_priority_row_section(row.get("section"), field=f"priority_weekly_rows[{i}].section")
        )
        for fk in ("week_no", "topic", "problem", "suggested_fix"):
            if fk not in row or not isinstance(row[fk], str) or not str(row[fk]).strip():
                _fail(f"priority_weekly_rows[{i}].{fk} must be a non-empty string.")
    findings = data.get("improvement_findings")
    if not isinstance(findings, list):
        _fail("improvement_findings must be a list.")
    for i, row in enumerate(findings):
        if not isinstance(row, dict):
            _fail(f"improvement_findings[{i}] must be an object.")
        row["area"] = _normalize_synthesis_area(row.get("area"), field=f"improvement_findings[{i}].area")
        for fk in ("issue", "why_it_matters", "suggested_fix"):
            if fk not in row or not isinstance(row[fk], str) or not str(row[fk]).strip():
                _fail(f"improvement_findings[{i}].{fk} must be a non-empty string.")
        sev = _require_enum(row.get("severity"), field=f"improvement_findings[{i}].severity", allowed=CREATOR_IMPROVEMENT_SEVERITIES)
        row["severity"] = sev
    checklist = _validate_checklist(data.get("checklist"), keys=CREATOR_CHECKLIST_KEYS)
    next_steps = _require_list_of_str(data, "next_steps_for_creator", min_len=1)
    _require_str(data, "final_note")
    _scan_creator_forbidden_phrases(data)
    out = copy.deepcopy(data)
    out["improvement_priority"] = ip
    out["checklist"] = checklist
    out["next_steps_for_creator"] = next_steps
    for i, sec in enumerate(priority_sections):
        out["priority_weekly_rows"][i]["section"] = sec
    return out


def _validate_approver_finding(row: Any, i: int, name: str, *, with_evidence: bool, fix_key: str) -> None:
    if not isinstance(row, dict):
        _fail(f"{name}[{i}] must be an object.")
    row["area"] = _normalize_synthesis_area(row.get("area"), field=f"{name}[{i}].area")
    if not isinstance(row.get("issue"), str) or not str(row["issue"]).strip():
        _fail(f"{name}[{i}].issue must be a non-empty string.")
    if with_evidence:
        if not isinstance(row.get("evidence"), str) or not str(row["evidence"]).strip():
            _fail(f"{name}[{i}].evidence must be a non-empty string.")
        if not isinstance(row.get(fix_key), str) or not str(row[fix_key]).strip():
            _fail(f"{name}[{i}].{fix_key} must be a non-empty string.")


def validate_approver_review_v3(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        _fail("Payload must be a JSON object.")
    if data.get("schema_version") != APPROVER_REVIEW_V3_VERSION:
        _fail(f"schema_version must be {APPROVER_REVIEW_V3_VERSION!r}.")
    _require_str(data, "quick_summary")
    rec = str(data.get("approval_recommendation") or "").strip().upper()
    if rec not in APPROVER_RECOMMENDATIONS:
        _fail(f"approval_recommendation must be one of {sorted(APPROVER_RECOMMENDATIONS)}.")
    risk = _require_enum(data.get("approval_risk_level"), field="approval_risk_level", allowed=APPROVER_RISK_LEVELS)
    _require_str(data, "decision_rationale")
    critical = data.get("critical_findings")
    if not isinstance(critical, list):
        _fail("critical_findings must be a list.")
    for i, row in enumerate(critical):
        _validate_approver_finding(row, i, "critical_findings", with_evidence=True, fix_key="required_fix")
    important = data.get("important_findings")
    if not isinstance(important, list):
        _fail("important_findings must be a list.")
    for i, row in enumerate(important):
        _validate_approver_finding(row, i, "important_findings", with_evidence=True, fix_key="suggested_fix")
    enhancement = data.get("enhancement_findings")
    if not isinstance(enhancement, list):
        _fail("enhancement_findings must be a list.")
    for i, row in enumerate(enhancement):
        if not isinstance(row, dict):
            _fail(f"enhancement_findings[{i}] must be an object.")
        row["area"] = _normalize_synthesis_area(row.get("area"), field=f"enhancement_findings[{i}].area")
        for fk in ("issue", "optional_improvement"):
            if fk not in row or not isinstance(row[fk], str) or not str(row[fk]).strip():
                _fail(f"enhancement_findings[{i}].{fk} must be a non-empty string.")
    pwr = data.get("priority_rows_for_pc_attention")
    if not isinstance(pwr, list):
        _fail("priority_rows_for_pc_attention must be a list.")
    pc_priority_sections: list[str] = []
    for i, row in enumerate(pwr):
        if not isinstance(row, dict):
            _fail(f"priority_rows_for_pc_attention[{i}] must be an object.")
        pc_priority_sections.append(
            _normalize_priority_row_section(
                row.get("section"), field=f"priority_rows_for_pc_attention[{i}].section"
            )
        )
        for fk in ("week_no", "topic", "reason", "required_fix"):
            if fk not in row or not isinstance(row[fk], str) or not str(row[fk]).strip():
                _fail(f"priority_rows_for_pc_attention[{i}].{fk} must be a non-empty string.")
    actions = data.get("pc_enforceable_actions")
    if not isinstance(actions, list):
        _fail("pc_enforceable_actions must be a list.")
    for i, a in enumerate(actions):
        if not isinstance(a, str):
            _fail(f"pc_enforceable_actions[{i}] must be a string.")
    remarks = _require_str_allow_empty(data, "suggested_return_remarks")
    checklist = _validate_checklist(data.get("checklist"), keys=APPROVER_CHECKLIST_KEYS)
    _require_str(data, "final_decision_note")
    if any(v == "fail" for v in checklist.values()) and rec == "APPROVE":
        _fail("approval_recommendation cannot be APPROVE when any checklist item is fail.")
    if risk == "high" and rec == "APPROVE":
        _fail("approval_recommendation cannot be APPROVE when approval_risk_level is high.")
    if critical and rec != "RETURN_FOR_REVISION":
        _fail("When critical_findings is non-empty, approval_recommendation must be RETURN_FOR_REVISION.")
    if rec == "RETURN_FOR_REVISION" and len(remarks.strip()) < RETURN_REMARKS_MIN_LEN:
        _fail(
            f"When approval_recommendation is RETURN_FOR_REVISION, suggested_return_remarks "
            f"must be at least {RETURN_REMARKS_MIN_LEN} characters."
        )
    out = copy.deepcopy(data)
    out["approval_recommendation"] = rec
    out["approval_risk_level"] = risk
    out["checklist"] = checklist
    for i, sec in enumerate(pc_priority_sections):
        out["priority_rows_for_pc_attention"][i]["section"] = sec
    return out


def render_creator_review_v3_to_text(data: dict[str, Any]) -> str:
    d = validate_creator_review_v3(data)
    lines: list[str] = []
    lines.append("Quick Summary")
    lines.append(d["quick_summary"].strip())
    lines.append("")
    lines.append("Improvement Priority")
    lines.append(d["improvement_priority"])
    lines.append("")
    lines.append("Main Problem")
    lines.append(d["main_problem"].strip())
    lines.append("")
    lines.append("Creator Guidance")
    lines.append(d["creator_guidance"].strip())
    lines.append("")
    lines.append("Strengths")
    for s in d["strengths"]:
        lines.append(f"- {s}")
    if not d["strengths"]:
        lines.append("- (none)")
    lines.append("")
    lines.append("Priority Weekly Rows")
    for row in d["priority_weekly_rows"]:
        lines.append(
            f"- [{row['section']}] Week {row['week_no']}: {row['topic']} — {row['problem']} "
            f"(suggested fix: {row['suggested_fix']})"
        )
    if not d["priority_weekly_rows"]:
        lines.append("- (none)")
    lines.append("")
    lines.append("Improvement Findings")
    for row in d["improvement_findings"]:
        lines.append(
            f"- [{row['severity']}] {row['area']}: {row['issue']} "
            f"(why it matters: {row['why_it_matters']}; suggested fix: {row['suggested_fix']})"
        )
    if not d["improvement_findings"]:
        lines.append("- (none)")
    lines.append("")
    lines.append("Checklist")
    for k in CREATOR_CHECKLIST_KEYS:
        lines.append(f"- {k}: {d['checklist'][k]}")
    lines.append("")
    lines.append("Next Steps")
    for s in d["next_steps_for_creator"]:
        lines.append(f"- {s}")
    lines.append("")
    lines.append("Final Note")
    lines.append(d["final_note"].strip())
    return "\n".join(lines).strip()


def render_approver_review_v3_to_text(data: dict[str, Any]) -> str:
    d = validate_approver_review_v3(data)
    lines: list[str] = []
    lines.append("Quick Summary")
    lines.append(d["quick_summary"].strip())
    lines.append("")
    lines.append("Approval Recommendation")
    lines.append(d["approval_recommendation"])
    lines.append("")
    lines.append("Risk Level")
    lines.append(d["approval_risk_level"])
    lines.append("")
    lines.append("Decision Rationale")
    lines.append(d["decision_rationale"].strip())
    lines.append("")
    lines.append("Critical Findings")
    for row in d["critical_findings"]:
        lines.append(
            f"- {row['area']}: {row['issue']} (evidence: {row['evidence']}; required fix: {row['required_fix']})"
        )
    if not d["critical_findings"]:
        lines.append("- (none)")
    lines.append("")
    lines.append("Important Findings")
    for row in d["important_findings"]:
        lines.append(
            f"- {row['area']}: {row['issue']} (evidence: {row['evidence']}; suggested fix: {row['suggested_fix']})"
        )
    if not d["important_findings"]:
        lines.append("- (none)")
    lines.append("")
    lines.append("Enhancement Findings")
    for row in d["enhancement_findings"]:
        lines.append(f"- {row['area']}: {row['issue']} (optional: {row['optional_improvement']})")
    if not d["enhancement_findings"]:
        lines.append("- (none)")
    lines.append("")
    lines.append("Priority Rows for PC Attention")
    for row in d["priority_rows_for_pc_attention"]:
        lines.append(
            f"- [{row['section']}] Week {row['week_no']}: {row['topic']} — {row['reason']} "
            f"(required fix: {row['required_fix']})"
        )
    if not d["priority_rows_for_pc_attention"]:
        lines.append("- (none)")
    lines.append("")
    lines.append("PC-Enforceable Actions")
    for a in d["pc_enforceable_actions"]:
        lines.append(f"- {a}")
    if not d["pc_enforceable_actions"]:
        lines.append("- (none)")
    lines.append("")
    lines.append("Suggested Return Remarks")
    lines.append(d["suggested_return_remarks"].strip())
    lines.append("")
    lines.append("Checklist")
    for k in APPROVER_CHECKLIST_KEYS:
        lines.append(f"- {k}: {d['checklist'][k]}")
    lines.append("")
    lines.append("Final Decision Note")
    lines.append(d["final_decision_note"].strip())
    return "\n".join(lines).strip()


def build_review_v3_bundle(
    *,
    purpose: str,
    course_code: str,
    course_title: str,
    model_used: str,
    theory_evidence: dict[str, Any],
    practical_evidence: dict[str, Any],
    assessment_alignment: dict[str, Any],
    resource_suitability: dict[str, Any],
    synthesis: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": BUNDLE_VERSION,
        "purpose": purpose,
        "course_code": course_code,
        "course_title": course_title,
        "model_used": model_used,
        "stages": {
            "theory_evidence": theory_evidence,
            "practical_evidence": practical_evidence,
            "assessment_alignment": assessment_alignment,
            "resource_suitability": resource_suitability,
            "synthesis": synthesis,
        },
    }
