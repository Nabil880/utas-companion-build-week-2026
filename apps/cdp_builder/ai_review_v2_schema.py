"""
CDP AI Review v2 — JSON schema validation and text renderers (Phase AI-4A.1).

Not wired to Celery, prompts, or HTTP. See docs/ai/CDP_AI_REVIEW_V2_SCHEMA.md.
"""

from __future__ import annotations

import copy
from typing import Any

CREATOR_SCHEMA_VERSION = "cdp_ai_creator_review_v2"
APPROVER_SCHEMA_VERSION = "cdp_ai_approver_review_v2"

CREATOR_CHECKLIST_KEYS: tuple[str, ...] = (
    "theory_weekly_plan_coherence",
    "practical_weekly_plan_coherence",
    "clo_coverage_clarity",
    "ga_mapping_realism",
    "methods_activities_assessment_alignment",
    "assessment_plan_consistency",
    "reference_resource_suitability",
)

APPROVER_CHECKLIST_KEYS: tuple[str, ...] = (
    "theory_weekly_plan_coherence",
    "practical_weekly_plan_coherence",
    "clo_coverage_sufficiency",
    "ga_realism",
    "methods_activities_assessment_alignment",
    "assessment_plan_consistency",
    "reference_resource_suitability",
)

CREATOR_IMPROVEMENT_SEVERITIES = frozenset({"improvement", "important"})

CREATOR_FORBIDDEN_TOP_LEVEL_KEYS = frozenset(
    {
        "approval_recommendation",
        "approval_risk_level",
        "decision_rationale",
        "critical_findings",
        "important_findings",
        "enhancement_findings",
        "pc_enforceable_actions",
        "suggested_return_remarks",
        "final_decision_note",
    }
)

APPROVER_RECOMMENDATIONS = frozenset({"APPROVE", "APPROVE_WITH_MINOR_NOTES", "RETURN_FOR_REVISION"})
APPROVER_RISK_LEVELS = frozenset({"low", "medium", "high"})

CREATOR_IMPROVEMENT_PRIORITY = frozenset({"low", "medium", "high"})

CHECKLIST_ALLOWED = frozenset({"pass", "partial", "fail"})

# Case-insensitive phrases that must not appear in creator-facing text (final Creator v2 contract).
CREATOR_FORBIDDEN_PHRASES: tuple[str, ...] = (
    "approval recommendation",
    "return for revision",
    "suggested return remarks",
    "rejection",
    "reject",
    "approve",
    "pc should",
)

RETURN_REMARKS_MIN_LEN = 20


class CDPAIReviewV2ValidationError(Exception):
    """Raised when CDP AI Review v2 JSON fails structural or consistency validation."""


def normalize_checklist_value(value: Any) -> str:
    """
    Normalize a checklist cell to ``pass``, ``partial``, or ``fail``.

    Accepts common casing; strips whitespace.
    """
    if not isinstance(value, str):
        raise CDPAIReviewV2ValidationError("Checklist values must be strings.")
    v = value.strip().lower()
    if v not in CHECKLIST_ALLOWED:
        raise CDPAIReviewV2ValidationError(
            f"Invalid checklist value {value!r}; expected one of {sorted(CHECKLIST_ALLOWED)}."
        )
    return v


def _fail(msg: str) -> None:
    raise CDPAIReviewV2ValidationError(msg)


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


def _require_list_of_str(data: dict[str, Any], key: str) -> list[str]:
    v = data.get(key)
    if not isinstance(v, list):
        _fail(f"Field {key!r} must be a list.")
    out: list[str] = []
    for i, item in enumerate(v):
        if not isinstance(item, str):
            _fail(f"Field {key!r}[{i}] must be a string.")
        out.append(item)
    return out


def _collect_strings(obj: Any, *, skip_root_keys: frozenset[str] | None = None) -> list[str]:
    """DFS collect all string leaf values for phrase scanning."""
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if skip_root_keys is not None and k in skip_root_keys:
                continue
            out.extend(_collect_strings(v, skip_root_keys=None))
    elif isinstance(obj, list):
        for el in obj:
            out.extend(_collect_strings(el, skip_root_keys=None))
    return out


def _scan_creator_forbidden_phrases(data: dict[str, Any]) -> None:
    texts = _collect_strings(data, skip_root_keys=frozenset({"schema_version"}))
    joined = "\n".join(texts).lower()
    for phrase in CREATOR_FORBIDDEN_PHRASES:
        if phrase in joined:
            _fail(f"Creator-facing text must not contain the phrase {phrase!r}.")


def _validate_checklist_object(raw: Any, *, keys: tuple[str, ...]) -> dict[str, str]:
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


def validate_creator_review_v2(data: dict[str, Any]) -> dict[str, Any]:
    """
    Validate and return a shallow-normalized copy (checklist values lowercased).

    Raises CDPAIReviewV2ValidationError on violation.
    """
    if not isinstance(data, dict):
        _fail("Payload must be a JSON object (dict).")

    bad_keys = set(data.keys()) & CREATOR_FORBIDDEN_TOP_LEVEL_KEYS
    if bad_keys:
        _fail(f"Creator schema must not contain keys: {sorted(bad_keys)}.")

    if data.get("schema_version") != CREATOR_SCHEMA_VERSION:
        _fail(f"schema_version must be {CREATOR_SCHEMA_VERSION!r}.")

    _require_str(data, "quick_summary")
    ip = (data.get("improvement_priority") or "").strip().lower()
    if ip not in CREATOR_IMPROVEMENT_PRIORITY:
        _fail(f"improvement_priority must be one of {sorted(CREATOR_IMPROVEMENT_PRIORITY)}.")
    _require_str(data, "creator_guidance")
    strengths = _require_list_of_str(data, "strengths")

    findings = data.get("improvement_findings")
    if not isinstance(findings, list):
        _fail("improvement_findings must be a list.")
    for i, row in enumerate(findings):
        if not isinstance(row, dict):
            _fail(f"improvement_findings[{i}] must be an object.")
        for fk in ("area", "issue", "why_it_matters", "suggested_fix", "severity"):
            if fk not in row or not isinstance(row[fk], str) or not str(row[fk]).strip():
                _fail(f"improvement_findings[{i}].{fk} must be a non-empty string.")
        sev = str(row["severity"]).strip().lower()
        if sev == "critical":
            _fail("improvement_findings severity must not be 'critical' for creator reviews.")
        if sev not in CREATOR_IMPROVEMENT_SEVERITIES:
            _fail(f"improvement_findings[{i}].severity must be 'improvement' or 'important'.")

    checklist = _validate_checklist_object(data.get("checklist"), keys=CREATOR_CHECKLIST_KEYS)
    next_steps = _require_list_of_str(data, "next_steps_for_creator")
    if not next_steps:
        _fail("next_steps_for_creator must be a non-empty list of strings.")
    _require_str(data, "final_note")

    _scan_creator_forbidden_phrases(data)

    out = copy.deepcopy(data)
    out["improvement_priority"] = ip
    out["checklist"] = checklist
    for i, row in enumerate(out.get("improvement_findings") or []):
        if isinstance(row, dict) and "severity" in row:
            row["severity"] = str(row["severity"]).strip().lower()
    out["strengths"] = strengths
    return out


def _validate_finding_objects(
    items: Any,
    *,
    name: str,
    required_keys: tuple[str, ...],
) -> list[dict[str, str]]:
    if not isinstance(items, list):
        _fail(f"{name} must be a list.")
    out: list[dict[str, str]] = []
    for i, row in enumerate(items):
        if not isinstance(row, dict):
            _fail(f"{name}[{i}] must be an object.")
        for k in required_keys:
            if k not in row or not isinstance(row[k], str) or not str(row[k]).strip():
                _fail(f"{name}[{i}].{k} must be a non-empty string.")
        out.append({k: str(row[k]).strip() for k in required_keys})
    return out


def validate_approver_review_v2(data: dict[str, Any]) -> dict[str, Any]:
    """
    Validate approver v2 JSON and return a copy with normalized checklist and enums.
    """
    if not isinstance(data, dict):
        _fail("Payload must be a JSON object (dict).")

    if data.get("schema_version") != APPROVER_SCHEMA_VERSION:
        _fail(f"schema_version must be {APPROVER_SCHEMA_VERSION!r}.")

    _require_str(data, "quick_summary")
    rec = (data.get("approval_recommendation") or "").strip().upper()
    if rec not in APPROVER_RECOMMENDATIONS:
        _fail(f"approval_recommendation must be one of {sorted(APPROVER_RECOMMENDATIONS)}.")
    risk = (data.get("approval_risk_level") or "").strip().lower()
    if risk not in APPROVER_RISK_LEVELS:
        _fail(f"approval_risk_level must be one of {sorted(APPROVER_RISK_LEVELS)}.")
    _require_str(data, "decision_rationale")

    critical = _validate_finding_objects(
        data.get("critical_findings"),
        name="critical_findings",
        required_keys=("area", "issue", "evidence", "required_fix"),
    )
    important = _validate_finding_objects(
        data.get("important_findings"),
        name="important_findings",
        required_keys=("area", "issue", "suggested_fix"),
    )
    enhancement = _validate_finding_objects(
        data.get("enhancement_findings"),
        name="enhancement_findings",
        required_keys=("area", "issue", "optional_improvement"),
    )

    actions = data.get("pc_enforceable_actions")
    if not isinstance(actions, list):
        _fail("pc_enforceable_actions must be a list.")
    for i, a in enumerate(actions):
        if not isinstance(a, str):
            _fail(f"pc_enforceable_actions[{i}] must be a string.")

    remarks = _require_str_allow_empty(data, "suggested_return_remarks")
    checklist = _validate_checklist_object(data.get("checklist"), keys=APPROVER_CHECKLIST_KEYS)
    _require_str(data, "final_decision_note")

    if any(v == "fail" for v in checklist.values()) and rec == "APPROVE":
        _fail("approval_recommendation cannot be APPROVE when any checklist item is fail.")

    if risk == "high" and rec == "APPROVE":
        _fail("approval_recommendation cannot be APPROVE when approval_risk_level is high.")

    if critical and rec != "RETURN_FOR_REVISION":
        _fail("When critical_findings is non-empty, approval_recommendation must be RETURN_FOR_REVISION.")

    if rec == "RETURN_FOR_REVISION":
        if len(remarks.strip()) < RETURN_REMARKS_MIN_LEN:
            _fail(
                f"When approval_recommendation is RETURN_FOR_REVISION, suggested_return_remarks "
                f"must be at least {RETURN_REMARKS_MIN_LEN} non-whitespace characters."
            )

    out = copy.deepcopy(data)
    out["approval_recommendation"] = rec
    out["approval_risk_level"] = risk
    out["checklist"] = checklist
    return out


def render_creator_review_v2_to_text(data: dict[str, Any]) -> str:
    """Render validated creator v2 JSON to plain text sections (for future full_review_text)."""
    d = validate_creator_review_v2(data)
    lines: list[str] = []
    lines.append("Quick Summary")
    lines.append(d["quick_summary"].strip())
    lines.append("")
    lines.append("Improvement Priority")
    lines.append(d["improvement_priority"])
    lines.append("")
    lines.append("Creator Guidance")
    lines.append(d["creator_guidance"].strip())
    lines.append("")
    lines.append("Strengths")
    for s in d["strengths"]:
        lines.append(f"- {s}")
    lines.append("")
    lines.append("Improvement Findings")
    for row in d["improvement_findings"]:
        lines.append(
            f"- [{row['severity']}] {row['area']}: {row['issue']} "
            f"(why it matters: {row['why_it_matters']}; suggested fix: {row['suggested_fix']})"
        )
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


def render_approver_review_v2_to_text(data: dict[str, Any]) -> str:
    """Render validated approver v2 JSON to plain text sections (for future full_review_text)."""
    d = validate_approver_review_v2(data)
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
        lines.append(f"- {row['area']}: {row['issue']} (suggested fix: {row['suggested_fix']})")
    if not d["important_findings"]:
        lines.append("- (none)")
    lines.append("")
    lines.append("Enhancement Findings")
    for row in d["enhancement_findings"]:
        lines.append(f"- {row['area']}: {row['issue']} (optional: {row['optional_improvement']})")
    if not d["enhancement_findings"]:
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
