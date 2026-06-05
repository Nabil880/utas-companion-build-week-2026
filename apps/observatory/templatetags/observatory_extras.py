"""Template filters for Observatory pages."""

from __future__ import annotations

from typing import Any

from django import template

register = template.Library()


@register.filter
def observatory_dict_get(mapping: Any, key: str) -> str:
    """Safe dict lookup for templates (returns empty string if missing)."""
    if not isinstance(mapping, dict):
        return ""
    v = mapping.get(key)
    if v is None:
        return ""
    return str(v)


def _norm_risk_suffix(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return "unknown"
    if any(x in s for x in ("critical", "severe", "high", "elevated")):
        return "high"
    if any(x in s for x in ("moderate", "medium", "med")):
        return "medium"
    if "low" in s or s in ("minimal", "minor"):
        return "low"
    return "unknown"


def _norm_confidence_suffix(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return "unknown"
    if any(x in s for x in ("high", "strong")):
        return "high"
    if any(x in s for x in ("moderate", "medium", "med")):
        return "medium"
    if any(x in s for x in ("low", "uncertain", "weak")):
        return "low"
    return "unknown"


@register.filter
def observatory_risk_class(raw: Any) -> str:
    """CSS classes for risk badge (display text stays raw JSON in templates)."""
    suf = _norm_risk_suffix(raw)
    return f"observatory-risk observatory-risk--{suf}"


@register.filter
def observatory_confidence_class(raw: Any) -> str:
    """CSS classes for confidence badge."""
    suf = _norm_confidence_suffix(raw)
    return f"observatory-confidence observatory-confidence--{suf}"


@register.filter
def observatory_ai_as_list(val: Any) -> list[str]:
    """Normalize AI JSON list-or-string fields for bullet rendering."""
    if val is None:
        return []
    if isinstance(val, str):
        t = val.strip()
        return [t] if t else []
    if isinstance(val, (list, tuple)):
        out: list[str] = []
        for x in val:
            if x is None:
                continue
            s = str(x).strip()
            if s:
                out.append(s)
        return out
    return []
