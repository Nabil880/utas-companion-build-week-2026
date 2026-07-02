"""Run-level metadata persistence for Dev Control Tower."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .reviewer_backend import CompositeReviewResult

RUN_METADATA_FILENAME = "run_metadata.json"


def _reviewer_mode_key(composite: CompositeReviewResult) -> str:
    if composite.reviewer_mode == "Rule-based + LLM" and composite.llm_payload is not None:
        return "rule_based_plus_llm"
    return "rule_based_only"


def _llm_used(composite: CompositeReviewResult) -> bool:
    return composite.reviewer_mode == "Rule-based + LLM" and composite.llm_payload is not None


@dataclass
class RunInvocationMetadata:
    run_id: str
    collect_tests: bool = False
    modules: tuple[str, ...] = ()
    test_labels: tuple[str, ...] = ()
    check: bool = False
    makemigrations_check: bool = False
    llm_requested: bool = False
    no_git: bool = False
    dry_run_tests: bool = False
    append_test_output: bool = False
    fail_fast: bool = False
    collect_smoke: bool = False
    smoke_preset: str = ""
    smoke_role: str = ""
    smoke_base_url: str = ""
    dry_run_smoke: bool = False


@dataclass
class RunMetadata:
    run_id: str
    reviewer_mode: str
    collect_tests: bool = False
    modules: list[str] = field(default_factory=list)
    test_labels: list[str] = field(default_factory=list)
    check: bool = False
    makemigrations_check: bool = False
    llm_requested: bool = False
    llm_used: bool = False
    no_git: bool = False
    dry_run_tests: bool = False
    append_test_output: bool = False
    fail_fast: bool = False
    final_decision: str | None = None
    collect_smoke: bool = False
    smoke_preset: str = ""
    smoke_role: str = ""
    smoke_base_url: str = ""
    dry_run_smoke: bool = False
    smoke_exit_code: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_run_metadata(
    invocation: RunInvocationMetadata,
    composite: CompositeReviewResult,
    *,
    smoke_exit_code: int | None = None,
) -> RunMetadata:
    return RunMetadata(
        run_id=invocation.run_id,
        reviewer_mode=_reviewer_mode_key(composite),
        collect_tests=invocation.collect_tests,
        modules=list(invocation.modules),
        test_labels=list(invocation.test_labels),
        check=invocation.check,
        makemigrations_check=invocation.makemigrations_check,
        llm_requested=invocation.llm_requested,
        llm_used=_llm_used(composite),
        no_git=invocation.no_git,
        dry_run_tests=invocation.dry_run_tests,
        append_test_output=invocation.append_test_output,
        fail_fast=invocation.fail_fast,
        final_decision=composite.final_decision.value,
        collect_smoke=invocation.collect_smoke,
        smoke_preset=invocation.smoke_preset,
        smoke_role=invocation.smoke_role,
        smoke_base_url=invocation.smoke_base_url,
        dry_run_smoke=invocation.dry_run_smoke,
        smoke_exit_code=smoke_exit_code,
    )


def write_run_metadata(run_dir: Path, metadata: RunMetadata) -> Path:
    path = run_dir / RUN_METADATA_FILENAME
    path.write_text(json.dumps(metadata.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path


def load_run_metadata(run_dir: Path) -> dict[str, Any] | None:
    path = run_dir / RUN_METADATA_FILENAME
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return None
    return data
