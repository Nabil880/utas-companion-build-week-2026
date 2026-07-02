"""CDP AI Review follow-up comparison schema (Phase 5, internal)."""

from __future__ import annotations

import copy
from typing import Any

from .ai_review_v3_schema import (
    CDPAIReviewV3ValidationError,
    _normalize_synthesis_area,
    _require_list_of_str,
    _require_str,
)

FOLLOW_UP_REVIEW_VERSION = "cdp_ai_followup_review_v1"
FOLLOW_UP_BUNDLE_VERSION = "cdp_ai_followup_bundle_v1"

SUGGESTION_STATUS = frozenset(
    {"addressed", "partially_addressed", "not_addressed", "no_longer_applicable"}
)


class CDPAIFollowUpValidationError(CDPAIReviewV3ValidationError):
    pass


def _fail(msg: str) -> None:
    raise CDPAIFollowUpValidationError(msg)


def validate_followup_review_v1(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        _fail("Payload must be a JSON object.")
    if data.get("schema_version") != FOLLOW_UP_REVIEW_VERSION:
        _fail(f"schema_version must be {FOLLOW_UP_REVIEW_VERSION!r}.")

    _require_str(data, "review_summary")
    _require_str(data, "guidance")

    try:
        pct = int(data.get("improvement_percent"))
    except (TypeError, ValueError):
        _fail("improvement_percent must be an integer 0–100.")
    if pct < 0 or pct > 100:
        _fail("improvement_percent must be between 0 and 100.")

    addressed = data.get("suggestions_addressed")
    if not isinstance(addressed, list):
        _fail("suggestions_addressed must be a list.")
    for i, row in enumerate(addressed):
        if not isinstance(row, dict):
            _fail(f"suggestions_addressed[{i}] must be an object.")
        row["area"] = _normalize_synthesis_area(row.get("area"), field=f"suggestions_addressed[{i}].area")
        for fk in ("original_issue", "evidence", "notes"):
            if fk not in row or not isinstance(row[fk], str):
                _fail(f"suggestions_addressed[{i}].{fk} must be a string.")
        status = str(row.get("status") or "").strip().lower()
        if status not in SUGGESTION_STATUS:
            _fail(f"suggestions_addressed[{i}].status must be one of {sorted(SUGGESTION_STATUS)}.")
        row["status"] = status

    remaining = data.get("remaining_suggestions")
    if not isinstance(remaining, list):
        _fail("remaining_suggestions must be a list.")
    for i, row in enumerate(remaining):
        if not isinstance(row, dict):
            _fail(f"remaining_suggestions[{i}] must be an object.")
        row["area"] = _normalize_synthesis_area(row.get("area"), field=f"remaining_suggestions[{i}].area")
        for fk in ("issue", "suggested_fix"):
            if fk not in row or not isinstance(row[fk], str) or not str(row[fk]).strip():
                _fail(f"remaining_suggestions[{i}].{fk} must be a non-empty string.")

    strengths = _require_list_of_str(data, "strengths", min_len=0)

    out = copy.deepcopy(data)
    out["improvement_percent"] = pct
    out["strengths"] = strengths
    return out


def build_followup_bundle(
    *,
    followup_review: dict[str, Any],
    model_used: str,
    baseline_id: int | None = None,
) -> dict[str, Any]:
    validated = validate_followup_review_v1(followup_review)
    bundle: dict[str, Any] = {
        "schema_version": FOLLOW_UP_BUNDLE_VERSION,
        "model_used": model_used,
        "improvement_percent": validated["improvement_percent"],
        "followup_review": validated,
    }
    if baseline_id is not None:
        bundle["baseline_id"] = baseline_id
    return bundle


def render_followup_review_to_text(review: dict[str, Any]) -> str:
    d = validate_followup_review_v1(review)
    lines = [
        "1) Review summary",
        d["review_summary"],
        "",
        f"2) Improvement progress: {d['improvement_percent']}%",
        "",
        "3) Suggestions addressed",
    ]
    for row in d.get("suggestions_addressed") or []:
        lines.append(
            f"- [{row['status']}] {row.get('area', '')}: {row.get('original_issue', '')}"
        )
        if row.get("evidence"):
            lines.append(f"  Evidence: {row['evidence']}")
    lines.extend(["", "4) Remaining suggestions"])
    for row in d.get("remaining_suggestions") or []:
        lines.append(f"- {row.get('area', '')}: {row.get('issue', '')}")
        if row.get("suggested_fix"):
            lines.append(f"  Suggested fix: {row['suggested_fix']}")
    if d.get("strengths"):
        lines.extend(["", "5) Strengths"])
        for s in d["strengths"]:
            lines.append(f"- {s}")
    lines.extend(["", "6) Guidance", d.get("guidance", "")])
    return "\n".join(lines)
