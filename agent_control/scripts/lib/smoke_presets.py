"""Smoke test preset loading for Dev Control Tower."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .paths import AGENT_CONTROL_DIR

PRESETS_PATH = AGENT_CONTROL_DIR / "smoke_presets.json"

KNOWN_ROLES = frozenset({"lecturer", "pc", "registrar", "hr", "hou"})


class UnknownSmokePresetError(ValueError):
    def __init__(self, unknown: str, available: list[str]) -> None:
        self.unknown = unknown
        self.available = available
        available_text = ", ".join(available) if available else "(none)"
        super().__init__(
            f"Unknown smoke preset: '{unknown}'. Available presets: {available_text}."
        )


class UnknownSmokeRoleError(ValueError):
    def __init__(self, unknown: str, available: list[str]) -> None:
        self.unknown = unknown
        self.available = available
        available_text = ", ".join(available) if available else "(none)"
        super().__init__(
            f"Unknown smoke role persona: '{unknown}'. Available roles: {available_text}."
        )


@dataclass(frozen=True)
class SmokePreset:
    name: str
    description: str
    tests: tuple[str, ...]


def load_smoke_presets(path: Path | None = None) -> dict[str, SmokePreset]:
    preset_path = path or PRESETS_PATH
    raw = json.loads(preset_path.read_text(encoding="utf-8"))
    presets: dict[str, SmokePreset] = {}
    for name, payload in raw.items():
        tests = payload.get("tests") or []
        if not isinstance(tests, list):
            raise ValueError(f"Smoke preset '{name}' tests must be a list.")
        presets[name] = SmokePreset(
            name=name,
            description=str(payload.get("description", "")).strip(),
            tests=tuple(str(item) for item in tests),
        )
    return presets


def available_smoke_preset_names(presets: dict[str, SmokePreset] | None = None) -> list[str]:
    data = presets or load_smoke_presets()
    return sorted(data.keys())


def resolve_smoke_preset(name: str, presets: dict[str, SmokePreset] | None = None) -> SmokePreset:
    data = presets or load_smoke_presets()
    if name not in data:
        raise UnknownSmokePresetError(name, available_smoke_preset_names(data))
    return data[name]


def validate_smoke_role(role: str) -> str:
    normalized = (role or "").strip().lower()
    if normalized not in KNOWN_ROLES:
        raise UnknownSmokeRoleError(normalized or "(empty)", sorted(KNOWN_ROLES))
    return normalized
