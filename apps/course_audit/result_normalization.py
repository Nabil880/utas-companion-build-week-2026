from __future__ import annotations

from copy import deepcopy
from typing import Any


def _norm(value: Any) -> str:
    return str(value or "").strip().lower()


def _normalize_yes_no_value(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    text = _norm(value)
    if not text:
        return ""
    if text in {"partial", "partially"}:
        return "partial"
    if text in {"not_applicable", "not applicable", "n/a", "na", "none"}:
        return "not_applicable"
    if text in {"yes", "y", "true", "1", "present", "meets", "compliant", "pass", "positive"}:
        return "yes"
    if text in {"no", "n", "false", "0", "absent", "missing", "non-compliant", "fail", "negative"}:
        return "no"
    if text.startswith("y"):
        return "yes"
    if text.startswith("n"):
        return "no"
    return ""


def _infer_yes_no_from_row(row: dict[str, Any]) -> str:
    text = " ".join(
        part for part in [
            str(row.get("remarks") or ""),
            str(row.get("evidence") or ""),
        ] if part
    ).lower()
    if not text:
        return ""

    negative_markers = [
        "absence",
        "absent",
        "ad hoc",
        "ad-hoc",
        "does not",
        "lack",
        "lacks",
        "missing",
        "no visible",
        "no evidence",
        "not ",
        "not mapped",
        "sporadic",
        "inconsistent",
        "without ",
    ]
    positive_markers = [
        "aids",
        "clear and understandable",
        "clear",
        "grammatically correct",
        "logical grouping",
        "organized",
        "readable",
        "structured",
        "present",
    ]

    has_negative = any(marker in text for marker in negative_markers)
    has_positive = any(marker in text for marker in positive_markers)

    if has_negative and not has_positive:
        return "no"
    if has_negative and has_positive:
        return "no"
    if has_positive and not has_negative:
        return "yes"
    return ""


def _normalize_cc_row(row: Any) -> dict[str, Any]:
    data = dict(row or {})
    for key in ("yes_no", "yesNo", "yes/no", "answer", "decision", "verdict", "value", "result", "status"):
        normalized = _normalize_yes_no_value(data.get(key))
        if normalized:
            data["yes_no"] = normalized
            return data
    inferred = _infer_yes_no_from_row(data)
    if inferred:
        data["yes_no"] = inferred
    return data


def normalize_course_audit_result(result: dict[str, Any] | None) -> dict[str, Any]:
    normalized = deepcopy(result or {})
    normalized.setdefault("pc_review", [])
    normalized.setdefault("cc_review", [])
    normalized.setdefault("overall_summary", "")
    normalized.setdefault("action_items", [])
    normalized.setdefault("trace", [])
    normalized["cc_review"] = [_normalize_cc_row(row) for row in (normalized.get("cc_review") or [])]
    return normalized
