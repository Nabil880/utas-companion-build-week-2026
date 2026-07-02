"""Operational Ejada objective / key-result display labels (Phase 2B)."""

from __future__ import annotations

from apps.ejada.models import EjadaKeyResult, EjadaObjective


def _code_suffix(code: str) -> str:
    raw = (code or "").strip()
    if raw.startswith("O"):
        return raw[1:]
    return raw


def _objective_code(objective: EjadaObjective) -> str:
    template = getattr(objective, "template", None)
    if template and (template.code or "").strip():
        return template.code.strip()
    return ""


def objective_heading(objective: EjadaObjective) -> str:
    suffix = _code_suffix(_objective_code(objective))
    if not suffix and objective.sort_order:
        suffix = str(objective.sort_order)
    if suffix.isdigit():
        return f"Objective {suffix}: {objective.title}"
    return objective.title


def kr_heading(kr: EjadaKeyResult) -> str:
    suffix = _code_suffix(kr.code)
    if suffix and "." in suffix:
        return f"KR {suffix}: {kr.title}"
    return kr.title


def internal_code_label(code: str) -> str:
    return (code or "").strip()
