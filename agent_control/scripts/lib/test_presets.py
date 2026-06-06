"""Module test preset loading and resolution for Dev Control Tower."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .paths import AGENT_CONTROL_DIR

PRESETS_PATH = AGENT_CONTROL_DIR / "test_presets.json"


class UnknownModulePresetError(ValueError):
    def __init__(self, unknown: list[str], available: list[str]) -> None:
        self.unknown = unknown
        self.available = available
        unknown_text = ", ".join(f"'{name}'" for name in unknown)
        available_text = ", ".join(available) if available else "(none)"
        super().__init__(
            f"Unknown module preset(s): {unknown_text}. "
            f"Available presets: {available_text}."
        )


@dataclass(frozen=True)
class ModulePreset:
    name: str
    description: str
    tests: tuple[str, ...]


def load_presets(path: Path | None = None) -> dict[str, ModulePreset]:
    preset_path = path or PRESETS_PATH
    raw = json.loads(preset_path.read_text(encoding="utf-8"))
    presets: dict[str, ModulePreset] = {}
    for name, payload in raw.items():
        tests = payload.get("tests") or []
        if not isinstance(tests, list):
            raise ValueError(f"Preset '{name}' tests must be a list.")
        presets[name] = ModulePreset(
            name=name,
            description=str(payload.get("description", "")).strip(),
            tests=tuple(str(label) for label in tests),
        )
    return presets


def available_preset_names(presets: dict[str, ModulePreset] | None = None) -> list[str]:
    data = presets or load_presets()
    return sorted(data.keys())


def format_presets_listing(presets: dict[str, ModulePreset] | None = None) -> str:
    data = presets or load_presets()
    lines = ["Available module test presets:", ""]
    for name in sorted(data.keys()):
        preset = data[name]
        tests = ", ".join(preset.tests) if preset.tests else "(no tests configured)"
        lines.append(f"- {name}: {preset.description}")
        lines.append(f"  tests: {tests}")
    return "\n".join(lines)


def resolve_test_labels(
    *,
    explicit_tests: list[str] | None = None,
    modules: list[str] | None = None,
    presets: dict[str, ModulePreset] | None = None,
) -> tuple[str, ...]:
    """Expand module presets and explicit labels into a deduplicated ordered tuple."""
    data = presets or load_presets()
    unknown = [name for name in (modules or []) if name not in data]
    if unknown:
        raise UnknownModulePresetError(unknown, available_preset_names(data))

    ordered: list[str] = []
    seen: set[str] = set()

    def add_label(label: str) -> None:
        if label not in seen:
            seen.add(label)
            ordered.append(label)

    for module_name in modules or []:
        for label in data[module_name].tests:
            add_label(label)

    for label in explicit_tests or []:
        add_label(label)

    return tuple(ordered)
